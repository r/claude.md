#!/usr/bin/env python3
"""Tests for skills/ui-craft/measure.js, in a real headless browser.

Three pages: one with a planted defect for each check, one clean, and one that the
browser paints dark with no background set. The script must name each defect and
must call the other two clean, at a desktop and at a phone width.

It needs Chrome or Chromium. Where none is installed, or where it cannot start
(a sandbox, a server with no display libraries), the browser part is skipped and
says so; the syntax check still runs when `node` is present. On macOS headless Chrome
is never narrower than 500 px, so the phone run there is 500 wide: the result's
`width` says so.
"""
from __future__ import annotations

import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "ui-craft" / "measure.js"
checks = 0


def ok(condition: bool, what: str) -> None:
    global checks
    checks += 1
    assert condition, what


GIF = "data:image/gif;base64,R0lGODlhAQABAAAAACwAAAAAAQABAAA="
BAD = """<!doctype html><html><head><meta name="viewport" content="width=device-width, user-scalable=no"><style>
body{font:16px system-ui;margin:20px;background:#fff;color:#111} .wide{width:2000px;height:20px;background:#eee}
.faint{color:#999} .tiny{font-size:10px} #cut{width:120px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
</style></head><body>
<h1>Planted defects</h1><h3>Skipped a level</h3>
<div class="wide">too wide</div>
<p class="faint">This grey text on white has a contrast ratio under 4.5 to 1.</p>
<p class="tiny">Ten pixel text.</p>
<p id="long">LONG</p>
<button id="small" style="width:20px;height:20px;padding:0">x</button>
<input id="noname" type="text">
<img src="GIF" width="40" height="40">
<a href="#" id="icon" style="display:inline-block;width:48px;height:48px"></a>
<p id="nan">Total: NaN items</p>
<img id="dead" alt="Chart" src="missing.png" width="40" height="40"> <img id="nosize" alt="Logo" src="GIF">
<input id="ph" type="text" placeholder="Search orders"> <label for="em">Email</label> <input id="em" type="text">
<div id="tr" style="transition:all .3s">Saved</div>
<div id="fake" onclick="void 0">Open report</div> <span id="ptr" style="cursor:pointer">Details</span>
<div role="dialog" tabindex="-1"><div id="indlg" onclick="void 0">Save draft</div></div>
<div id="cut">A very long account name that is cut off here</div>
<p id="grad" style="background:linear-gradient(#fff,#eee);color:#bbb">Pale text over a gradient is not measured.</p>
<p id="okl" style="color:oklch(0.75 0 0)">Grey oklch text on white is under 4.5 to 1.</p>
TAIL</body></html>"""
GOOD = """<!doctype html><html><head><meta name="viewport" content="width=device-width"><style>
body{font:16px/1.5 system-ui;margin:20px;background:#fff;color:#111} p{max-width:60ch}
button,input{min-height:44px;min-width:44px;font:inherit} button{transition:background-color .15s}
pre{max-width:60ch;white-space:pre-wrap;word-break:break-all} #full{width:120px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
</style></head><body>
<h1>Clean page</h1><h2>A section</h2>
<p>MEASURED</p>
<label for="n">Name</label> <input id="n" type="text"> <button>Save changes</button>
<img alt="A square" src="GIF" width="40" height="40">
<p>A sentence with <a href="#">an inline link</a> in it.</p>
<label for="e">Email</label> <input id="e" type="email" autocomplete="email">
<label for="p">Password</label> <input id="p" type="password" autocomplete="current-password">
<p>Total: 3 items</p>
<label for="passport">Passport number</label> <input id="passport" type="text">
<label for="q">Search email</label> <input id="q" type="search"> <label for="f">Filter by phone</label> <input id="f" type="text">
<div role="button" tabindex="0" style="display:inline-block;min-width:44px;min-height:44px"><span onclick="void 0">Open menu</span></div>
<div id="full" title="A very long account name, readable in full">A very long account name, readable in full</div>
<p style="color:oklch(0.25 0.02 260);background:oklch(0.97 0 0)">Dark oklch text on a pale oklch background.</p>
<p style="color:color(srgb 0.1 0.1 0.1);background:color(srgb 0.95 0.95 0.95)">Dark text on pale, set with color().</p>
TAIL</body></html>"""
DARK = """<!doctype html><html><head><meta name="viewport" content="width=device-width">SCHEME
<style>body{font:16px/1.5 system-ui;margin:20px} p{max-width:60ch}</style></head><body>
<h1>Dark page</h1><p>The browser paints this page dark. No element sets a background.</p>
TAIL</body></html>"""
SCHEMES = ('<meta name="color-scheme" content="dark">', "<style>:root{color-scheme:dark}</style>")


