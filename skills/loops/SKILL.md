---
name: loops
description: How to run an agent in a keep-or-rollback loop. Load BEFORE any recurring or autonomous iteration: /loop, /goal, "autopilot", an iterating Workflow, a cron or scheduled agent, "keep trying until it is better", a benchmark or optimization run, or any long walk-away run. Also holds the LEDGER.md entry format. It says where each kind of work sits on the autonomy slider and what a loop must have before it starts.
---

# Loop engineering: running an agent in a keep-or-rollback loop

## First

- **No checker, no loop.** Name the checker and its counter-metric before the first iteration.
- A clean tree on a dedicated branch. Keep is a commit; reject is `git reset --hard`. Never `main`.
- **Infra, deploys, anything outward-facing or paid never loop.** They go through `/safe-change`,
  one reviewed step at a time. The gate is in `CLAUDE.md`.
- A stop condition that is not the wall clock: budget, three rounds with no gain, or a cap.
- Every attempt goes into `LEDGER.md`. Never weaken the checker to get a pass.
- **Rulings, not stalls.** A running plan does not wait on a person for a judgment call. Decide,
  and write one line in the run file: `Ruling: <decision> — <why> — <what it costs if wrong>`.
- **Four things stop a branch, and only these:** a step that cannot be undone, a security-sensitive
  action, a side effect outside the worktree, and a plan where every path forward is a guess. The
  first three are gates in `CLAUDE.md`: queue the step and go on with the rest. The fourth: write
  what is unknown, park that branch, go on with the rest.
- **After a compaction, trust the run file and `git log` over your own memory.** The run file names
  its plan on line one; a file for another plan is not yours.
- **A fix loop has five rounds at most.** Rounds four and five get a fresh worker. Then park the
  item with a ruling: never a silent discard.
- The closing summary lists `Rulings I made` and `Deferred`.

