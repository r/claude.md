#!/usr/bin/env python3
"""Tests for bin/session-archive.

What must hold: every session file reaches the archive byte for byte; nothing
in the archive is ever shortened, replaced or removed; a machine that is off
the network loses nothing; a cut connection leaves a true prefix; a client
cannot write outside its own folder; and a full disk is refused, not filled.
"""

from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional

HERE = pathlib.Path(__file__).resolve().parent
TOOL = HERE / "session-archive"
_loader = importlib.machinery.SourceFileLoader("session_archive", str(TOOL))
_spec = importlib.util.spec_from_loader("session_archive", _loader)
assert _spec is not None
sa = importlib.util.module_from_spec(_spec)
_loader.exec_module(sa)

checks = 0


def ok(condition: object, what: object) -> None:
    global checks
    checks += 1
    assert condition, what


FAKE_SSH = r'''#!/usr/bin/env python3
"""Stands in for ssh: runs the remote command here, with the server's settings.
FAKE_DOWN: the server is not reachable. FAKE_CUT=N: the connection drops after
N bytes of the client's data. FAKE_FORCE_HOST: the host the server's
authorized_keys line would force, whatever the client asked for."""
import json, os, shlex, subprocess, sys
remote = sys.argv[-1]
if os.environ.get("FAKE_DOWN") or sys.argv[-2] in os.environ.get("FAKE_DOWN_NAMES", "").split():
    sys.exit(255)
words = shlex.split(remote)
env = dict(os.environ)
env.update(json.loads(os.environ.get("FAKE_SERVER_ENV", "{}")))
env.pop("SESSION_ARCHIVE_ROOTS", None)
cmd = [sys.executable, os.environ["FAKE_REAL"]] + words[1:]
if os.environ.get("FAKE_FORCE_HOST"):
    env["SSH_ORIGINAL_COMMAND"] = remote
    cmd = cmd[:3] + [os.environ["FAKE_FORCE_HOST"]]
cut = os.environ.get("FAKE_CUT")
if not cut:
    sys.exit(subprocess.call(cmd, env=env))
proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
while True:
    line = proc.stdout.readline()
    if not line:
        break
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()
    if b'"end"' in line:
        break
proc.stdin.write(sys.stdin.buffer.read(int(cut)))
proc.stdin.close()
proc.stdout.read()
proc.wait()
sys.exit(255)
'''


def run(args: List[str], env: Dict[str, str], stdin: Optional[bytes] = None) -> "subprocess.CompletedProcess[bytes]":
    return subprocess.run([sys.executable, str(TOOL)] + args, env=env, input=stdin,
                          capture_output=True)


def tree(base: pathlib.Path) -> Dict[str, bytes]:
    return {str(p.relative_to(base)): p.read_bytes()
            for p in sorted(base.rglob("*")) if p.is_file() and p.name not in (".lock", ".session-archive")}


def superseded(base: pathlib.Path) -> List[pathlib.Path]:
    return sorted(p for p in base.rglob("*") if ".superseded-" in p.name)


BIN = bytes(range(256)) * 40  # not text, not UTF-8: the tool must never care


# --- names and places -----------------------------------------------------------

for bad in ("", "/etc/passwd", "~/x", "..", "a/../b", "a/./b", "a//b", ".hidden/x", "a/.lock",
            "a/.session-archive", "x.superseded-20260101T000000Z", "a/x.part-12", "a\nb", "a\x00b",
            "a/" + "b" * 1100):
    ok(sa.safe_rel(bad) is None, "refused as a path: {!r}".format(bad[:30]))
for good in ("claude/-proj/s.jsonl", "rota-seat@example.org/-p/s/subagents/agent-1.jsonl", "logs/waived.jsonl"):
    ok(sa.safe_rel(good) == good, good)

with tempfile.TemporaryDirectory() as tmp:
    base = pathlib.Path(tmp, "base")
    base.mkdir()
    outside = pathlib.Path(tmp, "outside")
    outside.mkdir()
    (base / "link").symlink_to(outside)
    (base / "afile").write_text("x")
    for rel, why in (("link/x.jsonl", "a planted link"), ("afile/x.jsonl", "a file where a folder goes"),
                     ("../outside/x", "dots")):
        try:
            sa.destination(str(base), rel)
            ok(False, "destination() took " + why)
        except ValueError:
            ok(True, why)
    ok(list(outside.iterdir()) == [], "nothing was made outside the archive")
    ok(sa.destination(str(base), "a/b/c.jsonl") == str(base / "a" / "b" / "c.jsonl"), "a plain path")
    ok(oct((base / "a").stat().st_mode & 0o777) == "0o700", "folders it makes are private")


