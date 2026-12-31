#!/usr/bin/env python3
"""Tests for skills/ui-craft/measure.js, in a real headless browser.

Two pages: one with eight planted defects, one clean. The script must name each
defect and must call the clean page clean, at a desktop and at a phone width.

It needs Chrome or Chromium. Where none is installed, or where it cannot start
(a sandbox, a server with no display libraries), the browser part is skipped and
says so; the syntax check still runs when `node` is present.
"""
from __future__ import annotations

import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "ui-craft" / "measure.js"
checks = 0


def ok(condition: bool, what: str) -> None:
    global checks
    checks += 1
    assert condition, what


GIF = "data:image/gif;base64,R0lGODlhAQABAAAAACwAAAAAAQABAAA="
BAD = """<!doctype html><html><head><meta name="viewport" content="width=device-width"><style>
body{font:16px system-ui;margin:20px;background:#fff;color:#111} .wide{width:2000px;height:20px;background:#eee}
.faint{color:#999} .tiny{font-size:10px}</style></head><body>
<h1>Planted defects</h1><h3>Skipped a level</h3>
<div class="wide">too wide</div>
<p class="faint">This grey text on white has a contrast ratio under 4.5 to 1.</p>
<p class="tiny">Ten pixel text.</p>
<p id="long">LONG</p>
<button id="small" style="width:20px;height:20px;padding:0">x</button>
<input id="noname" type="text">
<img src="GIF" width="40" height="40">
<a href="#" id="icon" style="display:inline-block;width:48px;height:48px"></a>
TAIL</body></html>"""
GOOD = """<!doctype html><html><head><meta name="viewport" content="width=device-width"><style>
body{font:16px/1.5 system-ui;margin:20px;background:#fff;color:#111} p{max-width:60ch}
button,input{min-height:44px;min-width:44px} pre{max-width:60ch;white-space:pre-wrap;word-break:break-all}</style></head><body>
<h1>Clean page</h1><h2>A section</h2>
<p>MEASURED</p>
<label for="n">Name</label> <input id="n" type="text"> <button>Save changes</button>
<img alt="A square" src="GIF" width="40" height="40">
<p>A sentence with <a href="#">an inline link</a> in it.</p>
TAIL</body></html>"""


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
            capture_output=True, text=True, timeout=90)
    except (subprocess.TimeoutExpired, OSError):
        return None
    found = re.search(r"RESULT (\{.*?\})</pre>", done.stdout, re.S)
    if not found:
        if "<h1>" in done.stdout:
            raise AssertionError("the page loaded and the script gave no result:\n" + done.stdout[-800:])
        return None
    return json.loads(html.unescape(found.group(1)))


source = SCRIPT.read_text()
ok(len(source) <= 6000, "measure.js stays small (it has %d characters)" % len(source))
ok("fetch(" not in source and "XMLHttpRequest" not in source and "sendBeacon" not in source
   and ".innerHTML" not in source and "localStorage" not in source and "document.cookie" not in source,
   "measure.js only reads the page: it sends nothing and stores nothing")
node = shutil.which("node")
if node:
    ok(subprocess.run([node, "--check", str(SCRIPT)], capture_output=True).returncode == 0, "measure.js parses")

browser = find_browser()
skipped = ""
if not browser:
    skipped = "no Chrome or Chromium on this machine"
else:
    with tempfile.TemporaryDirectory() as folder:
        tail = '<pre id="out"></pre><script>document.getElementById("out").textContent = "RESULT " + (0, eval)(%s);</script>' % json.dumps(source)
        pathlib.Path(folder, "bad.html").write_text(
            BAD.replace("LONG", "A long paragraph with no measure set runs the full width of the window. " * 12)
            .replace("GIF", GIF).replace("TAIL", tail))
        pathlib.Path(folder, "good.html").write_text(
            GOOD.replace("MEASURED", "A paragraph held to a sixty character measure reads well at any window width. " * 6)
            .replace("GIF", GIF).replace("TAIL", tail))
        wide = measure(browser, folder, "bad.html", "1440,900")
        if wide is None:
            skipped = "the browser cannot start here"
        else:
            ok(wide["clean"] is False, "the page with defects is not clean")
            ok(any("wide" in item for item in wide["overflow"]), "overflow names the wide element: %s" % wide["overflow"])
            ok(any("faint" in item for item in wide["contrast"]), "low contrast is found: %s" % wide["contrast"])
            ok(len(wide["contrast"]) == 1, "and only where it is low: %s" % wide["contrast"])
            ok(wide["smallText"] == 1, "one element has text under 12 px: %s" % wide["smallText"])
            ok(any("long" in item for item in wide["longLines"]), "the unmeasured paragraph is found: %s" % wide["longLines"])
            ok("h1 then h3" in wide["headings"], "the skipped heading level is found: %s" % wide["headings"])
            ok(any("small" in item for item in wide["smallTargets"]), "the 20 px button is found: %s" % wide["smallTargets"])
            names = " ".join(wide["unnamed"])
            ok("noname" in names and "icon" in names and "no alt" in names, "controls and images with no name are found: %s" % names)
            ok("small" not in names, "a button with text has a name: %s" % names)
            narrow = measure(browser, folder, "bad.html", "390,844")
            ok(narrow is not None and narrow["overflow"] and narrow["clean"] is False,
               "at a phone width the page still overflows: %s" % narrow)
            for size in ("1440,900", "390,844"):
                good = measure(browser, folder, "good.html", size)
                ok(good is not None and good["clean"] is True, "the clean page is clean at %s: %s" % (size, good))

if skipped:
    print("ok — %d ui-measure checks passed; the browser checks were SKIPPED (%s)" % (checks, skipped))
else:
    print("ok — %d ui-measure checks passed, in a real browser" % checks)
