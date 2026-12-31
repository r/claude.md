#!/usr/bin/env python3
"""Tests for bin/headless-budget: the daily cap on short headless runs, and its log."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
_loader = importlib.machinery.SourceFileLoader("headless_budget", str(HERE / "headless-budget"))
_spec = importlib.util.spec_from_loader("headless_budget", _loader)
assert _spec is not None
hb = importlib.util.module_from_spec(_spec)
_loader.exec_module(hb)

checks = 0


def ok(condition: bool, what: str) -> None:
    global checks
    checks += 1
    assert condition, what


NOON = time.mktime((2026, 12, 31, 12, 0, 0, 0, 0, -1))
NEXT = NOON + 24 * 3600

with tempfile.TemporaryDirectory() as tmp:
    log = os.path.join(tmp, "runs.jsonl")
    env = {"CLAUDE_HEADLESS_LOG": log, "HOME": tmp}

    taken, line = hb.take(6, "sonnet", "allow-rule test", env, NOON)
    ok(taken and "6 of 300" in line, line)
    row = json.loads(pathlib.Path(log).read_text().splitlines()[0])
    ok(row["n"] == 6 and row["day"] == "2026-12-31" and row["model"] == "sonnet"
       and row["why"] == "allow-rule test" and row["host"] and row["cwd"], str(row))
    ok(oct(os.stat(log).st_mode & 0o777) == "0o600", "the log is the owner's alone")

    taken, line = hb.take(252, "claude-sonnet-5-6", "routing eval", env, NOON)
    ok(taken and "258 of 300" in line, line)
    taken, line = hb.take(43, "haiku", "one too many", env, NOON)
    ok(not taken and "past today's cap" in line and "258 of 300" in line and "NEEDS-APPROVAL" in line, line)
    ok(len(pathlib.Path(log).read_text().splitlines()) == 2, "a refused batch writes nothing")
    taken, line = hb.take(42, "haiku", "exactly the cap", env, NOON)
    ok(taken and "300 of 300" in line, line)
    taken, _ = hb.take(1, "haiku", "one more", env, NOON)
    ok(not taken, "the cap is the cap")

    taken, line = hb.take(300, "sonnet", "a new day", env, NEXT)
    ok(taken and "300 of 300" in line, "the count is per day: " + line)

    for model in ("opus", "claude-fable-5-2", "", "best"):
        taken, line = hb.take(1, model, "x", env, NEXT + 24 * 3600)
        ok(not taken and "Haiku and Sonnet only" in line, "model {!r}: {}".format(model, line))
    ok(not hb.take(0, "haiku", "x", env, NOON)[0], "zero runs is not a batch")
    ok(not hb.take(1, "haiku", "  ", env, NOON)[0], "a batch says why")

    text = hb.status(env, NOON)
    ok(text.startswith("300 of 300 headless runs used today (2026-12-31), in 3 batch(es)"), text)
    ok("routing eval" in text and "allow-rule test" in text, text)

    # No record, no run.
    bad = {"CLAUDE_HEADLESS_LOG": os.path.join(tmp, "file-not-dir", "x", "runs.jsonl"), "HOME": tmp}
    pathlib.Path(tmp, "file-not-dir").write_text("")
    taken, line = hb.take(1, "haiku", "x", bad, NOON)
    ok(not taken and "cannot be written" in line, line)

    # A broken line in the log is skipped, never counted and never fatal.
    with open(log, "a") as handle:
        handle.write("not json\n" + json.dumps({"day": "2026-12-31", "n": "9"}) + "\n")
    ok(hb.used([log], "2026-12-31") == 300, "only whole records count")

    # A contained session writes in its checkpoint folder and counts the home's file too.
    home = os.path.join(tmp, "home")
    os.makedirs(os.path.join(home, ".claude", "checkpoints-contained", "-proj"))
    real_home = os.environ.get("HOME")
    os.environ["HOME"] = home
    try:
        outer = {"HOME": home}
        inner = {"HOME": home, "CLAUDE_CHECKPOINT_DIR": os.path.join(home, ".claude", "checkpoints-contained", "-proj")}
        ok(hb.take(200, "sonnet", "outside", outer, NOON)[0], "outside takes 200")
        ok(hb.write_path(inner).endswith("checkpoints-contained/-proj/headless-runs.jsonl"), hb.write_path(inner))
        ok(hb.take(100, "sonnet", "inside", inner, NOON)[0], "inside takes the last 100")
        taken, line = hb.take(1, "sonnet", "inside again", inner, NOON)
        ok(not taken and "300 of 300" in line, "the inside session sees the home's count: " + line)
    finally:
        if real_home is None:
            del os.environ["HOME"]
        else:
            os.environ["HOME"] = real_home

    # `run` starts only a short headless claude on the named model.
    good = ["claude", "-p", "hi", "--model", "haiku", "--max-turns", "3"]
    ok(hb.short_claude_run(good, "haiku") is None, "a short haiku run is fine")
    ok(hb.short_claude_run(["/x/bin/claude", "--print", "hi", "--model=claude-haiku-5-5", "--max-turns=6"], "haiku") is None,
       "a full path and = forms are fine")
    for cmd, why in (
        (["curl", "https://example.org"], "not `claude`"),
        (["claude", "hi", "--model", "haiku", "--max-turns", "3"], "no -p"),
        (["claude", "-p", "hi", "--max-turns", "3"], "same model"),
        (["claude", "-p", "hi", "--model", "opus", "--max-turns", "3"], "same model"),
        (["claude", "-p", "hi", "--model", "sonnet", "--max-turns", "3"], "same model"),
        (["claude", "-p", "hi", "--model", "haiku", "--model", "opus", "--max-turns", "3"], "same model"),
        (["claude", "-p", "hi", "--model", "haiku"], "--max-turns"),
        (["claude", "-p", "hi", "--model", "haiku", "--max-turns", "40"], "--max-turns"),
    ):
        got = hb.short_claude_run(cmd, "haiku")
        ok(got is not None and why in got, "{} -> {}".format(cmd, got))

    # The command line, as a session runs it.
    tool = str(HERE / "headless-budget")
    cli_log = os.path.join(tmp, "cli.jsonl")
    cli_env = dict(os.environ, CLAUDE_HEADLESS_LOG=cli_log)
    r = subprocess.run([sys.executable, tool, "take", "5", "--model", "sonnet", "--why", "cli"],
                       env=cli_env, capture_output=True, text=True)
    ok(r.returncode == 0 and "took 5" in r.stdout, r.stdout + r.stderr)
    r = subprocess.run([sys.executable, tool, "take", "296", "--model", "sonnet", "--why", "cli"],
                       env=cli_env, capture_output=True, text=True)
    ok(r.returncode == 3 and "past today's cap" in r.stderr, "past the cap exits 3: " + r.stderr)
    r = subprocess.run([sys.executable, tool, "status"], env=cli_env, capture_output=True, text=True)
    ok(r.returncode == 0 and r.stdout.startswith("5 of 300"), r.stdout)
    r = subprocess.run([sys.executable, tool, "run", "--model", "haiku", "--why", "x", "--", "rm", "-rf", "/nope"],
                       env=cli_env, capture_output=True, text=True)
    ok(r.returncode == 2 and "not started" in r.stderr, "run refuses what is not a claude run: " + r.stderr)
    fake = os.path.join(tmp, "claude")
    pathlib.Path(fake).write_text("#!/bin/sh\necho ran \"$@\"\nexit 7\n")
    os.chmod(fake, 0o755)
    r = subprocess.run([sys.executable, tool, "run", "--model", "haiku", "--why", "probe", "--",
                        fake, "-p", "hi", "--model", "haiku", "--max-turns", "2"],
                       env=cli_env, capture_output=True, text=True)
    ok(r.returncode == 7 and "ran -p hi" in r.stdout and "6 of 300" in r.stderr, "run counts 1 and passes the exit code on")

print("ok — {} headless-budget checks passed".format(checks))