with tempfile.TemporaryDirectory() as tmp:
    home = pathlib.Path(tmp)
    src = home / ".codex" / "sessions" / "2026"
    src.mkdir(parents=True)
    (src / "rollout-id.jsonl").write_bytes(b"synthetic prompt")
    (src / "other.jsonl").write_bytes(b"no")
    (src / "rollout-link.jsonl").symlink_to(src / "other.jsonl")
    arch = home / "archive"
    env = dict(HOME=tmp, PATH=os.environ["PATH"], SESSION_ARCHIVE_DIR=str(arch),
               SESSION_ARCHIVE_HOST="box", SESSION_ARCHIVE_MIN_FREE_GB="0")
    ok(run(["init", str(arch)], env).returncode == 0, "test archive")
    ok(run(["sweep"], env).returncode == 0 and not tree(arch / "box"), "Codex is opt-in")
    ok(run(["sweep", "--codex"], env).returncode == 0, "include Codex")
    ok(tree(arch / "box") == {"codex/2026/rollout-id.jsonl": b"synthetic prompt"}, "only regular rollouts")
    ok(run(["verify", "--codex"], env).returncode == 0, "Codex verifies")
    (src / "rollout-id.jsonl").write_bytes(b"changed")
    ok(run(["verify", "--codex"], env).returncode == 1, "Codex mismatch detected")

# --- the servers: a local sweep ---------------------------------------------------

