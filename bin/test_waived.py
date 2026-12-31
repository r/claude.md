#!/usr/bin/env python3
"""Tests for bin/waived, the reader of the guardrail's audit trail."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
_loader = importlib.machinery.SourceFileLoader("waived", str(HERE / "waived"))
_spec = importlib.util.spec_from_loader("waived", _loader)
assert _spec is not None
waived = importlib.util.module_from_spec(_spec)
_loader.exec_module(waived)

checks = 0


def ok(condition: bool, what: str) -> None:
    global checks
    checks += 1
    assert condition, what


def row(ts: str, kind: str, attended: bool, subject: str = "git push origin main") -> str:
    return json.dumps({"ts": ts, "kind": kind, "attended": attended, "host": "h1",
                       "cwd": "/home/u/code/x", "subject": subject, "session": "s"})


with tempfile.TemporaryDirectory() as home:
    base = pathlib.Path(home, ".claude")
    contained = base / "checkpoints-contained" / "-proj"
    contained.mkdir(parents=True)
    (base / "waived.jsonl").write_text(
        row("2026-12-30T10:00:00Z", "push-main:solo", True) + "\n"
        + "not json\n"
        + json.dumps({"no": "kind"}) + "\n\n"
        + row("2026-12-28T09:00:00Z", "unreadable:missing", False, "x.sh") + "\n")
    (contained / "waived.jsonl").write_text(
        row("2026-12-29T08:00:00Z", "push-main:claude", False) + "\n")
    (contained / "other.jsonl").write_text(row("2026-12-29T08:00:00Z", "x", False) + "\n")

    paths = waived.sources(home, {})
    ok(len(paths) == 2, "it reads the open file and each contained project's file, nothing else")
    ok(len(waived.sources(home, {"CLAUDE_CHECKPOINT_DIR": str(contained)})) == 2,
       "a file named twice is read once")
    extra = pathlib.Path(home, "elsewhere.jsonl")
    extra.write_text(row("2026-12-31T00:00:00Z", "push-main:solo", True) + "\n")
    ok(len(waived.sources(home, {"CLAUDE_WAIVED_LOG": str(extra)})) == 3, "the override is read too")
    ok(waived.sources(home + "/nowhere", {}) == [], "no trail yet is not an error")

    records, bad = waived.load(paths)
    ok([r["ts"][:10] for r in records] == ["2026-12-28", "2026-12-29", "2026-12-30"], "oldest first")
    ok(bad == 2, "a line it cannot read is counted, never hidden")
    ok(waived.load([home + "/gone.jsonl"]) == ([], 1), "a file that vanished is counted too")

    alone = waived.select(records, True, None)
    ok([r["kind"] for r in alone] == ["unreadable:missing", "push-main:claude"], "--unattended")
    ok(len(waived.select(records, False, "2026-12-29T00:00:00Z")) == 2, "--days cuts by time")
    ok(waived.select(records, True, "2026-12-30T00:00:00Z") == [], "both filters together")

    text = waived.render(records, "/home/u")
    ok("UNATTENDED" in text[0] and "attended" in text[2] and "UNATTENDED" not in text[2], "who was there")
    ok("~/code/x" in text[0] and "x.sh" in text[0], "the folder, short, and the subject")
    line = waived.summary(records, bad, len(paths))
    ok("3 waived ask(s) in 2 file(s): 2 with nobody in the session" in line, line)
    ok("2 line(s) or file(s) could not be read" in line, line)

    env = dict(os.environ, HOME=home)
    env.pop("CLAUDE_WAIVED_LOG", None)
    env.pop("CLAUDE_CHECKPOINT_DIR", None)
    run = subprocess.run([sys.executable, str(HERE / "waived"), "--unattended", "--json"],
                         capture_output=True, text=True, env=env)
    ok(run.returncode == 0, run.stderr)
    out = [json.loads(line) for line in run.stdout.splitlines()]
    ok([r["attended"] for r in out] == [False, False], "the command, end to end, as JSON")
    run = subprocess.run([sys.executable, str(HERE / "waived")], capture_output=True, text=True, env=env)
    ok(run.returncode == 0 and len(run.stdout.splitlines()) == 3 and "3 waived" in run.stderr, run.stderr)

print("ok — {} waived checks passed (python {})".format(checks, sys.version.split()[0]))
