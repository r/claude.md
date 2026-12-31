#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
from pathlib import Path

TOOL = Path(__file__).with_name("run-graph")


def invoke(*args, rc=0):
    res = subprocess.run([sys.executable, str(TOOL), str(path), *args], capture_output=True, text=True)
    assert res.returncode == rc, (args, res.stdout, res.stderr)
    return json.loads(res.stdout) if res.stdout else {}


def record(task, result, rc=0):
    return invoke("--record", task, result, "--evidence", "tests.log", rc=rc)


with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "plan.json"
    step = {"after": [], "limit": 2, "check": "check", "counter": "cost"}
    plan = {"goal": "exercise branches", "budget": 5,
            "tasks": {"a": step, "b": step, "c": dict(step, after=["b"]), "d": dict(step, after=["a"])}}
    path.write_text(json.dumps(plan))
    assert invoke()["ready"] == ["a", "b"]
    record("c", "done", 1)
    assert invoke()["remaining"] == 5
    assert record("a", "blocked")["ready"] == ["b"]
    assert record("b", "retry")["remaining"] == 3
    assert record("b", "done")["ready"] == ["c"]
    record("b", "done", 1)
    assert record("c", "done", 3)["waiting"] == ["d"]
    assert invoke(rc=3)["blocked"] == ["a"]
    path.write_text(json.dumps(dict(plan, goal="different")))
    invoke(rc=1)
    path = path.with_name("cycle.json")
    path.write_text(json.dumps(dict(plan, tasks={"a": dict(step, after=["a"])})))
    invoke(rc=1)
    path.write_text(json.dumps(dict(plan, tasks={"a": dict(step, after=["x"])})))
    invoke(rc=1)
    path.write_text(json.dumps(dict(plan, tasks={"a": step})))
    record("a", "retry")
    assert record("a", "retry", 3)["blocked"] == ["a"]
    path = path.with_name("cap.json")
    path.write_text(json.dumps(dict(plan, budget=1)))
    assert record("a", "done", 3)["remaining"] == 0
    record("b", "done", 1)
    path = path.with_name("last.json")
    path.write_text(json.dumps(dict(plan, tasks={"a": step})))
    assert record("a", "done")["state"] == "complete"
    assert invoke()["done"] == ["a"]
print("ok - blocked branches, replay, plan identity, dependencies, retry and total caps")
