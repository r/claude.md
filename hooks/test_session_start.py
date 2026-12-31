#!/usr/bin/env python3
"""A stale prompt or command in the checkpoint must never enter the startup context."""
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

START = Path(__file__).with_name("session_start.sh").resolve()
with tempfile.TemporaryDirectory() as home:
    cwd = Path(home).resolve()
    state = cwd / ".claude/checkpoints/test/state.json"
    state.parent.mkdir(parents=True)
    env = dict(HOME=home, PATH=os.defpath)
    row = {"state": "active", "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "cwd": str(cwd), "turns": 10, "resumeSessionId": "private-data",
           "detail": "private-data" * 5000, "needs": "private-data", "dirty": True}
    for stage in ("active", "completed"):
        state.write_text(json.dumps(dict(row, state=stage)))
        output = subprocess.check_output([str(START)], env=env, cwd=cwd, input=b"{}")
        ctx = json.loads(output)["hookSpecificOutput"]["additionalContext"]
        assert ("/resume" in ctx) == (stage == "active"), "offer resume for interrupted work only"
        assert "private-data" not in ctx, "checkpoint details belong on disk"
        assert len(ctx) < 900
print("ok - bounded session start and interruption hint")
