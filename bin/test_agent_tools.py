#!/usr/bin/env python3
"""Regression tests for local, counts-only inspection."""
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def output(tool, *args):
    data = subprocess.check_output([sys.executable, str(HERE / tool), *args], text=True)
    assert "skipped-private-text" not in data
    return json.loads(data)


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    (folder / "AGENTS.md").write_text("skipped-private-text" * 2000)
    (folder / "rules").mkdir()
    (folder / "rules/loops.md").write_text("---\npaths: ['a']\n---\nscoped")
    (folder / "settings.json").write_text('{"env":{"name":"skipped-private-text"}}')
    graph = output("context-map", "--json", "--root", tmp, "--project", tmp)
    assert graph["files"]["rules/loops.md"]["group"] == "scoped"
    assert any("budget" in x for x in graph["warnings"])
    graph = output("context-map", "--json", "--impact", "skills/homelab/SKILL.md")
    assert ["agents/infra-reviewer.md", "preloads", "skills/homelab/SKILL.md"] in graph["edges"]
    assert len(graph["files"]) == 3
    graph = output("context-map", "--json")
    assert ["settings.json", "PreToolUse", "hooks/guardrail.py"] in graph["edges"] or [
        "settings.base.json", "PreToolUse", "hooks/guardrail.py"] in graph["edges"]
    assert not any(x.startswith("missing ") for x in graph["warnings"])

    now = datetime.now(timezone.utc).isoformat()
    base = {"input_tokens": 10, "output_tokens": 3}
    rows = [{"type": "assistant", "message": {"id": "same", "usage": dict(
        base, cache_creation_input_tokens=4, cache_read_input_tokens=6, output_tokens=n)}} for n in (1, 3)]
    rows += [{"type": "token_usage_record", "payload": {"response_id": "same", "usage": dict(
        base, cached_input_tokens=6, reasoning_output_tokens=2)}},
        {"type": "event_msg", "payload": {"type": "token_count"}},
        {"type": "token_usage_record", "payload": {"usage": base}}]
    text = "".join(json.dumps(dict(r, timestamp=now, prompt="skipped-private-text")) + "\n" for r in rows)
    (folder / "data.jsonl").write_text(text + "junk\n")
    data = output("token-report", "--root", tmp)
    actors = {x["agent"]: x for x in data["weeks"]}
    assert actors["codex"]["total"] == 13 and actors["claude"]["total"] == 23
    assert actors["codex"]["cache_read"] == actors["claude"]["cache_read"] == 6
    assert data["coverage"] == dict(files=1, repeated_records=1, missing_id=1, malformed=1,
                                     codex_cumulative_events_ignored=1)
print("ok - agent footprint, graph and token accounting")
