---
name: software
description: Engineering defaults and the done gate for software the owner builds. Load BEFORE writing or changing code in a project of his: a feature, a bug fix, a refactor, a migration, a new project or repo, a test, a CLI or internal tool, a web app, a Mac or iOS app. Load it also before calling such work done, before the commit or PR that lands it, and when a fix has failed twice. Not for homelab or infra operations, and not for prose.
---

# Software I build

A project's own CLAUDE.md wins. The done gate itself is in the global `CLAUDE.md`; this is how to meet it.

## First

- **Smallest complete change.** Take the first rung that fully works: no change needed; code already
  in the repo; the standard library or the platform; a dependency already installed; one line; new
  code. No abstraction, option, wrapper or "for later" code nobody asked for. Finish every part the
  task needs: callers, tests, fixtures, config, docs.
- **Never cut:** validation at a trust boundary, error handling that prevents data loss, security,
  accessibility.
- **Each changed line traces to the request.** Something else worth doing gets a line,
  `NOTICED, NOT TOUCHED: …`, not an edit.
- **Evidence words.** `fixed` means a test failed before and passes now. Without that, say
  `unproven`. A gate is "green for what ran here": name what did not run. A claim needs its command
  run in this session, after the last edit.
- **Never delete, skip or loosen a check to get a pass.**
- **Three failed fixes stop the attempt.** Write what the three had in common, change the approach,
  and log it as a ruling. Do not try a fourth of the same kind.

## Before code

- State the change in two sentences and how you will know it works: `step → check`, one per step.
- List what the plan does not mention: data that already exists, other callers, a step that fails
  halfway.
- Name what a revert cannot undo (a migration, a sent message, a deleted file, a published
  package). That part gets the deeper review, and it may be gated: check `CLAUDE.md`.
- A framework API: verify it against the docs of the **installed** version. What you could not
  verify, mark `UNVERIFIED:`.

## Tests

- A bug: write the failing test first. It must fail without the fix.
- New non-trivial logic (a branch, a loop, a parser, money, security) leaves one small test. Ask of
  each test: what credible regression makes it fail? None: do not write it.
- Assert the outcome, not which methods were called. Real, then fake, then stub, then mock.
- No network, wall clock or unseeded randomness in the default suite: inject them.

## Run it and look

Tests passing is not the app working. Before "done", run the real thing and read what it shows.

| Kind | Run | Look at |
|---|---|---|
| Web app | the `run` skill; a real browser | the changed flow, as a user would do it; the console; a phone width |
| Mac or iOS app | build, then the Simulator or `open` the app | the changed screen; dark mode; large text (`ui-craft` has the commands) |
| CLI or internal tool | the real command on real input | its output and its exit code, pasted |
| Library | the smallest caller | the value it returns |

Report what you saw happen. A screen you changed gets a before and an after capture.

## Review

- The reader did not write the code: `/code-review` on the diff, from a fresh context. Depth follows
  what a revert cannot undo: `high` when there is such a part, `medium` otherwise.
- A finding needs a concrete case. Prove a serious one by running it before you fix it.
- One fixing pass takes the whole list. At most three review rounds; then log what is left.

## Commit

- Code, tests and docs in one commit. The body gives the evidence (the command and its result, the
  captures for a screen) and one line: `Undo: <how>`.
- A repo with a top-level `.morph/`: after `git commit`, run `~/.claude/bin/morph-mirror "<the same message>"`.
- A load-bearing choice gets a short ADR in `docs/decisions/`: the decision, and what was rejected and why.

## Stack defaults (a repo's own setup wins)

- Python 3.12+, `src/` layout, `uv` for everything. `ruff` and `mypy --strict` on every change.
  Any function that does I/O is async. Type hints on public functions.
- A rename or removal of a column, endpoint or public name is additive first: add the new, move
  the consumers, drop the old last and alone. A migration ships with a tested down path.
- The gate, unless the repo defines one:
  `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

## Shell mistakes that cost the most time (913 failed calls, measured 2026-07-26)

- Never poll with a foreground `sleep`. Background work notifies you; else `Monitor` with an until-loop.
- A long command gets an explicit timeout up front, or runs in the background.
- `pkill -f <pattern>` matches its own shell: narrow the pattern.
- Never delete a lock file (`.git/index.lock`) before `pgrep`/`lsof` proves nobody holds it.
- An optional tail goes after `;`, not `&&`. An ssh payload goes in a heredoc: `ssh host bash -s <<'EOF'`.

Sources of the ideas, rewritten here: Ponytail (the ladder, the floor, the test rule), gstack
(evidence words, review depth by reversibility, plan gaps), superpowers (evidence before claims,
three failed fixes), Karpathy's guidelines (changed lines trace to the request, step → check).
