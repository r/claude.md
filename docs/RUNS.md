# Bounded work across interruptions

For a linear task, use a checklist. For independent branches with different failure modes,
write a small dependency graph. Keep a single coordinator. It owns the journal and reserves
enough budget for each dispatched attempt. An agent never grants itself approval.

## Example

Save this plan in `.claude/runs/demo.json` under a scratch checkout. Keep the plan unchanged.

```json
{
  "goal": "Verify capture before a rollout",
  "budget": 5,
  "tasks": {
    "archive": {"after": [], "check": "verify says 0 missing, 0 different", "counter": "source unchanged", "limit": 2},
    "readback": {"after": ["archive"], "check": "inspect synthetic messages in Morph", "counter": "no duplicate runs", "limit": 1},
    "otlp": {"after": [], "check": "receive all three signals", "counter": "no content exported", "limit": 2}
  }
}
```

```sh
bin/run-graph .claude/runs/demo.json
bin/run-graph .claude/runs/demo.json --record otlp blocked --evidence "approval queue item 2"
bin/run-graph .claude/runs/demo.json --record archive done --evidence "verify.log, no missing or different files, source unchanged"
bin/run-graph .claude/runs/demo.json
```

The example leaves `readback` ready. The program never executes commands from a plan.
It records the coordinator's claims. Check the evidence yourself. A failed check consumes an
attempt. Record `retry` only after restoring the previous good state in an isolated workspace.
Record `blocked` for a gate or missing evidence. A dependency releases only after `done`.
Use a new plan after approval or a changed goal. Carry forward only reverified evidence.

A sibling `.events.jsonl` stores the plan digest, timestamp, task, outcome and evidence reference.
Keep both files local unless deliberately reviewed. No prompts, tokens or raw logs in the journal.
Use the same plan on resume. A changed plan or corrupt history exits 1. A run with nothing
ready and unfinished tasks exits 3. A ready or complete run exits 0. Inspect `state` to distinguish them.
File locking serializes writes on local filesystems. This tool never schedules or dispatches work.
It cannot enforce the cost of a model call, verify evidence, or reserve work for parallel writers.
