# Production, by kind of change

Reference for the `software` skill; the floor is in `SKILL.md`. Read the part the diff matches.
Each line is a fault that a green test run does not show.

First list each side effect of the change (a write, a message, a call out). Ask of each: slow?
fails? runs twice? the process dies straight after it?

## A query or a list

- One query for the list and one per relation, never one per row.
- Page by key, not by offset, on a table that grows.
- Write in batches. An upsert where a second run would insert twice.
- An index for each new filter, join and foreign key on a table that grows. Say the row count you
  assumed.
- A slow query is a finding only after you traced the data, counted the rows (1,000 and up
  matters) and checked for a fix already there. No finding is a valid result.

## A migration or a backfill

- Old code runs on the new schema and new code on old data, for the length of a deploy.
- `NOT NULL` needs a default or a finished backfill. A narrower type: check truncation and lost
  precision on the rows that exist.
- Live Postgres: index concurrently, constraint `NOT VALID` then validate, a lock timeout, backfill
  in batches. `squawk` lints these where the project has it.
- Write both shapes while both exist, so a rollback reads no NULLs.
- Ship read-only SQL that proves the result: counts before and after, orphaned rows.

## A queue consumer, a webhook or a retry

- The handler is idempotent, and a test runs it twice.
- Retries back off with jitter. Two layers that both retry multiply.
- A message that always fails leaves the queue for a dead-letter place, and a log says so.
- No transaction or lock is held across a call to another system.
- Acknowledge after the work is stored.

## A scheduled job or a long run

- The lock against a second copy has an owner and an expiry. Check who holds it before you clear it.
- It resumes: progress is on disk, and a second start skips what is done.
- A cap on rows, time and output: it cannot fill a disk or run forever.
- A run that did nothing differs from a run that failed, and both are visible.

## A service or a request path

- An outbound timeout is shorter than the caller's own: a slow dependency must not hold every
  worker.
- Read config once at start. A missing required value stops the start, not the first request.
- SIGTERM: stop taking work, finish or hand back what is in flight, close what is open.
- A failure logs the operation, the ids and the cause where it happens. Never a secret, never a
  payload with personal data.
- Async code: no blocking call (file, HTTP, sleep, a CPU loop); independent awaits run together.
- No mutable module-level state is shared between requests.
- Signals: write the operational questions first. Rate, errors and duration per request path;
  utilization, saturation and errors per resource; bounded metric labels; alerts on what a person
  feels. Then break it on purpose and find the cause from the signals alone.

## A CLI or an internal tool

- A non-zero exit on every failure, and a message that says what to do next.
- Ctrl-C and a closed pipe leave no half-written file: write to a temp name, then rename.
- Input from a file or stdin: empty, huge, wrong encoding, no final newline.
- A second run on the same input is safe.

## A test or a gate

- It fails when production would: the same inputs, environment and steps. A dry run that skips
  the risky step proves nothing about it.
- A passing test beside a fault is the common case: 30 of 50 defects a unit test could reach had
  agent-written tests next to them, all passing (arXiv 2612.04234). Assert state, not calls.

Sources: the README, "The second sweep".
