#!/usr/bin/env python3
"""Run both launchers and the real receiver, with synthetic client programs only."""
import fcntl
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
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
print(json.dumps({"result": "ok"}))
sys.exit(7 if "codex" in sys.argv[0] else 0)
'''
WAITER = r'''#!/usr/bin/env python3
import pathlib, signal, sys, time
signal.signal(signal.SIGINT, lambda *_: sys.exit(7))
(pathlib.Path.home() / "waiting").write_text("")
time.sleep(20)
sys.exit(9)
'''
DIES = r'''#!/usr/bin/env python3
import pathlib, signal, time
signal.signal(signal.SIGINT, signal.SIG_DFL)
(pathlib.Path.home() / "waiting").write_text("")
time.sleep(20)
'''
DEAF = r'''#!/usr/bin/env python3
import pathlib, signal
(pathlib.Path.home() / "inherited").write_text(str(signal.getsignal(signal.SIGINT) == signal.SIG_IGN))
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
        assert json.loads(r.stdout) == {"result": "ok"}, r.stdout
    folder = home / ".local/share/agent-capture"
    assert len(list((folder / "archive").rglob("*.jsonl"))) == 2
    assert (folder.stat().st_mode & 0o777) == 0o700
    assert all(x.stat().st_mode & 0o077 == 0 for x in (folder / "otel").glob("*.spool"))
    status = subprocess.check_output([BIN / "agent-capture", "status"], env=env, text=True)
    assert json.loads(status.splitlines()[0])["batches"] == 6
    # A disk limit a person set reaches the snapshot. A location override does not.
    # A step that fails is reported, and the steps after it still run: the index is refreshed.
    (folder / "morph").mkdir(mode=0o700)
    (folder / "morph" / ".morph").mkdir()
    (home / "morph").write_text("#!/bin/sh\n[ -e \"$HOME/morph-broken\" ] && exit 1\n"
                                "[ -e \"$HOME/morph-slow\" ] && sleep 2\n"
                                "echo called >> \"$HOME/morph-called\"\necho id\n")
    (home / "morph").chmod(0o700)
    full = dict(env, SESSION_ARCHIVE_MIN_FREE_GB="999999999", SESSION_ARCHIVE_DIR=str(home / "elsewhere"))
    r = subprocess.run([BIN / "agent-capture", "snapshot"], capture_output=True, env=full, timeout=30)
    assert r.returncode != 0 and b"under the floor" in r.stderr, r.stderr
    assert not (home / "elsewhere").exists()
    assert (home / "morph-called").exists(), r.stderr
    # A snapshot that fails says so, and the client's own exit status still comes back.
    r = subprocess.run([BIN / "agent-capture", "codex", "test prompt"], capture_output=True, env=full, timeout=30)
    assert r.returncode == 7 and b"snapshot" in r.stderr, r.stderr
    # The client's stdout is the client's alone: a caller reads it as one JSON object. What the
    # launcher and its snapshot steps say, the index's summary too, goes to stderr.
    assert json.loads(r.stdout) == {"result": "ok"}, r.stdout
    assert b"imported 0" in r.stderr, r.stderr

    # Each of the four limits reaches the tool that reads it. The two sessions are old enough to index.
    old = time.time() - 10 * 3600
    for source in (home / ".claude/projects/demo/one.jsonl", home / ".codex/sessions/rollout-test.jsonl"):
        os.utime(source, (old, old))
    for limit, value, said in (("SESSION_ARCHIVE_HOST_MAX_GB", "0", b"over its cap"),
                               ("MORPH_IMPORT_FLOOR_GB", "999999999", b"stopped: under"),
                               ("MORPH_IMPORT_MAX_MB", "0.000001", b"skipped 2 as too large")):
        r = subprocess.run([BIN / "agent-capture", "snapshot", "--codex"], capture_output=True,
                           env=dict(env, **{limit: value}), timeout=30)
        assert said in r.stdout + r.stderr, (limit, r.stdout, r.stderr)

    # An index that fails is a failed snapshot. Only "another run holds it" is fine.
    (home / "morph-broken").write_text("")
    r = subprocess.run([BIN / "agent-capture", "snapshot", "--codex"], capture_output=True, env=env, timeout=30)
    assert r.returncode != 0 and b"morph-import" in r.stderr, (r.returncode, r.stderr)
    (home / "morph-broken").unlink()

    def refreshes():
        return (home / "morph-called").read_text().count("called")

    def launch(client):
        (home / "codex").write_text(client)
        (home / "waiting").unlink() if (home / "waiting").exists() else None
        p = subprocess.Popen([BIN / "agent-capture", "codex", "test prompt"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=env, start_new_session=True,
                             preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        deadline = time.monotonic() + 20
        while not (home / "waiting").exists() and p.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        return p

    # Ctrl-C goes to the client and to the launcher. The client's answer still comes back,
    # and the snapshot still runs.
    seen = refreshes()
    p = launch(WAITER)
    os.killpg(p.pid, signal.SIGINT)
    _, err = p.communicate(timeout=30)
    assert p.returncode == 7 and b"Traceback" not in err, (p.returncode, err)
    assert refreshes() > seen, err

    # A second Ctrl-C, after the client left. It can stop the snapshot step it lands on. It never
    # stops the launcher: no traceback of its own, and the client's status still comes back.
    (home / "morph-slow").write_text("")  # holds the index step open: the signal lands on a fast host too
    for gap in (0.1, 0.6):
        p = launch(WAITER)
        os.killpg(p.pid, signal.SIGINT)
        time.sleep(gap)
        os.killpg(p.pid, signal.SIGINT)
        _, err = p.communicate(timeout=30)
        assert p.returncode == 7 and b'agent-capture", line' not in err, (gap, p.returncode, err)
    (home / "morph-slow").unlink()

    # A client that a signal killed: the status a shell gives, 128 plus the signal.
    p = launch(DIES)
    os.killpg(p.pid, signal.SIGINT)
    _, err = p.communicate(timeout=30)
    assert p.returncode == 130, (p.returncode, err)

    # A caller that ignores Ctrl-C (a background job) still hands that to the client.
    (home / "codex").write_text(DEAF)
    r = subprocess.run([BIN / "agent-capture", "codex", "test prompt"], capture_output=True, env=env, timeout=30,
                       preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
    assert r.returncode == 0 and (home / "inherited").read_text() == "True", r.stderr

    # Another run holds the index: it does the work, and this snapshot has not failed.
    with open(folder / "morph" / ".morph-import" / "lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        r = subprocess.run([BIN / "agent-capture", "snapshot", "--codex"], capture_output=True, env=env, timeout=30)
    assert r.returncode == 0 and b"holds the lock" in r.stdout, (r.returncode, r.stdout, r.stderr)

    # A step that cannot start is one failed step. The steps after it still run.
    copy = home / "bin"
    shutil.copytree(BIN, copy)
    (copy / "session-archive").chmod(0o600)
    seen = refreshes()
    r = subprocess.run([copy / "agent-capture", "snapshot"], capture_output=True, env=env, timeout=30)
    assert r.returncode != 0 and refreshes() > seen, r.stderr
print("ok - session launch, dedicated loopback, private snapshot, clean stdout, disk limits, exit status and Ctrl-C")