def find_browser() -> str:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return path
    for path in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 "/Applications/Chromium.app/Contents/MacOS/Chromium"):
        if os.access(path, os.X_OK):
            return path
    return ""


def measure(browser: str, folder: str, page: str, size: str) -> "dict | None":
    """The script's result on one page, or None when the browser could not run here."""
    try:
        done = subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-sandbox",
             "--user-data-dir=" + os.path.join(folder, "profile"), "--window-size=" + size,
             "--virtual-time-budget=3000", "--dump-dom", "file://" + os.path.join(folder, page)],
            capture_output=True, text=True, timeout=90,
            # On macOS Chrome keeps a socket in the user's temp folder, which a contained session
            # cannot write. This points it at the test's own folder, so the test runs there too.
            env=dict(os.environ, MAC_CHROMIUM_TMPDIR=folder))
    except (subprocess.TimeoutExpired, OSError):
        return None
    found = re.search(r"RESULT (\{.*?\})</pre>", done.stdout, re.S)
    if not found:
        if "<h1>" in done.stdout:
            raise AssertionError("the page loaded and the script gave no result:\n" + done.stdout[-800:])
        return None
    return json.loads(html.unescape(found.group(1)))


source = SCRIPT.read_text()
# The cap was 6,000 until 2027-01-01, when eight more checks took the script from 4,966 characters
# to about 9,200. Every run sends the whole script through the browser tool, so its size is a cost.
ok(len(source) <= 9500, "measure.js stays small (it has %d characters)" % len(source))
ok("fetch(" not in source and "XMLHttpRequest" not in source and "sendBeacon" not in source
   and ".innerHTML" not in source and "localStorage" not in source and "document.cookie" not in source
   and not any(word in source for word in ("sessionStorage", "appendChild", "insertBefore", "setAttribute", ".click()",
                                            ".submit()", ".remove()", ".style.", "WebSocket", "import("))
   and not re.search(r"\.(value|textContent|innerText|className|href|src|checked)\s*=[^=]", source),
   "measure.js only reads the page: it sends nothing, stores nothing and changes nothing")
ok(source.count("createElement(") == source.count("createElement('canvas')") == 1,
   "the one element it makes is a canvas that it never adds to the page")
node = shutil.which("node")
if node:
    ok(subprocess.run([node, "--check", str(SCRIPT)], capture_output=True).returncode == 0, "measure.js parses")

browser = find_browser()
skipped = ""
if not browser:
    skipped = "no Chrome or Chromium on this machine"
