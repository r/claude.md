#!/usr/bin/env python3
"""Tests for bin/trace-counts, on a canned transcript. No real transcript is read."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from datetime import datetime

HERE = pathlib.Path(__file__).resolve().parent
_loader = importlib.machinery.SourceFileLoader("trace_counts", str(HERE / "trace-counts"))
_spec = importlib.util.spec_from_loader("trace_counts", _loader)
assert _spec is not None
tc = importlib.util.module_from_spec(_spec)
_loader.exec_module(tc)

checks = 0
uid = 0


def ok(condition: bool, what: str) -> None:
    global checks
    checks += 1
    assert condition, what


def rec(kind: str, ts: str, content: object, **extra: object) -> dict:
    global uid
    uid += 1
    base = {"type": kind, "timestamp": ts, "uuid": "u%d" % uid, "sessionId": "s1", "entrypoint": "cli",
            "message": {"content": content}}
    base.update(extra)
    return base


def use(name: str, **inp: object) -> dict:
    return {"type": "tool_use", "id": "t%d" % uid, "name": name, "input": inp}


def result(**extra: object) -> list:
    return [{"type": "tool_result", "tool_use_id": "t", "content": "ok", **extra}]


D = "2026-12-28T"  # a Monday: ISO week 2026-W53
rows = [
    rec("user", D + "09:00:00Z", "add a flag to the export command"),
    rec("assistant", D + "09:00:10Z", [use("Skill", skill="software")]),
    rec("assistant", D + "09:01:00Z", [use("Bash", command="uv run pytest")]),
    rec("user", D + "09:01:05Z", result()),
    rec("assistant", D + "09:02:00Z", [use("Bash", command="git -C /x reset --hard HEAD~1")]),
    rec("user", D + "09:02:05Z", result(), permissionDecision={"source": "user_prompt", "decision": "allow"}),
    rec("assistant", D + "09:30:00Z", [use("Bash", command="git push origin main")]),
    rec("user", D + "09:30:01Z", result(is_error=True), permissionDecision={"source": "config", "decision": "reject", "reasonCode": "hook:PreToolUse"}),
    rec("assistant", D + "09:40:00Z", [{"type": "text", "text": "Done.\n\nNot checked: the phone width."}]),
    # a system reminder, an interrupt and a meta record are not typed prompts
    rec("user", D + "09:41:00Z", "<system-reminder>note</system-reminder>"),
    rec("user", D + "09:41:30Z", "[Request interrupted by user]"),
    rec("user", D + "09:41:40Z", "caveat", isMeta=True),
    rec("user", D + "09:42:00Z", "no, that's not what I asked for. try again"),
    rec("assistant", D + "09:42:10Z", [use("AskUserQuestion", questions=[])]),
    rec("assistant", D + "09:43:00Z", [use("Skill", skill="code-review"), use("Agent", subagent_type="ui-reviewer")]),
    rec("assistant", D + "09:44:00Z", [use("ReportFindings", findings=[{"file": "a"}, {"file": "b"}, {"file": "c"}])]),
    rec("assistant", D + "09:45:00Z", [use("Bash", command="git log --grep 'revert the thing'")]),
    {"type": "system", "subtype": "compact_boundary", "timestamp": D + "09:46:00Z", "uuid": "c1"},
    rec("user", D + "09:50:00Z", "now ship it"),
]
sub = [  # a subagent's file: its calls are not the main run's length, its reverts still count
    rec("assistant", D + "09:10:00Z", [use("Bash", command="git checkout -- src/a.py")], isSidechain=True),
    rec("user", D + "09:10:05Z", "a brief from the parent", isSidechain=True),
]
sdk = [rec("user", D + "10:00:00Z", "a worker's brief", entrypoint="sdk-cli"),
       rec("assistant", D + "10:00:05Z", [use("AskUserQuestion", questions=[])], entrypoint="sdk-cli")]
old = [rec("user", "2026-06-01T09:00:00Z", "far in the past")]

with tempfile.TemporaryDirectory() as tmp:
    proj = pathlib.Path(tmp, "projects", "-home-me-code-x")
    (proj / "s1" / "subagents").mkdir(parents=True)
    (proj / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    (proj / "s1" / "subagents" / "a.jsonl").write_text("\n".join(json.dumps(r) for r in sub) + "\n")
    (proj / "s2.jsonl").write_text("\n".join(json.dumps(r) for r in sdk) + "\n")
    (proj / "s3.jsonl").write_text("\n".join(json.dumps(r) for r in old) + "\n")
    # the same records again, as a resumed session's file repeats them: counted once
    (proj / "s1-resumed.jsonl").write_text("\n".join(json.dumps(r) for r in rows[:5]) + "\n")
    root = str(pathlib.Path(tmp, "projects"))
    got = tc.collect([root], 8, now=datetime(2026, 12, 31, 12, 0, 0))
    ok(list(got) == ["2026-W53"], "one week in range, the old record is out: %s" % list(got))
    w = got["2026-W53"]
    ok(w["prompts"] == 3 and w["sessions"] == 1, "three typed prompts in one session: %s" % w)
    ok(w["redo"] == 1, "one prompt reads as a correction: %s" % w["redo"])
    ok(w["asks"] == 1, "an SDK worker's question is not an ask of the person: %s" % w["asks"])
    ok(w["prompted"] == 1 and w["refused"] == 1, "one approved at a prompt, one refused by the hook: %s" % w)
    ok(w["reverts"] == 2, "reset --hard and checkout -- count; `git log --grep revert` does not: %s" % w["reverts"])
    ok(w["reviews"] == 2 and w["findings"] == 3, "a review skill and a reviewer agent; three findings: %s" % w)
    ok(w["notchk"] == 1 and w["compact"] == 1, "the footer and the compaction: %s" % w)
    ok(w["skills"] == {"software": 1, "code-review": 1}, "skills by name: %s" % w["skills"])
    # stretches: prompt 1 -> 4 main calls over 40 min; prompt 2 -> 5 calls; prompt 3 -> 0 calls
    ok(w["calls/p90"] == 5 and w["calls/p50"] == 4, "calls between typed prompts: %s" % w)
    ok(w["run-max"] == 40, "the longest stretch in minutes: %s" % w["run-max"])

    text = tc.table(got)
    ok(text.splitlines()[0].split()[:3] == ["week", "prompts", "calls/p50"] and "2026-W53" in text, text)
    ok("no transcripts" in tc.table({}), "an empty period says so")

    tool = str(HERE / "trace-counts")
    r = subprocess.run([sys.executable, tool, "--root", root, "--weeks", "600", "--json"], capture_output=True, text=True)
    doc = json.loads(r.stdout)
    ok(r.returncode == 0 and "2026-W53" in doc and "2026-W23" in doc, "the command line, and a longer window: %s" % list(doc))
    for leak in ("export command", "that's not what", "ship it", "src/a.py", "/x"):
        ok(leak not in r.stdout, "no prompt or command text in the output: %r" % leak)
    r = subprocess.run([sys.executable, tool, "--root", os.path.join(tmp, "none")], capture_output=True, text=True)
    ok(r.returncode == 0 and "no transcripts" in r.stdout, "a missing root is an empty table, not an error")

for text, want in (("no, the other file", True), ("still broken on my phone", True), ("that didn't work", True),
                   ("undo that", True), ("you forgot the tests", True), ("try again with the smaller model", True),
                   ("now add a test", False), ("nothing else, thanks", False), ("notify me when done", False),
                   ("what does this do?", False)):
    ok(bool(tc.REDO.search(text)) is want, "%r reads as a correction: %s" % (text, want))

# --- the disk line: free space of a store that must stay inside a quota ---------------------
class _St:
    def __init__(self, blocks: int, avail: int) -> None:
        self.f_blocks, self.f_bavail, self.f_frsize = blocks, avail, 4096


def _statvfs(table: dict):
    def fn(path: str) -> _St:
        if path not in table:
            raise FileNotFoundError(path)
        return table[path]
    return fn


G = 1024 ** 3 // 4096
with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "disks")
    with open(f, "w", encoding="utf-8") as fh:
        fh.write("# a comment\n\n/data/a  the telemetry store (8G quota)\n/data/gone  not on this machine  # why\n/data/bare\n")
    disks = tc.read_disks(f)
    ok(disks == [["/data/a", "the telemetry store (8G quota)"], ["/data/gone", "not on this machine"], ["/data/bare", "/data/bare"]],
       "the file gives a path and a label per line, without comments: %r" % disks)
    ok(tc.read_disks(os.path.join(d, "none")) == [], "no file means no disks")
    fake = _statvfs({"/data/a": _St(8 * G, 6 * G), "/data/bare": _St(8 * G, 1 * G), "/data/zero": _St(0, 0)})
    lines = tc.disk_lines(disks, [], fake)
    ok(lines == ["disk  the telemetry store (8G quota): 6.0G free of 8.0G (75% free)",
                 "disk  /data/bare: 1.0G free of 8.0G (12% free)  LOW: under 25% free"],
       "a roomy disk is plain, a nearly full one says LOW, a path that is not here is skipped: %r" % lines)
    ok(tc.disk_lines([], ["/data/gone", "/data/zero"], fake) == ["disk  /data/gone: not found on this machine", "disk  /data/zero: not found on this machine"],
       "a path given by hand that is not here is reported, not skipped")
    ok(tc.disk_lines([["/data/a", "x"]], [], _statvfs({"/data/a": _St(8 * G, 2 * G)})) == ["disk  x: 2.0G free of 8.0G (25% free)"],
       "exactly 25% free is not LOW")
    run = subprocess.run([sys.executable, str(HERE / "trace-counts"), "--root", d, "--disk", d, "--disk", os.path.join(d, "nope")],
                         capture_output=True, text=True)
    out = run.stdout.splitlines()
    ok(run.returncode == 0 and any(line.startswith("disk  %s: " % d) and "free of" in line for line in out), "--disk prints a real disk's line: %r" % out)
    ok("disk  %s: not found on this machine" % os.path.join(d, "nope") in out, "--disk says when the path is not here")
    run = subprocess.run([sys.executable, str(HERE / "trace-counts"), "--root", d, "--disk", d, "--json"], capture_output=True, text=True)
    ok(run.returncode == 0 and isinstance(json.loads(run.stdout), dict) and "disk" not in run.stdout, "--json stays rows only")

print("ok — %d trace-counts checks passed" % checks)