The frame (Karpathy's *Software 3.0* / autoresearch): the unit of work is the **task**, not the
prompt. You design a *loop* — propose → run → measure → keep-or-rollback → log → repeat — and you
sit on the **autonomy slider**, as hot or cold as the blast radius allows. The one law:

> **A loop without high-fidelity feedback is an expensive hallucination.**
> Define the checker *before* you start looping. No checker → no loop.

## The five things every loop must have

1. **A checker, defined first.** Either
   - a **scalar** — one command that prints a number where lower-or-higher is unambiguously better
     (p95 latency, bundle bytes, coverage %, benchmark score, failing-test count), or
   - a **boolean gate** — the project's quality gate (`ruff` + `mypy` + `pytest`, or whatever the
     repo defines) plus an explicit task-satisfaction check.
   The scalar is the *gradient* (which candidate wins); the gate is a *hard filter* (any candidate
   that isn't green is rejected outright, no matter what the scalar says). If you can't name the
   checker, you're not ready to loop — stop and build it, or do the work by hand.

   **And a counter-metric, named at the same time.** Every scalar gets one paired metric that must
   not regress — the anti-Goodhart clause. Optimizing p95 latency? Correctness and coverage are the
   counters. Shrinking the bundle? Startup time and test count. A loop pointed at one number will
   find the cheat that moves it, and the cheat almost always shows up as damage somewhere the scalar
   can't see. No counter-metric means the checker is optimizing *you*.

2. **A cheap iteration.** Karpathy's worked because one experiment was ~5 minutes. Make the
   checker fast (subset of tests, one endpoint, a micro-benchmark) or the loop is unaffordable.

3. **Trivial rollback.** Loop only where reverting a bad step costs nothing. In practice that means
   **a clean git tree on a dedicated branch**: keep = commit, reject = `git reset --hard`. Never
   loop on a dirty tree, never on `main`. This is *why* autonomous looping is safe for software and
   **not** for infra (see the slider below).

4. **A ledger.** Append every attempt to `LEDGER.md` (see below). The loop's memory is the ledger,
   not your context window — it survives compaction, resume, and hand-off.

5. **A stop condition that isn't the wall clock.** Stop on: budget exhausted, **K consecutive
   rounds with no improvement** (loop-until-dry, default K=3), or a max-iteration cap. Never leave
   an unbounded loop running unattended — that violates the "nothing fills a disk or flips behavior
   if I forget about it" rule in the global agreement.

## The loop, concretely

```
baseline = checker()                      # record starting metric / confirm gate green
best = baseline
repeat until stop:
    propose ONE change                    # smallest testable slice, guided by the spec's search space
    run the quality gate                  # HARD filter — red ⇒ rollback, log, next
    m, c = checker(), counter()           # the gradient, and the thing that must not regress
    if better(m, best) by a real margin   # strictly better; ignore noise-level wins
       and not regressed(c):              # a win bought by damage elsewhere is not a win
        commit (change + its tests/docs)  # atomic; this is the "keep"
        best = m
    else:
        git reset --hard                  # the "rollback" — clean, total
    append to LEDGER                       # hypothesis, change, gate, metric before→after, kept?, why
    every K rounds: run the frozen check   # the held-out anchor the loop never optimizes against
```

## The autonomy slider — where each kind of work sits

- **Software with a real gate + git** → hottest safe setting. Autonomous propose/keep/rollback is
  fine because rollback is `git reset` and the gate catches regressions. This is the improve-loop
  zone.
- **Docs / research / content** → warm. Loop to gather or draft, but a human reads before anything
  ships outward.
- **A declared pre-release cloud project** (`.claude/stage.json`, see the `prerelease` skill) → the
  software setting, not the infra one. Nobody's using it, `terraform apply` back is the rollback, so
  a real checker (plan diff, smoke test, health check) earns a hot loop. Money, shared blast radius,
  and unbacked deletion still queue. Declared only — never inferred to unblock a loop.
- **A worker nobody watches** (an SDK or `claude -p` run in a pipeline) → give it the harness's
  own switch, `permissions.denyInsteadOfPrompting` (2.1.319): what would have prompted is refused
  at once, and the question tool is gone. A worker that asks waits for an answer nobody gives.
- **Infra, firewall, DNS, storage, deploys, anything outward-facing or paid** → **coldest. Never
  autonomously looped.** Rollback isn't `git reset`, the "checker" is production, and a bad step can
  fill a disk or flip behavior. These go through `/safe-change` (observe-first, timestamped backup,
  explicit go-ahead) — one reviewed step at a time, not a loop.

Say the slider position out loud when you start a loop, and default one notch colder than you think
you need. The first iteration of any *interactive* loop runs in **propose-and-confirm** mode — show
the spec, the checker, and the first proposed change, and get a go-ahead — before it runs hot. A
**fully autonomous** run (cron / scheduled, no human present) can't do that handshake: it relies on
a pre-approved spec, the gate, and the ledger instead, and anything irreversible goes to the
approvals queue rather than blocking (see **Auto mode** in `CLAUDE.md`). Never let a *first-ever*
run of a new spec go fully autonomous — the propose-and-confirm happens once, interactively, before
it's ever scheduled.

**A goal is that handshake, given up front.** When I hand a session over with `/goal <condition>`
(or say "autopilot"), the instruction *is* the go-ahead: skip propose-and-confirm and run at the
slider position the work allows, never hotter. It does not move infra off `/safe-change`, and a
refusal from the classifier, the guardrail or a sandbox is logged and queued, never retried.
`/goal` is Claude Code's own: after each turn a small model reads the condition and the conversation,
runs nothing, and the session goes on until it says "met" or "impossible". So a condition must be
provable from what the session prints, and it carries its own cap ("…, or stop after 30 turns"); a
goal with no cap and no checker is the unattended loop this file warns about.

## Non-negotiables carried in from the global rules

- **Never weaken the checker to make a step "pass."** Loosening the gate, relaxing the metric, or
  deleting a failing test to get a green is the one way a loop silently rots. A rejected step is a
  *result*, not a problem to engineer around.
- **Freeze something the loop can never see.** The subtler rot isn't a weakened gate — it's twenty
  honest iterations hill-climbing a number that stopped standing for the thing. So hold one anchor
  out of the loop entirely: a slice of tests it never runs per-iteration, a second dataset, a
  benchmark, the acceptance criteria in the spec. Check it every K rounds and at the end. **If the
  frozen check and the scalar disagree, believe the frozen one** — the loop has been fitting the
  checker, and every commit it kept since the last clean frozen check is suspect. An anchor the
  loop can read is an anchor the loop will optimize.
- **Keep the spec stable and human-owned.** The steering file (goal + search space + constraints)
  is the leash — the equivalent of autoresearch's `program.md`. The agent rewrites the *artifact*,
  never the spec. If the spec is wrong, that's a conversation, not a loop iteration.
- **Provenance:** every kept change points back to its ledger entry and its commit.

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