else:
    with tempfile.TemporaryDirectory() as folder:
        # After load: an image is broken or sized only once it has loaded or failed.
        tail = ('<pre id="out"></pre><script>addEventListener("load", () => { document.getElementById("out").textContent = '
                '"RESULT " + (0, eval)(%s); });</script>' % json.dumps(source))
        pathlib.Path(folder, "bad.html").write_text(
            BAD.replace("LONG", "A long paragraph with no measure set runs the full width of the window. " * 12)
            .replace("GIF", GIF).replace("TAIL", tail))
        pathlib.Path(folder, "good.html").write_text(
            GOOD.replace("MEASURED", "A paragraph held to a sixty character measure reads well at any window width. " * 6)
            .replace("GIF", GIF).replace("TAIL", tail))
        for n, scheme in enumerate(SCHEMES):
            pathlib.Path(folder, "dark%d.html" % n).write_text(DARK.replace("SCHEME", scheme).replace("TAIL", tail))
        wide = measure(browser, folder, "bad.html", "1440,900")
        if wide is None:
            skipped = "the browser cannot start here"
        else:
            ok(wide["clean"] is False, "the page with defects is not clean")
            ok(any("wide" in item for item in wide["overflow"]), "overflow names the wide element: %s" % wide["overflow"])
            ok(any("faint" in item for item in wide["contrast"]), "low contrast is found: %s" % wide["contrast"])
            ok(any("okl" in item for item in wide["contrast"]), "in an oklch() colour too: %s" % wide["contrast"])
            ok(len(wide["contrast"]) == 2, "and only where it is low: %s" % wide["contrast"])
            ok(wide["contrastSkipped"] == 1, "text over a gradient is counted as not measured: %s" % wide["contrastSkipped"])
            ok(wide["smallText"] == 1, "one element has text under 12 px: %s" % wide["smallText"])
            ok(any("long" in item for item in wide["longLines"]), "the unmeasured paragraph is found: %s" % wide["longLines"])
            ok("h1 then h3" in wide["headings"], "the skipped heading level is found: %s" % wide["headings"])
            ok(any("small" in item for item in wide["smallTargets"]), "the 20 px button is found: %s" % wide["smallTargets"])
            names = " ".join(wide["unnamed"])
            ok("noname" in names and "icon" in names and "no alt" in names, "controls and images with no name are found: %s" % names)
            ok("small" not in names, "a button with text has a name: %s" % names)
            ok(any("nan" in item and "NaN" in item for item in wide["badText"]), "NaN on screen is found: %s" % wide["badText"])
            images = " ".join(wide["images"])
            ok("dead failed to load" in images and "nosize no size" in images and len(wide["images"]) == 2,
               "the broken image and the image with no size are found, and no other: %s" % images)
            forms = " ".join(wide["forms"])
            ok("ph no label" in forms and "noname no label" in forms, "a placeholder is not a label: %s" % forms)
            ok("em wants type=email and autocomplete=" in forms and len(wide["forms"]) == 3,
               "the email field with type=text is found, and no other: %s" % forms)
            ok(wide["transitionAll"] == ["div#tr"], "transition: all is found: %s" % wide["transitionAll"])
            ok(wide["fakeControls"] == ["div#fake", "span#ptr", "div#indlg"],
               "clickable things that are not controls, inside a dialog too: %s" % wide["fakeControls"])
            ok(len(wide["truncated"]) == 1 and "cut" in wide["truncated"][0], "cut-off text with no title: %s" % wide["truncated"])
            ok(wide["mobile"] == [], "the phone checks do not run at a desktop width: %s" % wide["mobile"])
            narrow = measure(browser, folder, "bad.html", "390,844")
            ok(narrow is not None and narrow["overflow"] and narrow["clean"] is False,
               "at a phone width the page still overflows: %s" % narrow)
            phone = " ".join(narrow["mobile"])
            ok("viewport meta blocks zoom" in phone and "em font 13" in phone, "at a phone width: zoom blocked, small input text: %s" % phone)
            for size in ("1440,900", "390,844"):
                good = measure(browser, folder, "good.html", size)
                ok(good is not None and good["clean"] is True, "the clean page is clean at %s: %s" % (size, good))
                ok(good["contrastSkipped"] == 0, "and all of its text was measured: %s" % good["contrastSkipped"])
            for n in range(len(SCHEMES)):
                dark = measure(browser, folder, "dark%d.html" % n, "1440,900")
                ok(dark is not None and dark["clean"] is True, "a dark page with no background set is clean (%s): %s" % (SCHEMES[n], dark))

if skipped:
    print("ok — %d ui-measure checks passed; the browser checks were SKIPPED (%s)" % (checks, skipped))
else:
    print("ok — %d ui-measure checks passed, in a real browser" % checks)
