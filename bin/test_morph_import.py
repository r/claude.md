#!/usr/bin/env python3
"""Tests for bin/morph-import. A fake `morph` records what it is given: no Morph is needed."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
TOOL = HERE / "morph-import"
_loader = importlib.machinery.SourceFileLoader("mi", str(TOOL))
_spec = importlib.util.spec_from_loader("mi", _loader)
assert _spec is not None
mi = importlib.util.module_from_spec(_spec)
_loader.exec_module(mi)

checks = 0


def ok(condition: bool, what: str) -> None:
    global checks
    checks += 1
    assert condition, what


FAKE = r'''#!/usr/bin/env python3
import hashlib, json, os, shutil, sys
a = sys.argv[1:]
store = os.getcwd()
log = os.path.join(store, "calls.jsonl")
open(log, "a").write(json.dumps(a) + "\n")
if os.environ.get("FAKE_MORPH_FAIL") and a[:2] == ["session", "import"]:
    sys.stderr.write("store is read-only\n"); sys.exit(1)
if a[0] == "hash-object":
    print(hashlib.sha256(open(a[1], "rb").read()).hexdigest())
elif a[:2] == ["pipeline", "identity-hash"]:
    print("p" * 64)
elif a[:2] == ["session", "import"]:
    run, trace = a[2], a[4]
    n = len(os.listdir(os.path.join(store, "kept")))
    shutil.copy(trace, os.path.join(store, "kept", "%03d.trace.json" % n))
    shutil.copy(run, os.path.join(store, "kept", "%03d.run.json" % n))
    print("run%03d" % n)
'''

BIG = "x" * 5000
LINES = [
    {"type": "permission-mode", "permissionMode": "auto", "sessionId": "s1"},
    {"type": "user", "timestamp": "2026-11-02T10:00:00.000Z", "uuid": "u1", "cwd": "/home/x/proj", "sessionId": "s1",
     "entrypoint": "cli", "message": {"role": "user", "content": "fix the bug " + BIG}},
    {"type": "assistant", "timestamp": "2026-11-02T10:00:05.000Z", "uuid": "a1", "parentUuid": "u1",
     "message": {"role": "assistant", "model": "claude-test-1", "usage": {"input_tokens": 100, "output_tokens": 20},
                 "content": [{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "Looking."},
                             {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls " + BIG}},
                             {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "/home/x/proj/a.py"}}]}},
    {"type": "user", "timestamp": "2026-11-02T10:00:09.000Z", "uuid": "u2",
     "permissionDecision": {"decision": "accept", "source": "user_temporary"}, "toolUseResult": {"stdout": "a.py", "interrupted": False},
     "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "a.py " + BIG}]}]}},
    {"type": "user", "timestamp": "2026-11-02T10:00:10.000Z", "uuid": "u3", "toolDenialKind": "automode-blocked",
     "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t2", "is_error": True, "content": "refused"}]}},
    {"type": "attachment", "timestamp": "2026-11-02T10:00:11.000Z", "attachment": {"type": "hook_success", "stdout": "ok"}},
]


def write_session(path: pathlib.Path, lines: list, age_hours: float = 10, junk: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(item) for item in lines) + "\n"
    if junk:
        text += "this line is not json\n"
    path.write_text(text)
    t = time.time() - age_hours * 3600
    os.utime(path, (t, t))


# --- one transcript -> events ---------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    p = pathlib.Path(tmp, "s.jsonl")
    write_session(p, LINES)
    events, stats = mi.events_of(str(p), "2026-01-01T00:00:00Z")
    kinds = [e["kind"] for e in events]
    ok(kinds == ["note", "user", "note", "assistant", "tool_call", "file_read", "tool_result", "tool_result", "note", "note"],
       "every line and every part becomes an event, in order: %s" % kinds)
    ok(stats["lines"] == 7 and stats["unparsed"] == 1, "seven lines read, one of them not JSON")
    ok(events[1]["payload"]["text"].endswith(BIG) and len(events[1]["payload"]["text"]) > 5000, "a long prompt is whole")
    ok(BIG in events[4]["payload"]["text"] and BIG in events[4]["payload"]["input"], "a long command is whole")
    ok(BIG in events[6]["payload"]["text"], "a long result is whole")
    ok(events[1]["ts"] == "2026-11-02T10:00:00.000Z" and events[6]["ts"] == "2026-11-02T10:00:09.000Z", "each event has its own time")
    ok(events[0]["ts"] == "2026-01-01T00:00:00Z", "a record with no time takes the last known one")
    ok(events[9]["ts"] == "2026-11-02T10:00:11.000Z" and events[9]["payload"].get("unparsed") is True, "an unparsed line is kept as a note")
    ok(events[1]["kind"] == "user" and events[3]["kind"] == "assistant", "who spoke comes from the record, not a guess")
    ok(events[6]["payload"]["meta"]["permissionDecision"]["source"] == "user_temporary", "a permission decision is kept")
    ok(events[7]["payload"]["meta"]["toolDenialKind"] == "automode-blocked" and events[7]["payload"]["is_error"], "a refusal is kept")
    ok(events[2]["payload"]["meta"]["usage"]["input_tokens"] == 100 and stats["tokens_in"] == 100 and stats["tokens_out"] == 20, "token counts are kept")
    ok(stats["model"] == "claude-test-1", "the model is found")
    ok(events[2]["payload"]["part_type"] == "thinking" and "hmm" in events[2]["payload"]["text"], "a part of an unknown kind is kept as a note")
    ok(events[8]["payload"]["record_type"] == "attachment" and "hook_success" in events[8]["payload"]["text"], "a record of another type is kept as a note")
    ok(events[4]["payload"]["tool_use_id"] == "t1" and events[6]["payload"]["tool_use_id"] == "t1", "a call and its result share an id")
    ok(events[5]["payload"]["path"] == "/home/x/proj/a.py", "a file read names its path")
    ok(events[6]["payload"]["tool_use_result"]["stdout"] == "a.py", "the harness's own result record is kept")
    ok([e["seq"] for e in events] == list(range(10)), "events are numbered in order")

# --- end to end ----------------------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    archive, store = root / "archive", root / "store"
    fake = root / "morph"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    (store / ".morph").mkdir(parents=True)
    (store / "kept").mkdir()
    env = dict(os.environ, MORPH_BIN=str(fake), SESSION_ARCHIVE=str(archive), MORPH_IMPORT_STORE=str(store), MORPH_IMPORT_FLOOR_GB="0")

    def run(*a: str, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOL), *a], capture_output=True, text=True, env=dict(env, **extra))

    r = run("status")
    ok(r.returncode == 2 and "no archive" in r.stderr, "no archive: exit 2")

    a = archive / "nucs" / "claude" / "-home-x-proj" / "aaaa.jsonl"
    b = archive / "laptop" / "seat-1" / "-Users-x-app" / "bbbb.jsonl"
    sub = archive / "nucs" / "claude" / "-home-x-proj" / "aaaa" / "subagents" / "agent-1.jsonl"
    live = archive / "nucs" / "claude" / "-home-x-proj" / "cccc.jsonl"
    write_session(a, LINES)
    write_session(b, LINES[:3], junk=False)
    write_session(sub, LINES[1:3], junk=False)
    write_session(live, LINES, age_hours=1)
    write_session(archive / "nucs" / "claude" / "-home-x-proj" / "aaaa.jsonl.superseded-20261101T000000Z", LINES)
    write_session(archive / "nucs" / "waived.jsonl", [{"kind": "x"}], junk=False)

    r = run("run", "--dry-run")
    ok(r.returncode == 0 and "to import: 3" in r.stdout and "not quiet for 6 hours yet: 1" in r.stdout, "the plan: three finished, one still live\n" + r.stdout)
    ok(not (store / ".morph-import" / "imported.jsonl").exists() and not (store / "calls.jsonl").exists(), "--dry-run writes nothing and calls nothing")

    r = run("run")
    ok(r.returncode == 0 and "imported 3" in r.stdout and "still settling 1" in r.stdout, "three sessions imported\n" + r.stdout + r.stderr)
    kept = sorted(os.listdir(store / "kept"))
    ok(len(kept) == 6, "each session is one trace and one run")
    traces = [json.loads((store / "kept" / k).read_text()) for k in kept if k.endswith(".trace.json")]
    runs = [json.loads((store / "kept" / k).read_text()) for k in kept if k.endswith(".run.json")]
    first = [t for t in traces if t["events"][0]["payload"]["archive_key"].endswith("aaaa.jsonl")][0]
    ok(first["type"] == "trace" and first["events"][0]["payload"]["host"] == "nucs", "the trace opens with where the session came from")
    ok(len(first["events"]) == 11 and [e["seq"] for e in first["events"]] == list(range(11)), "one source event plus ten, numbered")
    ok(any(BIG in e["payload"].get("text", "") for e in first["events"]), "the stored trace holds the long text whole")
    this = [x for x in runs if x["environment"]["parameters"]["archive_key"].endswith("aaaa.jsonl")][0]
    ok(this["environment"]["parameters"]["cwd"] == "/home/x/proj" and this["environment"]["parameters"]["session_id"] == "s1", "the run names the folder and the session")
    ok(this["environment"]["parameters"]["input_tokens"] == 100 and this["environment"]["model"] == "claude-test-1", "the run carries tokens and model")
    ok(this["pipeline"] == "p" * 64 and len(this["trace"]) == 64 and this["agent"]["id"] == "claude-code-archive", "the run object has Morph's shape")
    ok(any("subagents" in t["events"][0]["payload"]["archive_key"] for t in traces), "a subagent's transcript is imported too")
    ok(not any("superseded" in t["events"][0]["payload"]["archive_key"] or "waived" in t["events"][0]["payload"]["archive_key"] for t in traces),
       "superseded copies and the small logs are not sessions")
    ok(os.listdir(store / ".morph-import") in (["imported.jsonl", "lock"], ["lock", "imported.jsonl"]), "no work files are left behind")
    rows = [json.loads(line) for line in (store / ".morph-import" / "imported.jsonl").read_text().splitlines()]
    ok(len(rows) == 3 and all(x["state"] == "imported" and len(x["sha256"]) == 64 and x["run"].startswith("run") for x in rows), "the manifest names each import")

    calls_before = len((store / "calls.jsonl").read_text().splitlines())
    r = run("run")
    ok(r.returncode == 0 and "imported 0" in r.stdout, "a second run imports nothing")
    ok(len((store / "calls.jsonl").read_text().splitlines()) == calls_before + 1, "and asks Morph for nothing but the pipeline id")

    # the same bytes under a new date: hashed once, then known by the date
    again = time.time() - 20 * 3600
    os.utime(b, (again, again))
    manifest_file = store / ".morph-import" / "imported.jsonl"
    ok("to import: 0" in run("status").stdout and len(manifest_file.read_text().splitlines()) == 3, "status still writes nothing")
    r = run("run")
    ok(r.returncode == 0 and "imported 0" in r.stdout, "a new date on the same bytes is not a new session\n" + r.stdout)
    last = [x for x in map(json.loads, manifest_file.read_text().splitlines()) if x["key"].endswith("bbbb.jsonl")][-1]
    ok(last["state"] == "imported" and last["mtime_ns"] == os.stat(b).st_mtime_ns,
       "its row now carries that date, so no later run reads the whole file again")
    lines_now = len(manifest_file.read_text().splitlines())
    ok(run("run").returncode == 0 and len(manifest_file.read_text().splitlines()) == lines_now, "and the row is written once")

    t = time.time() - 10 * 3600
    os.utime(live, (t, t))
    with open(a, "a") as fh:
        fh.write(json.dumps({"type": "user", "timestamp": "2026-11-03T09:00:00.000Z", "message": {"role": "user", "content": "one more"}}) + "\n")
    os.utime(a, (t, t))
    r = run("status")
    ok("to import: 2 (1 new, 1 that grew since their import)" in r.stdout, "a session that grew is imported again; a settled one is new\n" + r.stdout)
    r = run("run", "--limit", "1")
    ok(r.returncode == 0 and "imported 1" in r.stdout and "left for a later run 1" in r.stdout, "--limit stops after one\n" + r.stdout)
    r = run("run")
    ok("imported 1" in r.stdout, "the next run takes the rest")
    r = run("status")
    ok("in the store: 4 sessions" in r.stdout and "to import: 0" in r.stdout, "status counts the store\n" + r.stdout)

    # limits and failures
    big = archive / "nucs" / "claude" / "-home-x-proj" / "dddd.jsonl"
    write_session(big, [{"type": "user", "timestamp": "2026-11-04T00:00:00Z", "message": {"role": "user", "content": "y" * 3_000_000}}], junk=False)
    r = run("run", MORPH_IMPORT_MAX_MB="1")
    ok(r.returncode == 0 and "skipped 1 as too large" in r.stdout, "a trace over the limit is skipped, not cut\n" + r.stdout)
    r = run("run", MORPH_IMPORT_MAX_MB="1")
    ok("skipped 0" in r.stdout and "imported 0" in r.stdout, "and is not tried again while it is the same size")
    ok("1 skipped as too large" in run("status").stdout, "status lists it")

    e = archive / "nucs" / "claude" / "-home-x-proj" / "eeee.jsonl"
    write_session(e, LINES[:3], junk=False)
    r = run("run", MORPH_IMPORT_FLOOR_GB="1000000")
    ok(r.returncode == 0 and "stopped: under" in r.stdout and "imported 0" in r.stdout, "under the free-space floor it stops and says so\n" + r.stdout)
    r = run("run", FAKE_MORPH_FAIL="1")
    ok(r.returncode == 1 and "failed 1" in r.stdout and "exit 1" in r.stderr and "read-only" not in r.stderr, "a Morph error fails that session and the run\n" + r.stdout + r.stderr)
    ok(not any(x.startswith("import-") for x in os.listdir(store / ".morph-import")), "a failed import leaves no work folder")
    r = run("run")
    ok(r.returncode == 0 and "imported 1" in r.stdout, "the failed session is tried again on the next run")

    r = run("run", MORPH_BIN=str(root / "nope"), PATH="/nonexistent", HOME=str(root))
    ok(r.returncode == 2 and "no morph binary" in r.stderr, "no morph: exit 2")
    r = run("run", MORPH_IMPORT_STORE=str(root / "empty"))
    ok(r.returncode == 2 and "not a Morph store" in r.stderr and "morph init" in r.stderr, "no store: exit 2, with the command that makes one")

    pair = root / "split.jsonl"
    split = dict(LINES[2], message=dict(LINES[2]["message"], id="same"))
    write_session(pair, [split, split], junk=False)
    _, total = mi.events_of(str(pair), "fallback")
    ok(total["tokens_in"] == 100 and total["tokens_out"] == 20, "split Claude replies count once")

    rollout = archive / "box" / "codex" / "2026" / "rollout-1.jsonl"
    def record(kind, **values):
        return {"timestamp": "2026-12-01T00:00:01Z", "type": kind, "payload": values}

    records = [
        record("session_meta", id="thread-42", cwd="/project", base_instructions="system only"),
        record("turn_context", model="test-model", turn_id="t"),
        record("response_item", type="message", role="developer", content=[{"text": "context only"}]),
        record("response_item", type="message", role="user", content=[{"type": "input_text", "text": BIG}]),
        record("event_msg", type="user_message", message=BIG),
        record("response_item", type="function_call", name="exec_command", arguments='{"cmd":"date"}', call_id="a"),
        record("response_item", type="function_call_output", output=BIG, call_id="a"),
        record("response_item", type="custom_tool_call", name="patch", input=BIG, call_id="b"),
        record("response_item", type="custom_tool_call_output", output="ok", call_id="b"),
        record("response_item", type="message", role="assistant", content=[{"type": "output_text", "text": BIG}]),
        record("event_msg", type="task_complete", last_agent_message=BIG),
        record("token_usage_record", usage={"input_tokens": 5, "output_tokens": 7}),
        record("event_msg", type="token_count", info={"total_token_usage": {"input_tokens": 5, "output_tokens": 7}}),
    ]
    write_session(rollout, records, junk=False)
    seq, stats = mi.events_of(str(rollout), "fallback")
    primary = [x for x in seq if x["kind"] != "note"]
    ok([x["kind"] for x in primary] == ["user", "tool_call", "tool_result", "tool_call", "tool_result", "assistant"],
       "Codex prompts, replies and both call forms, without event duplicates")
    ok(all(x["payload"]["text"] == BIG for x in [primary[0], primary[2], primary[-1]]), "Codex long text survives")
    ok([x["payload"]["tool_use_id"] for x in primary[1:-1]] == ["a","a","b","b"], "pair calls")
    ok(stats["tokens_in"] == 5 and stats["tokens_out"] == 7, "avoid double-counting usage")
    r = run("run")
    ok("imported 1" in r.stdout, "import Codex")
    run_obj = json.loads(sorted((store / "kept").glob("*.run.json"))[-1].read_text())
    env_record = run_obj["environment"]
    ok(run_obj["agent"]["id"] == "codex-archive" and env_record["model"] == "test-model" and
       env_record["parameters"]["session_id"] == "thread-42", "identity for correlation")
    ok("imported 0" in run("run").stdout, "no duplicate on replay")
    records[0]["payload"]["id"] = "thread-43"
    write_session(rollout, records, junk=False)
    ok("imported 1" in run("run").stdout, "same-length replacement must be indexed")

    # A count that is not a whole number is no count. It must never stop the import of the rest.
    odd = archive / "box" / "codex" / "2026" / "rollout-2.jsonl"
    write_session(odd, [
        record("session_meta", id="thread-44", cwd="/project"),
        record("token_usage_record", usage={"input_tokens": {"total": 5}, "output_tokens": "1.5k"}),
        record("event_msg", type="token_count", info={"total_token_usage": {"input_tokens": [5], "output_tokens": 7}}),
    ], junk=False)
    _, stats = mi.events_of(str(odd), "fallback")
    ok(stats["tokens_in"] == 0 and stats["tokens_out"] == 7, "a Codex token count that is not a number counts as none")
    write_session(pair, [dict(split, message=dict(split["message"], usage={"input_tokens": "many", "output_tokens": 3}))], junk=False)
    _, stats = mi.events_of(str(pair), "fallback")
    ok(stats["tokens_in"] == 0 and stats["tokens_out"] == 3, "and so does a Claude one")
    write_session(pair, [dict(split, message=dict(split["message"], usage={"input_tokens": True, "output_tokens": 1.9}))], junk=False)
    _, stats = mi.events_of(str(pair), "fallback")
    ok(stats["tokens_in"] == 0 and stats["tokens_out"] == 0, "true is not 1 token, and 1.9 is not 1: %s" % stats)
    r = run("run")
    ok(r.returncode == 0 and "imported 1" in r.stdout, "the session with the odd count is imported\n" + r.stdout + r.stderr)

    import fcntl
    with open(store / ".morph-import" / "lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        r = run("run")
        ok(r.returncode == 3 and "another run holds the lock" in r.stdout, "a second run steps aside")


def world(root: pathlib.Path):
    """A new archive and store with the fake morph: (archive, store, run, keys Morph was given)."""
    archive, store = root / "archive", root / "store"
    fake = root / "morph"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    (store / ".morph").mkdir(parents=True)
    (store / "kept").mkdir()
    env = dict(os.environ, MORPH_BIN=str(fake), SESSION_ARCHIVE=str(archive), MORPH_IMPORT_STORE=str(store), MORPH_IMPORT_FLOOR_GB="0")

    def run(*a: str, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOL), *a], capture_output=True, text=True, env=dict(env, **extra))

    def given() -> list:
        return sorted(os.path.basename(json.loads(x.read_text())["environment"]["parameters"]["archive_key"])
                      for x in (store / "kept").glob("*.run.json"))

    return archive, store, run, given


# --- one session that cannot be read must not stop the ones after it --------------------
with tempfile.TemporaryDirectory() as tmp:
    archive, store, run, given = world(pathlib.Path(tmp))
    folder = archive / "h" / "claude" / "p"
    for name in "ade":
        write_session(folder / (name + ".jsonl"), LINES[:3], junk=False)
    write_session(folder / "b.jsonl", LINES[:3], junk=False)
    with open(folder / "b.jsonl", "a") as fh:
        # Deeper than the JSON parser goes. Python 3.14 takes 100,000 levels, so ten times that.
        fh.write("[" * 1000000 + "]" * 1000000 + "\n")
    t = time.time() - 10 * 3600
    os.utime(folder / "b.jsonl", (t, t))
    write_session(folder / "c.jsonl", [dict(LINES[2], message=dict(LINES[2]["message"], id=["a list"]))], junk=False)
    for attempt, imported in ((1, 3), (2, 0)):
        r = run("run")
        ok(r.returncode == 1 and "imported %d," % imported in r.stdout and "failed 2," in r.stdout,
           "run %d: the sessions after a bad one are imported, once, and the run says it failed\n%s%s" % (attempt, r.stdout, r.stderr[-300:]))
        ok("Traceback" not in r.stderr, "a bad session is one line, not a traceback")
        summary = [line for line in r.stdout.splitlines() if "failed:" in line]
        ok(len(summary) == 2 and "b.jsonl" in summary[0] and "RecursionError" in summary[0]
           and "c.jsonl" in summary[1] and "TypeError" in summary[1], "the summary names each bad session and the fault: %s" % summary)
    ok(given() == ["a.jsonl", "d.jsonl", "e.jsonl"], "each good session went to Morph once: %s" % given())
    ok("to import: 2 " in run("status").stdout, "the two bad ones still wait; nothing hides them")

# --- sessions that cannot be read do not count as a broken Morph --------------------------
with tempfile.TemporaryDirectory() as tmp:
    archive, store, run, given = world(pathlib.Path(tmp))
    folder = archive / "h" / "claude" / "p"
    for name in "abcd":  # four that no run can read, ahead of the good ones
        write_session(folder / (name + ".jsonl"), [dict(LINES[2], message=dict(LINES[2]["message"], id=["a list"]))], junk=False)
    for name in "yz":
        write_session(folder / (name + ".jsonl"), LINES[:3], junk=False)
    r = run("run", FAKE_MORPH_FAIL="1")  # Morph refuses y and z: two failures of its own, not five
    tried = [json.loads(line) for line in (store / "calls.jsonl").read_text().splitlines()]
    tried = [a for a in tried if a[:2] == ["session", "import"]]
    ok("five failures" not in r.stderr and len(tried) == 2 and "failed 6," in r.stdout,
       "four unreadable sessions and two Morph failures do not stop the run: %d tried\n%s%s" % (len(tried), r.stdout, r.stderr[-400:]))

# --- a manifest row cut short by a crash costs one more import, not two ------------------
with tempfile.TemporaryDirectory() as tmp:
    archive, store, run, given = world(pathlib.Path(tmp))
    for name in "ab":
        write_session(archive / "h" / "claude" / "p" / (name + ".jsonl"), LINES[:3], junk=False)
    ok("imported 2," in run("run").stdout, "two sessions")
    manifest_file = store / ".morph-import" / "imported.jsonl"
    manifest_file.write_bytes(manifest_file.read_bytes()[:-40])  # b's row: no closing brace, no line ending
    ok("imported 1," in run("run").stdout, "the session whose row was lost is imported again")
    r = run("run")
    ok(r.returncode == 0 and "imported 0," in r.stdout, "and then never again: the new row is a line of its own\n" + r.stdout)
    ok(given() == ["a.jsonl", "b.jsonl", "b.jsonl"], "Morph was given: %s" % given())

    def whole(line: str) -> bool:
        try:
            return isinstance(json.loads(line), dict)
        except ValueError:
            return False

    ok([whole(line) for line in manifest_file.read_text().splitlines()] == [True, False, True],
       "only the cut row does not parse")

print("ok — %d morph-import checks passed" % checks)
