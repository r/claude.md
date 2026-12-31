---
name: agent-orchestration
description: Load before delegation, a Workflow or multi-agent run, a cross-repo audit or migration, parallel research, multi-lens review, judge panel or adversarial verification. Also load to decide if work exceeds one context.
---

# Coordinating agents

## First
- Stay in one context for coupled work. Delegate only when authorized, with independent outputs
  or a need for independent review. One coordinator owns budget, shared state and synthesis.
- Write the acceptance check and an overall turn and cost cap. Give each worker its slice.
  No recursive delegation. A worker's permissions cannot expand yours.
- Sketch dependencies and write ownership. Use the loops skill for iteration and
  `docs/RUNS.md` for a durable dependency graph. Never queue parallel writers on the same file.
  Use separate worktrees for overlapping edits and integrate one verified patch at a time.

## Choose by dependency
- Independent searches can overlap. Use a read-only worker for large sources. Pass the exact
  question, paths and coverage limit. Require a reference and counterexample for risky claims.
- For a pipeline, release each item once its own prerequisites pass. Use a barrier only for
  joint decisions. A gate parks that branch, with the reason and rollback in the approval queue.
- Give independent reviewers different questions and the same acceptance criteria. Keep
  reproducible findings. One fixer integrates the full list and reruns the shared gate.
- For code navigation, trace entry point → implementation → callers → tests. Expand one hop at
  a time. Verify inferred relationships against a file and symbol before changing code.
  In this setup use `bin/context-map --impact PATH` for direct hook and preload relationships.

## Dispatch and return
Name the model on each Claude dispatch. Use sonnet for search, haiku for mechanical checks and
the strongest available model for judgment. Pass the relevant skill, gate, file paths, ownership
and stop rule. Workers do not inherit loaded skills. Wait for completion without busy polling.

Request DONE, DONE_WITH_CONCERNS, BLOCKED or NEEDS_CONTEXT plus paths, evidence, omissions and
the next dependency. Keep large reports in files. The coordinator verifies each result, resolves
conflicts, and records a single outcome. Never accept an unverified summary as a passing check.

For a resumable Workflow, inspect the journal before retrying. Otherwise check the plan, run
record and git state. Reuse evidence only when inputs and revision still match.
