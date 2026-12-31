#!/usr/bin/env python3
"""away — a permission prompt that nobody is there to answer must not stop a run.

The goal (the owner, 2026-12-31): walk away for a day and know that things keep
running. The largest stall in his own history is a dialog in a terminal nobody
is at: on the servers 197 of his approvals waited over ten minutes, 418 hours
in all, in three months. His written rule was already "gated work: skip, queue,
continue; no answer means skip, never go". This makes the harness keep that
rule, where before the model was trusted to.

THE RULE. In a terminal session, when the person has sent no prompt for
CLAUDE_AWAY_MINUTES (default 20), a request for permission is refused at once,
with words that tell the model to queue the step and go on with the rest.

IT CAN ONLY REFUSE. It never allows a call, so it cannot make a run less safe.
What it costs: after a long pause at the desk, a request is refused where it
would have waited. Type anything, and the next request asks again.

It refuses from the first day. The owner's word on a watch-only start
(2026-12-31): "i don't like observe only things - let's just do it".
CLAUDE_AWAY changes that for one session or one machine:
  (unset)   it refuses, and writes each refusal down.
  observe   nothing changes; it writes down what it would have refused.
  off       it does nothing.

Every line it writes goes to the guardrail's audit file, read with
`~/.claude/bin/waived --away`: what a run wanted while nobody was there is the
list to read on return.

TWO CALLERS, one rule:
  - the guardrail (PreToolUse) asks this module before it emits an ask of its
    own, and refuses in its place;
  - Claude Code runs this file on PermissionRequest, for every other prompt.
    (Not yet seen on a live session: whether PermissionRequest fires for every
    kind of prompt. One it does not fire for is asked as before, which is safe.)

HOW IT KNOWS. The checkpoint hook writes the time of each prompt into the
session's state file (`lastPromptAt`). No state file, no time in it, or a
session that is not a terminal session: the answer is "not away" and nothing
changes. A prompt a schedule sent (a /loop wake-up) counts as a prompt; that
errs toward asking, which is the old behaviour.

FAILS OPEN. Any error here leaves the request exactly as it was: the dialog.
STDLIB ONLY, Python 3.8 floor.
"""

from __future__ import annotations

import calendar
import json
import os
import sys
import time
from typing import Any, Dict, Optional, Tuple

MODE_ENV = "CLAUDE_AWAY"
MINUTES_ENV = "CLAUDE_AWAY_MINUTES"
DEFAULT_MINUTES = 20.0
STATE_ENV = "CLAUDE_CHECKPOINT_DIR"
ENTRYPOINT_ENV = "CLAUDE_CODE_ENTRYPOINT"
KINDS = {"observe": "away:would-refuse", "enforce": "away:refused"}
STAMP = "%Y-%m-%dT%H:%M:%SZ"


def setting(env: Optional[Dict[str, str]] = None) -> str:
    """off, observe or enforce. Anything else, or nothing, is enforce."""
    env = dict(os.environ) if env is None else env
    value = (env.get(MODE_ENV) or "").strip().lower()
    return value if value in ("off", "observe") else "enforce"


def limit_minutes(env: Optional[Dict[str, str]] = None) -> float:
    env = dict(os.environ) if env is None else env
    try:
        value = float(env.get(MINUTES_ENV) or DEFAULT_MINUTES)
    except ValueError:
        return DEFAULT_MINUTES
    return value if value > 0 else DEFAULT_MINUTES


def last_prompt(session_id: str, env: Optional[Dict[str, str]] = None) -> Optional[float]:
    """When the person last sent a prompt in this session, or None if unknown."""
    env = dict(os.environ) if env is None else env
    if not session_id or "/" in session_id or session_id.startswith("."):
        return None
    root = env.get(STATE_ENV) or os.path.join(os.path.expanduser("~"), ".claude", "checkpoints")
    try:
        with open(os.path.join(root, session_id, "state.json"), encoding="utf-8") as handle:
            state = json.load(handle)
        return float(calendar.timegm(time.strptime(str(state["lastPromptAt"]), STAMP)))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def verdict(session_id: str, env: Optional[Dict[str, str]] = None,
            now: Optional[float] = None) -> Tuple[str, Optional[float]]:
    """("away" | "here" | "unknown" | "not-terminal", minutes since the last prompt)."""
    env = dict(os.environ) if env is None else env
    if env.get(ENTRYPOINT_ENV) != "cli":
        return "not-terminal", None  # a worker's ask is already answered by a program
    stamp = last_prompt(session_id, env)
    if stamp is None:
        return "unknown", None
    idle = ((time.time() if now is None else now) - stamp) / 60.0
    if idle < 0:
        return "unknown", None  # a clock that went backwards proves nothing
    return ("away" if idle >= limit_minutes(env) else "here"), idle


def describe(data: Dict[str, Any]) -> str:
    """What was asked for, short enough for one line of the trail."""
    tool = str(data.get("tool_name") or "?")
    given = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    for key in ("command", "file_path", "url", "path", "pattern"):
        if given.get(key):
            return "{}: {}".format(tool, given[key])
    return tool


def refusal(asked: str, idle: float) -> str:
    """What the model reads in place of a dialog."""
    return (
        "Refused, not asked: nobody has typed in this session for {minutes} minutes, so nobody is "
        "there to approve it. {asked} Do not retry it, and do not reach the same result another "
        "way. Add it to NEEDS-APPROVAL.md in the repo root (what you wanted, why it needs approval, "
        "the exact command), then continue with every task that does not depend on it. The person "
        "approves it on return."
    ).format(minutes=int(idle), asked=" ".join(asked.split())[:600])


def detail(idle: float, env: Optional[Dict[str, str]] = None) -> str:
    return "no prompt for {} min (limit {:g})".format(int(idle), limit_minutes(env))


def main() -> int:
    """The PermissionRequest hook. Says nothing unless it refuses."""
    data = json.load(sys.stdin)
    if not isinstance(data, dict):
        return 0
    mode = setting()
    if mode == "off":
        return 0
    state, idle = verdict(str(data.get("session_id") or ""))
    if state != "away" or idle is None:
        return 0
    asked = describe(data)
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import guardrail  # the one writer of the audit file

    guardrail.note_away(data, KINDS[mode], asked, detail(idle), "permission-request")
    if mode == "enforce":
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "deny", "message": refusal("It was: " + asked + ".", idle)},
        }}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # the dialog shows, as it did before this file existed
