---
name: loops
description: Load before /loop, /goal, autopilot, scheduled or recurring work, an iterating Workflow, keep-trying requests, benchmarking, optimization, a long unattended run or resuming a LEDGER.md experiment.
---

# Bounded agent loops

## First
- No checker, no loop. Fix the goal, allowed edits, checker, counter-metric and budget first.
- Use an isolated clean worktree on a dedicated branch. Preserve the original checkout.
- Never loop on deploys, infrastructure, paid calls, sensitive actions or outward side effects.
  Follow the global gates and `/safe-change`. Queue the affected step and continue independent work.
- An interactive first run needs agreement on the spec. A bounded `/goal` or autopilot request
  supplies it. A schedule requires prior approval. Stop if no safe, testable action remains.
- Cap turns, cost and attempts. Stop after three consecutive misses or the cap, whichever comes
  first. A repair gets at most five attempts and needs a new approach after three failed fixes.
  If a fresh reviewer is required and unavailable, record that gap.

## One attempt
1. Measure the baseline. Require both a quality gate and an acceptance check tied to the request.
   For optimization, define a meaningful improvement and one value that must hold. For fewer
   tokens, require the same tasks solved, review coverage and safety checks. Count failures too.
2. Change one thing. Run the cheapest relevant check. A winner must pass the full gate and the
   counter-metric. A faster answer with missing acceptance evidence fails.
3. Keep a verified gain with an atomic commit. Reject in a disposable worktree, preserving
   evidence outside it. Reverse only your own isolated patch. Stop if ownership is uncertain.
   Never reset a shared checkout or discard user edits.
4. Record every attempt. Keep the spec and checker fixed. Periodically and at the end, run
   an independent holdout that the optimizer cannot edit or tune against. A disagreement
   invalidates the gain. Recheck the last accepted baseline.
5. Report the measured result, rulings, deferred items and stop reason. For a conversation-only
   goal judge, print the command result and commit id. Include the cap in the goal.

## Branches and resume
A single coordinator owns `.claude/runs/<name>.md`. Include the plan path, revision, remaining
budget, last evidence and next action. After interruption, compare the file with git status and
history. Recheck interrupted side effects before repeating anything. Do not rely on chat history.

For branching work, use `~/.claude/bin/run-graph PLAN.json` if installed. The example is in
`docs/RUNS.md`. Read only ready tasks. Record each outcome with `--record TASK done|retry|blocked`
and `--evidence`. A block leaves unrelated tasks ready. An exhausted budget ends the run.
Where available, configure unattended workers to deny instead of prompting. Never turn a refusal
into an automatic approval.

## The experiment ledger (`LEDGER.md`)

Per-project, append-only, repo root (or `docs/` if the project keeps docs there). One block per
attempt — this is provenance and it's what `/resume` reads to reconstruct a loop's history:

```markdown
## 2026-07-03 — <one-line hypothesis>
- **Change:** what was actually edited (files / approach)
- **Gate:** green | red (which check failed)
- **Metric:** <before> → <after>  (checker: `<command>`)
- **Counter:** <before> → <after>  (the metric that had to not regress)
- **Verdict:** kept (commit `<sha>`) | rolled back
- **Why:** the one sentence that makes this entry worth keeping
```

Cheap to write, and it turns a pile of attempts into a searchable record of what was tried and what
the evidence said — the thing you wish you had the *next* time you touch the same code.
