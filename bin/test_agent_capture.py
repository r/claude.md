#!/usr/bin/env python3
"""Run both launchers and the real receiver, with synthetic client programs only."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent
CLIENT = r'''#!/usr/bin/env python3
import json, os, pathlib, re, sys, urllib.request
home = pathlib.Path.home()
assert "SPOOL_UPSTREAM" not in os.environ
assert "127.0.0.1" in os.environ["NO_PROXY"].split(",")
assert "OTEL_EXPORTER_OTLP_HEADERS" not in os.environ
assert sys.argv[-1] == "test prompt"
if pathlib.Path(sys.argv[0]).name == "claude":
    assert os.environ["CLAUDE_CODE_ENHANCED_TELEMETRY_BETA"] == "1"
    assert os.environ["OTEL_TRACES_EXPORTER"] == "otlp"
    assert "OTEL_LOG_USER_PROMPTS" not in os.environ
    base = os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"]
    path = home / ".claude/projects/demo/one.jsonl"
else:
    urls = re.findall('endpoint="(http://127.0.0.1:[0-9]+)/v1/[a-z]+"', " ".join(sys.argv))
    assert len(urls) == 3 and len(set(urls)) == 1
    base = urls[0]
    path = home / ".codex/sessions/rollout-test.jsonl"
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text('{"prompt":"synthetic text only"}')
for name in ("traces", "metrics", "logs"):
    req = urllib.request.Request(base + "/v1/" + name, data=b"{}", headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=5) as res:
        assert res.status == 200
sys.exit(7 if "codex" in sys.argv[0] else 0)
'''

with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    env = dict(HOME=tmp, PATH=tmp + os.pathsep + os.environ["PATH"], OTEL_LOG_USER_PROMPTS="1",
               SPOOL_UPSTREAM="https://example.invalid", OTEL_EXPORTER_OTLP_HEADERS="never sent")
    for client, expected in [("claude", 0), ("codex", 7)]:
        path = home / client
        path.write_text(CLIENT)
        path.chmod(0o700)
        r = subprocess.run([BIN / "agent-capture", client, "test prompt"], capture_output=True, env=env, timeout=30)
        assert r.returncode == expected, r.stderr
        assert b"synthetic text" not in r.stderr + r.stdout
    folder = home / ".local/share/agent-capture"
    assert len(list((folder / "archive").rglob("*.jsonl"))) == 2
    assert (folder.stat().st_mode & 0o777) == 0o700
    assert all(x.stat().st_mode & 0o077 == 0 for x in (folder / "otel").glob("*.spool"))
    status = subprocess.check_output([BIN / "agent-capture", "status"], env=env, text=True)
    assert json.loads(status.splitlines()[0])["batches"] == 6
print("ok - session launch, dedicated loopback, private snapshot and exit status")
