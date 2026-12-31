#!/usr/bin/env python3
"""Tests for hooks/away.py and its two callers.

What must hold: a request for permission that nobody is there to answer is
refused with words that say how to go on, and is written down; a request
somebody is there for is untouched; the rule never turns anything into a pass;
and any doubt (no state, no time, not a terminal, an error) leaves things as
they were.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import away  # noqa: E402

AWAY_HOOK = HERE / "away.py"
GUARDRAIL = HERE / "guardrail.py"
CHECKPOINT = HERE / "checkpoint.py"
WAIVED = HERE.parent / "bin" / "waived"

checks = 0


def ok(condition: object, what: object) -> None:
    global checks
    checks += 1
    assert condition, what


def stamp(minutes_ago: float) -> str:
    return time.strftime(away.STAMP, time.gmtime(time.time() - minutes_ago * 60))


def session(root: str, name: str, minutes_ago: Optional[float], **extra: Any) -> None:
    """A checkpoint state file, as hooks/checkpoint.py leaves it."""
    folder = pathlib.Path(root, name)
    folder.mkdir(parents=True, exist_ok=True)
    state: Dict[str, Any] = {"state": "active", "updatedAt": stamp(0)}
    if minutes_ago is not None:
        state["lastPromptAt"] = stamp(minutes_ago)
    state.update(extra)
    (folder / "state.json").write_text(json.dumps(state))


def env_for(root: str, log: str, **more: str) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_AWAY")}
    env.update(CLAUDE_CHECKPOINT_DIR=root, CLAUDE_WAIVED_LOG=log, CLAUDE_CODE_ENTRYPOINT="cli")
    env.update(more)
    return env


def run_hook(hook: pathlib.Path, payload: Dict[str, Any], env: Dict[str, str]) -> Dict[str, Any]:
    proc = subprocess.run([str(hook)], input=json.dumps(payload), capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)["hookSpecificOutput"] if proc.stdout.strip() else {}


def lines(log: str) -> List[Dict[str, Any]]:
    path = pathlib.Path(log)
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


# --- who is there -------------------------------------------------------------------

with tempfile.TemporaryDirectory() as tmp:
    env = {"CLAUDE_CHECKPOINT_DIR": tmp, "CLAUDE_CODE_ENTRYPOINT": "cli"}
    session(tmp, "fresh", 2)
    session(tmp, "stale", 45)
    session(tmp, "old-state", None)
    session(tmp, "garbled", None, lastPromptAt="yesterday-ish")
    session(tmp, "future", -30)
    pathlib.Path(tmp, "broken").mkdir()
    pathlib.Path(tmp, "broken", "state.json").write_text("{not json")

    ok(away.verdict("fresh", env)[0] == "here", "a prompt two minutes ago: somebody is here")
    state, idle = away.verdict("stale", env)
    ok(state == "away" and idle is not None and 44 < idle < 46, "no prompt for 45 minutes: away")
    for name in ("old-state", "garbled", "broken", "no-such-session", "", "../stale", ".hidden"):
        ok(away.verdict(name, env)[0] == "unknown", "no usable time means unknown, never away: {!r}".format(name))
    ok(away.verdict("future", env)[0] == "unknown", "a clock that went backwards proves nothing")
    for entry in ("sdk-cli", "sdk-py", ""):
        ok(away.verdict("stale", dict(env, CLAUDE_CODE_ENTRYPOINT=entry))[0] == "not-terminal",
           "only a terminal session has a person to be away: {!r}".format(entry))
    ok(away.verdict("stale", dict(env, CLAUDE_AWAY_MINUTES="60"))[0] == "here", "the limit can be raised")
    ok(away.verdict("fresh", dict(env, CLAUDE_AWAY_MINUTES="1"))[0] == "away", "and lowered")
    for junk in ("", "zero", "0", "-5"):
        ok(away.limit_minutes({"CLAUDE_AWAY_MINUTES": junk}) == 20.0, "a bad limit is the default: {!r}".format(junk))

    for value, want in ((None, "enforce"), ("", "enforce"), ("enforce", "enforce"), ("anything", "enforce"),
                        ("observe", "observe"), ("OFF", "off"), (" off ", "off")):
        got = away.setting({} if value is None else {"CLAUDE_AWAY": value})
        ok(got == want, "CLAUDE_AWAY={!r} means {}".format(value, want))

    text = away.refusal("It was: Bash: zpool destroy tank.", 43.7)
    ok("43 minutes" in text and "NEEDS-APPROVAL.md" in text and "Do not retry" in text and "zpool destroy" in text,
       "the refusal says why, what, and how to go on")
    ok(len(away.refusal("x" * 5000, 1)) < 1200, "and stays short")
    ok(away.describe({"tool_name": "Bash", "tool_input": {"command": "ls"}}) == "Bash: ls", "what was asked")
    ok(away.describe({"tool_name": "Write", "tool_input": {"file_path": "/x", "content": "c"}}) == "Write: /x", "a file")
    ok(away.describe({}) == "?", "nothing to describe")


# --- the PermissionRequest hook -------------------------------------------------------

with tempfile.TemporaryDirectory() as tmp:
    log = os.path.join(tmp, "waived.jsonl")
    session(tmp, "fresh", 2)
    session(tmp, "stale", 45)
    ask = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": "/work",
           "tool_input": {"command": "curl https://user:hunter2@example.org/x"}, "permission_mode": "auto"}

    out = run_hook(AWAY_HOOK, dict(ask, session_id="fresh"), env_for(tmp, log))
    ok(out == {} and lines(log) == [], "somebody is here: it says nothing and writes nothing")

    out = run_hook(AWAY_HOOK, dict(ask, session_id="stale"), env_for(tmp, log))
    decision = out.get("decision", {})
    ok(out.get("hookEventName") == "PermissionRequest" and decision.get("behavior") == "deny", out)
    ok("NEEDS-APPROVAL.md" in decision.get("message", "") and "45 minutes" in decision["message"], decision)
    ok("allow" not in json.dumps(out), "it has no way to say yes")
    rows = lines(log)
    ok(len(rows) == 1 and rows[0]["kind"] == "away:refused" and rows[0]["via"] == "permission-request", rows)
    ok(rows[0]["session"] == "stale" and rows[0]["permission_mode"] == "auto" and rows[0]["cwd"] == "/work", rows)
    ok("hunter2" not in json.dumps(rows) and "://...@example.org" in rows[0]["subject"], "a login in a URL is not kept")
    ok("no prompt for 45 min (limit 20)" in rows[0]["detail"], rows[0]["detail"])

    out = run_hook(AWAY_HOOK, dict(ask, session_id="stale"), env_for(tmp, log, CLAUDE_AWAY="observe"))
    ok(out == {} and lines(log)[-1]["kind"] == "away:would-refuse", "observe: the dialog shows, one line is written")
    before = len(lines(log))
    out = run_hook(AWAY_HOOK, dict(ask, session_id="stale"), env_for(tmp, log, CLAUDE_AWAY="off"))
    ok(out == {} and len(lines(log)) == before, "off: nothing at all")
    out = run_hook(AWAY_HOOK, dict(ask, session_id="stale"), env_for(tmp, log, CLAUDE_CODE_ENTRYPOINT="sdk-cli"))
    ok(out == {} and len(lines(log)) == before, "a worker session: untouched")
    out = run_hook(AWAY_HOOK, dict(ask, session_id="nobody-knows"), env_for(tmp, log))
    ok(out == {} and len(lines(log)) == before, "no state for the session: untouched")

    # It still refuses when the record cannot be written: a refusal is the safe side.
    out = run_hook(AWAY_HOOK, dict(ask, session_id="stale"), env_for(tmp, os.path.join(tmp, "no", "dir", "w.jsonl")))
    ok(out.get("decision", {}).get("behavior") == "deny", "no record, still refused")

    for junk in ("", "not json", "[1, 2]", '"text"'):
        proc = subprocess.run([str(AWAY_HOOK)], input=junk, capture_output=True, text=True, env=env_for(tmp, log))
        ok(proc.returncode == 0 and proc.stdout == "", "bad input leaves the dialog alone: {!r}".format(junk))


# --- the guardrail's own asks ---------------------------------------------------------

with tempfile.TemporaryDirectory() as tmp:
    log = os.path.join(tmp, "waived.jsonl")
    session(tmp, "fresh", 2)
    session(tmp, "stale", 45)

    def call(command: str, name: str, **more: str) -> Dict[str, Any]:
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command},
                   "cwd": "/tmp", "session_id": name, "tool_use_id": "toolu_7", "permission_mode": "auto"}
        return run_hook(GUARDRAIL, payload, env_for(tmp, log, **more))

    out = call("zpool destroy tank", "fresh")
    ok(out.get("permissionDecision") == "ask" and lines(log) == [], "somebody is here: the guardrail asks as before")

    out = call("zpool destroy tank", "stale")
    ok(out.get("permissionDecision") == "deny", out)
    reason = out.get("permissionDecisionReason", "")
    ok("nobody has typed" in reason and "NEEDS-APPROVAL.md" in reason and "zpool destroy" in reason, reason)
    rows = lines(log)
    ok(len(rows) == 1 and rows[0]["kind"] == "away:refused" and rows[0]["via"] == "guardrail", rows)
    ok(rows[0]["subject"] == "Bash: zpool destroy tank" and rows[0]["tool_use_id"] == "toolu_7", rows)
    ok("zpool destroy removes an entire pool" in rows[0]["detail"], rows[0]["detail"])

    out = call("zpool destroy tank", "stale", CLAUDE_AWAY="observe")
    ok(out.get("permissionDecision") == "ask" and lines(log)[-1]["kind"] == "away:would-refuse", "observe: still an ask")
    before = len(lines(log))
    out = call("zpool destroy tank", "stale", CLAUDE_AWAY="off")
    ok(out.get("permissionDecision") == "ask" and len(lines(log)) == before, "off: the ask, nothing written")
    out = call("zpool destroy tank", "stale", CLAUDE_CODE_ENTRYPOINT="sdk-cli")
    ok(out.get("permissionDecision") == "ask" and len(lines(log)) == before, "a worker: the ask, as before")

    # Never a pass, in either direction.
    out = call("mkfs.ext4 /dev/sda1", "stale")
    ok(out.get("permissionDecision") == "deny" and "nobody has typed" not in out.get("permissionDecisionReason", ""),
       "a refusal of the guardrail's own stays its own")
    out = call("ls -la", "stale")
    ok(out == {} and len(lines(log)) == before, "a call the guardrail has nothing to say about is not touched")

    # A broken away module leaves the ask standing.
    broken = pathlib.Path(tmp, "hooks")
    broken.mkdir()
    for name in ("guardrail.py", "guardrail_rules.py"):
        (broken / name).write_bytes((HERE / name).read_bytes())
    (broken / "guardrail.py").chmod(0o755)
    (broken / "away.py").write_text("raise RuntimeError('broken on purpose')\n")
    payload = {"tool_name": "Bash", "tool_input": {"command": "zpool destroy tank"}, "cwd": "/tmp", "session_id": "stale"}
    out = run_hook(broken / "guardrail.py", payload, env_for(tmp, log))
    ok(out.get("permissionDecision") == "ask", "an error in the away rule: the ask stands")
    (broken / "away.py").unlink()
    out = run_hook(broken / "guardrail.py", payload, env_for(tmp, log))
    ok(out.get("permissionDecision") == "ask", "no away module at all: the ask stands")


# --- the checkpoint hook keeps the time of the last prompt ------------------------------

with tempfile.TemporaryDirectory() as tmp:
    env = dict(os.environ, CLAUDE_CHECKPOINT_DIR=tmp, HOME=tmp)
    env.pop("CLAUDE_HOOKS_OFF", None)

    def event(name: str, **more: Any) -> Dict[str, Any]:
        payload = dict({"session_id": "s1", "hook_event_name": name, "cwd": tmp}, **more)
        subprocess.run([str(CHECKPOINT)], input=json.dumps(payload), capture_output=True, text=True, env=env, check=True)
        return json.loads(pathlib.Path(tmp, "s1", "state.json").read_text())

    first = event("UserPromptSubmit", prompt="go")
    ok(first.get("lastPromptAt") == first["updatedAt"], "a prompt sets the time")
    path = pathlib.Path(tmp, "s1", "state.json")
    state = json.loads(path.read_text())
    state["lastPromptAt"] = stamp(45)
    path.write_text(json.dumps(state))
    after = event("PostToolUse", tool_name="Bash", tool_input={"command": "ls"})
    ok(after["lastPromptAt"] == state["lastPromptAt"], "a tool call does not: the model working is not the person typing")
    ok(event("Stop")["lastPromptAt"] == state["lastPromptAt"], "nor does the end of a turn")
    ok(away.verdict("s1", {"CLAUDE_CHECKPOINT_DIR": tmp, "CLAUDE_CODE_ENTRYPOINT": "cli"})[0] == "away",
       "and away.py reads what the checkpoint hook wrote")
    ok(event("UserPromptSubmit", prompt="back")["lastPromptAt"] != state["lastPromptAt"], "the next prompt moves it")
    ok(away.verdict("s1", {"CLAUDE_CHECKPOINT_DIR": tmp, "CLAUDE_CODE_ENTRYPOINT": "cli"})[0] == "here", "and the person is here again")


# --- the reader ----------------------------------------------------------------------

with tempfile.TemporaryDirectory() as tmp:
    log = os.path.join(tmp, "waived.jsonl")
    session(tmp, "stale", 45)
    ask = {"tool_name": "Bash", "tool_input": {"command": "sudo reboot"}, "cwd": "/work", "session_id": "stale"}
    run_hook(AWAY_HOOK, ask, env_for(tmp, log))
    run_hook(AWAY_HOOK, ask, env_for(tmp, log, CLAUDE_AWAY="observe"))
    with open(log, "a") as handle:
        handle.write(json.dumps({"ts": "2026-12-01T00:00:00Z", "kind": "push-main:solo", "attended": True,
                                 "subject": "git push origin main", "host": "h", "cwd": "/r"}) + "\n")
    env = dict(os.environ, HOME=tmp, CLAUDE_WAIVED_LOG=log)
    env.pop("CLAUDE_CHECKPOINT_DIR", None)
    out = subprocess.run([sys.executable, str(WAIVED), "--away"], capture_output=True, text=True, env=env)
    ok(out.returncode == 0 and out.stdout.count("sudo reboot") == 2 and "git push" not in out.stdout, out.stdout + out.stderr)
    everything = subprocess.run([sys.executable, str(WAIVED)], capture_output=True, text=True, env=env)
    told = everything.stdout + everything.stderr
    ok("1 waived ask(s)" in told and "1 request(s) refused and 1 seen but not refused" in told, told)

print("ok — {} away checks passed (python {})".format(checks, sys.version.split()[0]))