with tempfile.TemporaryDirectory() as tmp:
    home = pathlib.Path(tmp)
    src = home / "src" / "projects"
    proj = src / "-proj"
    (proj / "sessA" / "subagents").mkdir(parents=True)
    (proj / "sessA" / "tool-results").mkdir()
    (proj / "memory").mkdir()
    (proj / "sessA.jsonl").write_bytes(b'{"n": 1}\n' + BIN)
    (proj / "sessA" / "subagents" / "agent-1.jsonl").write_bytes(b"sub\n")
    (proj / "sessA" / "tool-results" / "out.txt").write_bytes(BIN[:777])
    (proj / "sessB.jsonl").write_bytes(b"")
    (proj / "memory" / "MEMORY.md").write_text("notes, rewritten in place: not part of the record")
    (proj / ".DS_Store").write_text("x")
    (proj / "alias.jsonl").symlink_to(proj / "sessA.jsonl")
    arch = home / "archive"
    env = dict(os.environ, SESSION_ARCHIVE_ROOTS="main={}".format(src), SESSION_ARCHIVE_DIR=str(arch),
               SESSION_ARCHIVE_HOST="box", HOME=str(home))
    for key in ("SESSION_ARCHIVE_TO", "SESSION_ARCHIVE_SSH", "SESSION_ARCHIVE_MIN_FREE_GB",
                "SESSION_ARCHIVE_HOST_MAX_GB"):
        env.pop(key, None)
    env["SESSION_ARCHIVE_MIN_FREE_GB"] = "0"

    out = run(["sweep"], env)
    ok(out.returncode == 2 and not arch.exists(), "no archive: it stops and makes nothing")
    ok(b"init" in out.stderr, "and says how the owner makes one")
    ok(run(["init", str(arch)], env).returncode == 0, "init")
    ok(oct(arch.stat().st_mode & 0o777) == "0o700", "the archive is private to its owner")

    out = run(["sweep"], env)
    ok(out.returncode == 0, out.stderr)
    got = tree(arch / "box")
    ok(sorted(got) == ["main/-proj/sessA.jsonl", "main/-proj/sessA/subagents/agent-1.jsonl",
                       "main/-proj/sessA/tool-results/out.txt", "main/-proj/sessB.jsonl"],
       "sessions, their subagents and tool results; no notes, no hidden files, no links: {}".format(sorted(got)))
    ok(got["main/-proj/sessA.jsonl"] == (proj / "sessA.jsonl").read_bytes(), "byte for byte, binary too")
    copy = arch / "box" / "main" / "-proj" / "sessA.jsonl"
    ok(oct(copy.stat().st_mode & 0o777) == "0o600", "files are private")
    wide = [str(p) for p in arch.rglob("*") if p.stat().st_mode & 0o077]
    ok(wide == [], "nothing in the archive is open to group or others, the lock and marker too: {}".format(wide))
    ok(int(copy.stat().st_mtime) == int((proj / "sessA.jsonl").stat().st_mtime), "the time is the source's")

    touched = {str(p): p.stat().st_ctime_ns for p in (arch / "box").rglob("*") if p.is_file() and p.name != ".lock"}
    out = run(["sweep"], env)
    ok(b"0 new, 0 extended, 0 kept twice, 4 unchanged" in out.stderr and b"0.0 MB written" in out.stderr,
       "a second sweep writes nothing: {!r}".format(out.stderr))
    ok(touched == {str(p): p.stat().st_ctime_ns for p in (arch / "box").rglob("*") if p.is_file() and p.name != ".lock"},
       "and touches nothing: an unchanged file costs no write on the share")

    with open(proj / "sessA.jsonl", "ab") as handle:
        handle.write(b'{"n": 2}\n')
    out = run(["sweep"], env)
    ok(b"1 extended" in out.stderr, out.stderr)
    ok(copy.read_bytes() == (proj / "sessA.jsonl").read_bytes(), "a session that went on is extended")
    ok(superseded(arch) == [], "and nothing was set aside for it")

    ok(run(["verify"], env).returncode == 0, "verify: all whole")
    with open(proj / "sessA.jsonl", "ab") as handle:
        handle.write(b'{"n": 3}\n')
    out = run(["verify"], env)
    ok(out.returncode == 0 and b"1 behind" in out.stderr, "a live session is behind, not wrong")
    run(["sweep"], env)

    # A source rewritten in place: the archive keeps what it had, and takes the new.
    before = copy.read_bytes()
    (proj / "sessA.jsonl").write_bytes(b"rewritten, and longer than before " + BIN + BIN)
    out = run(["sweep"], env)
    ok(b"1 kept twice" in out.stderr, out.stderr)
    kept = superseded(arch)
    ok(len(kept) == 1 and kept[0].read_bytes() == before, "the old bytes are still there, whole")
    ok(copy.read_bytes() == (proj / "sessA.jsonl").read_bytes(), "and the new ones")

    # A source cut short: same rule.
    (proj / "sessA.jsonl").write_bytes(b"short")
    run(["sweep"], env)
    ok(len(superseded(arch)) == 2 and copy.read_bytes() == b"short", "a shortened source never shortens the archive")

    # A source deleted, as cleanup will one day do.
    os.remove(proj / "sessA" / "subagents" / "agent-1.jsonl")
    os.remove(proj / "sessA.jsonl")
    out = run(["sweep"], env)
    ok(out.returncode == 0 and copy.read_bytes() == b"short", "a deleted source stays in the archive")
    ok((arch / "box" / "main" / "-proj" / "sessA" / "subagents" / "agent-1.jsonl").read_bytes() == b"sub\n",
       "and so does its subagent")
    out = run(["verify"], env)
    ok(out.returncode == 0 and b"2 in the archive with no source left" in out.stderr, out.stderr)

    # verify tells a damaged copy and a missing one.
    (proj / "sessC.jsonl").write_bytes(b"cccc")
    run(["sweep"], env)
    (arch / "box" / "main" / "-proj" / "sessC.jsonl").write_bytes(b"cXcc")
    out = run(["verify"], env)
    ok(out.returncode == 1 and b"1 different" in out.stderr, out.stderr)
    os.remove(arch / "box" / "main" / "-proj" / "sessC.jsonl")
    out = run(["verify"], env)
    ok(out.returncode == 1 and b"1 missing" in out.stderr, out.stderr)
    run(["sweep"], env)

    out = run(["status"], env)
    ok(out.returncode == 0 and b"box" in out.stdout and b"2 kept twice" in out.stdout, out.stdout)

    # It refuses rather than fill a disk, and deletes nothing to make room.
    snapshot = tree(arch)
    (proj / "sessD.jsonl").write_bytes(b"dddd")
    out = run(["sweep"], dict(env, SESSION_ARCHIVE_MIN_FREE_GB="99999999"))
    ok(out.returncode == 3 and b"REFUSED" in out.stderr and tree(arch) == snapshot, "too little free space")
    out = run(["sweep"], dict(env, SESSION_ARCHIVE_HOST_MAX_GB="0.0000001"))
    ok(out.returncode == 3 and b"cap" in out.stderr and tree(arch) == snapshot, "this host's tree is over its cap")

    # The cap holds inside one run, not only at its start.
    for n in range(6):
        (proj / "bulk{}.jsonl".format(n)).write_bytes(BIN * 100)  # about 1 MB each
    out = run(["sweep", "--host", "capped"], dict(env, SESSION_ARCHIVE_HOST_MAX_GB="0.0025"))
    stored = sum(p.stat().st_size for p in (arch / "capped").rglob("*") if p.is_file())
    ok(out.returncode == 3 and b"stopped there" in out.stderr and 0 < stored <= 0.0025 * 1024 ** 3,
       "a sweep stops at the cap: {} bytes stored; {!r}".format(stored, out.stderr[-200:]))
    for n in range(6):
        os.remove(proj / "bulk{}.jsonl".format(n))
    snapshot = tree(arch)

    # One writer per host tree: a second run steps aside.
    with open(arch / "box" / ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        out = run(["sweep"], env)
        ok(out.returncode == 0 and b"another run" in out.stderr and tree(arch) == snapshot, out.stderr)
    ok(run(["sweep", "--host", "bad/name"], env).returncode == 2, "a host name is a plain name")

    # A copy that stops halfway (Ctrl-C, a full disk) leaves no partial file behind.
    place = arch / "box" / "main" / "-proj"
    (proj / "sessE.jsonl").write_bytes(b"eeee")

    def stopped(source: object, dest: "io.BufferedWriter", length: int) -> int:
        dest.write(b"ee")
        raise KeyboardInterrupt()

    whole_copy, sa.copy_bytes = sa.copy_bytes, stopped
    try:
        sa.store_local(str(proj / "sessE.jsonl"), str(place / "sessE.jsonl"))
        ok(False, "the stop did not reach the caller")
    except KeyboardInterrupt:
        ok(True, "the stop reaches the caller")
    finally:
        sa.copy_bytes = whole_copy
    ok(sorted(x.name for x in place.iterdir() if "sessE" in x.name) == [],
       "a copy that stops leaves nothing: {}".format(sorted(x.name for x in place.iterdir())))

    # A run that was killed outright leaves one. The next sweep clears it, and only when no live
    # process has that number: a partial file of a run that is still going is not touched.
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    stale = place / "sessE.jsonl.part-{}".format(gone.pid)
    busy = place / "sessF.jsonl.part-{}".format(os.getpid())
    odd = place / "sessG.jsonl.part-\u00b2"
    for part in (stale, busy, odd):
        part.write_bytes(b"ee")
    out = run(["sweep"], env)
    ok(out.returncode == 0 and not stale.exists() and b"1 partial file" in out.stderr,
       "a sweep clears the partial file of a dead run, and says so: {!r}".format(out.stderr[-300:]))
    ok(busy.exists() and odd.exists(), "one whose process is alive, or whose name holds no process number, stays")
    ok((place / "sessE.jsonl").read_bytes() == b"eeee", "and the session itself is whole")
    busy.unlink()
    odd.unlink()

    # Such a file can be what puts the tree over its cap. The sweep clears it before it asks
    # about room: else that sweep is refused, and so is each one after it.
    held = sa.tree_bytes(str(arch / "box"))
    stale.write_bytes(b"e" * 4096)
    out = run(["sweep"], dict(env, SESSION_ARCHIVE_HOST_MAX_GB=repr((held + 2048) / 1024 ** 3)))
    ok(out.returncode == 0 and not stale.exists(),
       "a partial file of a dead run does not hold the cap against the next sweep: {} {!r}".format(
           out.returncode, out.stderr[-300:]))


# --- a share with no locks must not mean "never archive, in silence" -----------------

with tempfile.TemporaryDirectory() as tmp:
    import errno

    real_flock = sa.fcntl.flock

    def no_locks(_handle: object, _how: int) -> None:
        raise OSError(errno.ENOLCK, "No locks available")

    def taken(_handle: object, _how: int) -> None:
        raise OSError(errno.EWOULDBLOCK, "Resource temporarily unavailable")

    try:
        sa.fcntl.flock = no_locks
        with sa.Locked(os.path.join(tmp, "h1")) as lock:
            ok(lock.held, "no lock service: it goes on (and says so), it does not stand aside forever")
        sa.fcntl.flock = taken
        with sa.Locked(os.path.join(tmp, "h2")) as lock:
            ok(not lock.held, "a lock another run holds: it stands aside")
    finally:
        sa.fcntl.flock = real_flock


# --- the default roots: Claude's own folder, every rota seat, the audit files ----------

with tempfile.TemporaryDirectory() as tmp:
    home = pathlib.Path(tmp)
    (home / ".claude" / "projects" / "-a").mkdir(parents=True)
    (home / ".claude" / "projects" / "-a" / "s1.jsonl").write_bytes(b"one")
    (home / ".rota" / "profiles" / "seat@example.org" / "projects" / "-b").mkdir(parents=True)
    (home / ".rota" / "profiles" / "seat@example.org" / "projects" / "-b" / "s2.jsonl").write_bytes(b"two")
    (home / ".rota" / "profiles" / "primary").symlink_to(home / ".rota" / "profiles" / "seat@example.org")
    (home / ".rota" / "profiles" / "twin").mkdir()
    (home / ".rota" / "profiles" / "twin" / "projects").symlink_to(home / ".claude" / "projects")
    (home / ".claude" / "waived.jsonl").write_bytes(b"w\n")
    (home / ".claude" / "denials.jsonl").write_bytes(b"d\n")
    (home / ".claude" / "checkpoints-contained" / "-proj").mkdir(parents=True)
    (home / ".claude" / "checkpoints-contained" / "-proj" / "waived.jsonl").write_bytes(b"cw\n")
    arch = home / "arch"
    env = {k: v for k, v in os.environ.items() if not k.startswith("SESSION_ARCHIVE_")}
    env.update(HOME=str(home), SESSION_ARCHIVE_DIR=str(arch), SESSION_ARCHIVE_HOST="box",
               SESSION_ARCHIVE_MIN_FREE_GB="0")
    run(["init", str(arch)], env)
    out = run(["sweep"], env)
    ok(out.returncode == 0, out.stderr)
    ok(sorted(tree(arch / "box")) == ["claude/-a/s1.jsonl", "logs/contained/-proj/waived.jsonl",
                                      "logs/denials.jsonl", "logs/waived.jsonl",
                                      "rota-seat@example.org/-b/s2.jsonl"],
       "every root and the audit files, each once: an alias for a seat is not a second seat: {}".format(
           sorted(tree(arch / "box"))))


# --- one file over the wire ---------------------------------------------------------

with tempfile.TemporaryDirectory() as tmp:
    base = pathlib.Path(tmp, "host")
    base.mkdir()
    source = pathlib.Path(tmp, "s.jsonl")
    source.write_bytes(b"0123456789")
    dest = base / "r" / "s.jsonl"

    def frame(offset: int, rel: str = "r/s.jsonl") -> io.BytesIO:
        wire = io.BytesIO()
        sa.send_file(wire, rel, str(source), offset)
        wire.seek(0)
        return wire

    wire = frame(0)
    ok(sa.receive_one(wire, str(base), sa.read_header(wire)) == ("new", 10), "a new file")
    wire = frame(0)
    ok(sa.receive_one(wire, str(base), sa.read_header(wire)) == ("same", 10), "the same file again changes nothing")
    source.write_bytes(b"0123456789abcdef")
    wire = frame(10)
    head = sa.read_header(wire)
    ok((head["o"], head["s"]) == (10, 16) and len(wire.getvalue()) - wire.tell() == 6, "only the tail travels")
    ok(sa.receive_one(wire, str(base), head) == ("grew", 6) and dest.read_bytes() == b"0123456789abcdef", "and is appended")

    # The sender's idea of the first bytes is wrong: nothing is appended, and the
    # stream stays in step for the file that follows.
    source.write_bytes(b"XXXXXXXXXXXXXXXXXXXXyz")
    wire = io.BytesIO()
    sa.send_file(wire, "r/s.jsonl", str(source), 16)
    sa.send_file(wire, "r/other.jsonl", str(source), 0)
    wire.seek(0)
    ok(sa.receive_one(wire, str(base), sa.read_header(wire)) == ("needfull", 0), "a tail that does not fit is refused")
    ok(dest.read_bytes() == b"0123456789abcdef", "and the archive's bytes are untouched")
    ok(sa.receive_one(wire, str(base), sa.read_header(wire))[0] == "new", "the next file is read correctly")
    wire = frame(0)
    ok(sa.receive_one(wire, str(base), sa.read_header(wire))[0] == "superseded", "sent whole, it is kept beside the old")
    ok([p.read_bytes() for p in superseded(base)] == [b"0123456789abcdef"], "the old bytes, whole")

    # A whole file that turns out to continue what is there is an extension, not a second copy.
    source.write_bytes(b"XXXXXXXXXXXXXXXXXXXXyz" + b"more")
    wire = frame(0)
    ok(sa.receive_one(wire, str(base), sa.read_header(wire))[0] == "grew" and len(superseded(base)) == 1, "a true prefix is extended")

    for rel in ("../escape.jsonl", "/abs.jsonl", "r/../../x", ".lock", "r/.hidden"):
        wire = io.BytesIO()
        wire.write((json.dumps({"p": rel, "s": 4, "o": 0, "m": 1, "h": ""}) + "\n").encode() + b"evil")
        wire.seek(0)
        ok(sa.receive_one(wire, str(base), sa.read_header(wire)) == ("rejected", 0), "rejected: " + rel)
    ok(not pathlib.Path(tmp, "escape.jsonl").exists() and not pathlib.Path(tmp, "x").exists(), "nothing left the folder")
    for numbers in ({"s": 4, "o": 9, "m": 1}, {"s": -1, "o": 0, "m": 1}, {"s": "4", "o": 0, "m": 1}):
        try:
            sa.receive_one(io.BytesIO(b"evil"), str(base), dict(numbers, p="r/n.jsonl", h=""))
            ok(False, "bad numbers were taken: {}".format(numbers))
        except ValueError:
            ok(True, "bad numbers stop the stream")


# --- laptops: push over ssh, with the transcript folder as the queue -------------------

with tempfile.TemporaryDirectory() as tmp:
    home = pathlib.Path(tmp)
    src = home / "laptop" / "projects"
    (src / "-p").mkdir(parents=True)
    one, two = src / "-p" / "one.jsonl", src / "-p" / "two.jsonl"
    one.write_bytes(b"first line\n" + BIN)
    two.write_bytes(b"second file\n")
    server = home / "server-archive"
    fake = home / "fakessh.py"
    fake.write_text(FAKE_SSH)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SESSION_ARCHIVE_", "FAKE_"))}
    env.update(HOME=str(home), SESSION_ARCHIVE_ROOTS="main={}".format(src), SESSION_ARCHIVE_HOST="lap",
               SESSION_ARCHIVE_TO="server", SESSION_ARCHIVE_SSH="{} {}".format(sys.executable, fake),
               FAKE_REAL=str(TOOL),
               FAKE_SERVER_ENV=json.dumps({"SESSION_ARCHIVE_DIR": str(server), "SESSION_ARCHIVE_MIN_FREE_GB": "0"}))
    there = server / "lap" / "main" / "-p"

    ok(run(["push", "--to", ""], dict(env, SESSION_ARCHIVE_TO="")).returncode == 2, "no server named")

    out = run(["push"], dict(env, FAKE_DOWN="1"))
    ok(out.returncode == 0 and b"not reachable; nothing sent, nothing lost" in out.stderr, out.stderr)
    ok(not server.exists(), "off the network: nothing happens, and that is not an error")

    out = run(["push"], env)
    ok(out.returncode == 2 and b"answered but could not serve" in out.stderr and b"not reachable" not in out.stderr,
       "a server with no archive is a fault to see, not a quiet 'off the network': {!r}".format(out.stderr))
    run(["init", str(server)], env)

    out = run(["push"], env)
    ok(out.returncode == 0 and b"2 new" in out.stderr, out.stderr)
    ok(tree(server / "lap") == {"main/-p/one.jsonl": one.read_bytes(), "main/-p/two.jsonl": two.read_bytes()},
       "both files, byte for byte, under this machine's name")
    out = run(["push"], env)
    ok(b"0 new, 0 extended, 0 kept twice, 2 unchanged" in out.stderr and b"0.0 MB sent" in out.stderr, out.stderr)

    with open(one, "ab") as handle:
        handle.write(b"it went on\n")
    out = run(["push"], env)
    ok(b"1 extended" in out.stderr and (there / "one.jsonl").read_bytes() == one.read_bytes(), out.stderr)
    ok(superseded(server) == [], "an extension sets nothing aside")
    ok(run(["verify", "--remote"], env).returncode == 0, "verify against the server")
    ok(run(["verify", "--remote"], dict(env, SESSION_ARCHIVE_TO="")).returncode == 2,
       "a missing destination cannot pass as a local verify")
    local = home / ".codex/sessions/rollout-laptop.jsonl"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"local prompt")
    explicit = dict(env, CODEX_HOME=str(home / ".codex"))
    target = server / "lap/codex/rollout-laptop.jsonl"
    ok(run(["push"], explicit).returncode == 0 and not target.exists(), "a normal push omits Codex")
    ok(run(["push", "--codex"], explicit).returncode == 0 and target.read_bytes() == local.read_bytes(),
       "explicit Codex archive push")
    ok(run(["verify", "--remote", "--codex"], explicit).returncode == 0, "verify Codex copy")

    # Rewritten on the laptop: the server refuses the tail, gets the whole file, keeps both.
    old = one.read_bytes()
    one.write_bytes(b"a different session entirely, and longer " + BIN + BIN)
    out = run(["push"], env)
    ok(out.returncode == 0 and b"1 kept twice" in out.stderr, out.stderr)
    ok([p.read_bytes() for p in superseded(server)] == [old], "the server still has the old bytes")
    ok((there / "one.jsonl").read_bytes() == one.read_bytes(), "and has the new")

    # Shortened on the laptop.
    two.write_bytes(b"sec")
    out = run(["push"], env)
    ok(b"1 kept twice" in out.stderr and (there / "two.jsonl").read_bytes() == b"sec" and len(superseded(server)) == 2, out.stderr)

    # The connection drops in the middle of a large new file.
    big = src / "-p" / "big.jsonl"
    big.write_bytes(BIN * 400)  # about 4 MB
    out = run(["push"], dict(env, FAKE_CUT="1500000"))
    ok(out.returncode == 0, out.stderr)
    partial = (there / "big.jsonl").read_bytes() if (there / "big.jsonl").exists() else b""
    ok(0 < len(partial) < big.stat().st_size and big.read_bytes().startswith(partial),
       "a cut connection leaves a true prefix ({} of {} bytes)".format(len(partial), big.stat().st_size))
    out = run(["push"], env)
    ok(out.returncode == 0 and (there / "big.jsonl").read_bytes() == big.read_bytes(), "the next push finishes it")
    ok(len(superseded(server)) == 2, "and the cut made no second copy")
    ok(run(["verify", "--remote"], env).returncode == 0, "verify agrees")

    # Two names for the one server: the first is out of reach, the second answers.
    (src / "-p" / "roaming.jsonl").write_bytes(b"sent from a cafe")
    out = run(["push"], dict(env, SESSION_ARCHIVE_TO="server-at-home server-on-tailnet",
                             FAKE_DOWN_NAMES="server-at-home"))
    ok(out.returncode == 0 and b"server-at-home is not reachable" in out.stderr
       and b"push to server-on-tailnet: 1 new" in out.stderr, out.stderr)
    ok((there / "roaming.jsonl").read_bytes() == b"sent from a cafe", "the second name got it")

    # verify sees a damaged copy on the server.
    good = (there / "two.jsonl").read_bytes()
    (there / "two.jsonl").write_bytes(b"sEc")
    ok(run(["verify", "--remote"], env).returncode == 1, "a damaged server copy is found")
    (there / "two.jsonl").write_bytes(good)

    # verify must not read "busy" as "everything is missing".
    with open(server / "lap" / ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        out = run(["verify", "--remote"], env)
        ok(out.returncode == 2 and b"did not list its files" in out.stderr and b"missing" not in out.stderr, out.stderr)

    # The cap holds inside one connection: a key holder cannot fill the server.
    used = sum(p.stat().st_size for p in (server / "lap").rglob("*") if p.is_file())
    for n in range(6):
        (src / "-p" / "bulk{}.jsonl".format(n)).write_bytes(BIN * 100)  # about 1 MB each
    cap_gb = (used + 2.5 * 1024 * 1024) / 1024 ** 3
    tight = dict(env, FAKE_SERVER_ENV=json.dumps({"SESSION_ARCHIVE_DIR": str(server), "SESSION_ARCHIVE_MIN_FREE_GB": "0",
                                                  "SESSION_ARCHIVE_HOST_MAX_GB": repr(cap_gb)}))
    out = run(["push"], tight)
    now_used = sum(p.stat().st_size for p in (server / "lap").rglob("*") if p.is_file())
    ok(out.returncode == 3 and b"refused part way" in out.stderr, out.stderr[-300:])
    ok(used < now_used <= used + 2.5 * 1024 * 1024 + 4096,
       "it took what fitted and no more: {} more bytes".format(now_used - used))
    out = run(["push"], env)
    ok(out.returncode == 0 and all((there / "bulk{}.jsonl".format(n)).read_bytes() == BIN * 100 for n in range(6)),
       "with room again, the next push finishes: {!r}".format(out.stderr[-200:]))

    # The server is short of room: it says so before a byte moves.
    (src / "-p" / "late.jsonl").write_bytes(b"late")
    full = dict(env, FAKE_SERVER_ENV=json.dumps({"SESSION_ARCHIVE_DIR": str(server),
                                                 "SESSION_ARCHIVE_MIN_FREE_GB": "99999999"}))
    out = run(["push"], full)
    ok(out.returncode == 3 and b"REFUSED" in out.stderr and not (there / "late.jsonl").exists(), out.stderr)

    # The server's key line names the host. A client cannot pick another folder.
    out = run(["push"], dict(env, SESSION_ARCHIVE_HOST="someone-else", FAKE_FORCE_HOST="lap"))
    ok(out.returncode == 0 and not (server / "someone-else").exists() and (there / "late.jsonl").exists(),
       "the host comes from the server's side, never from the client")

    # A hostile client talking to serve directly.
    sentinel = home / "sentinel.txt"
    sentinel.write_text("untouched")
    payload = b""
    for rel in ("../../sentinel.txt", str(sentinel), "main/../../../sentinel.txt", ".lock", "main/-p/honest.jsonl"):
        payload += (json.dumps({"p": rel, "s": 4, "o": 0, "m": 1, "h": ""}) + "\n").encode() + b"evil"
    payload += b'{"done": true}\n'
    senv = dict(env, SESSION_ARCHIVE_DIR=str(server), SESSION_ARCHIVE_MIN_FREE_GB="0")
    out = run(["serve", "lap"], senv, stdin=payload)
    summary = json.loads(out.stdout.splitlines()[-1])
    ok(out.returncode == 0 and summary["rejected"] == 4 and summary["new"] == 1, summary)
    ok(sentinel.read_text() == "untouched" and sorted(p.name for p in server.iterdir() if p.is_dir()) == ["lap"],
       "nothing outside this host's folder was written")
    out = run(["serve", "lap"], senv, stdin=b'{"p": "main/-p/x.jsonl", "s": 10, "o": 0, "m": 1, "h": ""}\nshort')
    summary = json.loads(out.stdout.splitlines()[-1])
    ok(out.returncode == 2 and "error" in summary, "a stream cut inside a file is an error, said plainly")
    ok((there / "x.jsonl").read_bytes() == b"short", "and what arrived is kept")
    out = run(["serve", "lap"], senv, stdin=b"x" * 70000)
    ok(out.returncode == 2, "a header that never ends is not read forever")
    ok(run(["serve", "../lap"], senv, stdin=b"").returncode == 2, "serve takes a plain host name only")
    ok(run(["serve", "lap", "--hashes"], senv, stdin=b"").returncode == 0, "the hash listing reads and writes nothing")

print("ok — {} session-archive checks passed (python {})".format(checks, sys.version.split()[0]))
