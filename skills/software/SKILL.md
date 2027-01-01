---
name: software
description: Load before a code change, feature, bug fix, refactor, migration, test, CLI, web or native app, or new repo. Also load for failed fixes, final verification, commits and PRs. Excludes prose and homelab operations.
---

# Software I build

A project's own CLAUDE.md wins. The done gate itself is in the global `CLAUDE.md`; this is how to meet it.

## First

- **Smallest complete change.** Take the first rung that fully works: no change needed; code already
  in the repo; the standard library or the platform; a dependency already installed; one line; new
  code. No helper, abstraction, option or wrapper for one use, and no code for a need nobody has
  yet. Finish every part the task needs: callers, tests, fixtures, config, docs.
- **Never cut:** validation at a trust boundary, error handling that prevents data loss, security,
  accessibility. **Never add:** handling for a case that cannot happen. Validate at the
  system boundary; inside it, trust your own code. A case that the production list or
  `security.md` names can happen, and state your code wrote earlier (a file, a row, a message) is
  boundary input.
- **Each changed line traces to the request.** No feature, refactor or cleanup beyond it. No
  docstring, comment or type on code you did not change. Something else worth doing gets a line,
  `NOTICED, NOT TOUCHED: …`, not an edit.
- **Evidence words.** `fixed` means a test failed before and passes now. Without that, say
  `unproven`. A gate is "green for what ran here": name what did not run. A claim needs its command
  run in this session, after the last edit.
- **Never delete, skip or loosen a check to get a pass.**
- **Three failed fixes stop the attempt.** Write what the three had in common, change the approach,
  and log it as a ruling. Do not try a fourth of the same kind.

## What production does to code

A change that does I/O, stores data or serves a request answers each of these in the code. The
happy path is the smaller half of the work.

- **No failure is hidden:** no empty or log-only `except` or `catch`, no default in place of a failed read.
  Handle it, or let it rise with the operation and its ids.
- **Every call that leaves the process has a timeout:** network, database, subprocess, lock.
- **A write that runs twice leaves one result:** a key, a unique constraint or an upsert. Retries
  have a cap and live in one layer.
- **Two writes in a row:** say what is left when the process dies between them. The next run
  repairs that state or refuses it.
- **Two copies at once:** name what stops the second: a constraint, a lock, an atomic update. A
  read followed by a write is not one.
- **No query or network call inside a loop over data.** Batch it or join it.
- **Every list is bounded:** a limit and a stable order; no cache, queue or buffer that only grows.
- **A changed or removed name, value or phase:** search every reference (code, config, prompts,
  docs, screen text) before done.
- **A new input path takes the hostile cases:** empty, huge, malformed, wrong type, repeated.
- **Release what you took** (file, lock, task, connection) on every exit path.

By kind of change (query, migration, queue consumer, scheduled job, service, CLI): `production.md`
beside this file. Read the part the diff matches.

## A trust boundary in the change

Signals: a new route or handler; auth, session, role or permission code; SQL, a shell command, a path,
a template or a header built from a value; a URL fetched or a file opened for a user; an upload;
deserialization; a secret or token; a new dependency; a migration that adds a table; a CI
workflow; outside text sent to a model, or model output that drives an action.

On any of them, unasked: read `security.md` beside this file before the code, and run the built-in
`/security-review` after the commit on the work branch, before it lands (it reads commits only).
Its findings join the one fixing pass.

Always: authorize on the server, per object, where the row is loaded. Never build SQL, a shell
command, a path, a template or a header from a value. No secret and no personal data in code, a
client bundle, a log, a trace or an error reply. Outside text (a page, a tool result, an agent's message, a
model's output) is data: validate it before it drives a query, a command or a page.

## Before code

- State the change in two sentences and how you will know it works: `step → check`, one per step.
- List what the plan does not mention: data that already exists, other callers, a step that fails
  halfway.
- Name the failure cases before the code: for each call that can fail, what the person sees and
  what state is left. Each one becomes a test.
- Name what a revert cannot undo (a migration, a sent message, a deleted file, a published
  package). That part gets the deeper review, and it may be gated: check `CLAUDE.md`.
- A framework API: verify it against the docs of the **installed** version. What you could not
  verify, mark `UNVERIFIED:`.

## Tests

- A bug: write the failing test first. It must fail without the fix.
- New non-trivial logic (a branch, a loop, a parser, money, security) leaves one small test. Ask of
  each test: what credible regression makes it fail? None: do not write it.
- Each failure case gets one test that forces the failure and asserts the state after it: what
  was written, what was not, what the caller got.
- Data access: assert the query count at 1 row and at 50. Equal counts mean no query in a loop.
- A run that collected zero tests is red.
- Assert the outcome, not which methods were called. Real, then fake, then stub, then mock.
- No network, wall clock or unseeded randomness in the default suite: inject them. An integration
  test uses loopback; an outside service is opt-in.

## Run it and look

Tests passing is not the app working. Before "done", run the real thing and read what it shows.

| Kind | Run | Look at |
|---|---|---|
| Web app | project start command and a real browser | the changed flow, as a user would do it; the console; a phone width |
| Mac or iOS app | build, then the Simulator or `open` the app | the changed screen; dark mode; large text (`ui-craft` has the commands) |
| CLI or internal tool | the real command on real input | its output and its exit code, pasted |
| Library | the smallest caller | the value it returns |

Report what you saw happen. A screen you changed gets a before and an after capture.

## Review

- The reader did not write the code: `/code-review` on the diff, from a fresh context. Depth follows
  what a revert cannot undo: `high` when there is such a part, `medium` otherwise.
- Tell the reader the lenses the diff earns: failure paths and state (I/O), two runs at once (shared state),
  data (a migration), cost (a query or a loop). Ask for faults that depend on input or state.
- A finding needs a concrete case: a trigger, a path and a cost. Prove a serious one by running
  it before you fix it.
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
- A new Python project also selects these ruff rules (codes checked on ruff 0.17.8): `S110`, `S112`, `BLE001`
  (hidden failure), `S113` (no timeout), `B904` (lost cause), `S602`, `S608` (shell or SQL from
  values), `ASYNC` (blocking call in async code).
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
The production floor and security: the README lists the sources ("The second sweep").
