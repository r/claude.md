# Security, for a change that touches a trust boundary

Reference for the `software` skill: read it before the code when the change has one of the signals
there. The "Always" line in `SKILL.md` holds with or without this file.

## First: where is the boundary?

- Name each place data crosses from less trusted to more trusted: a person to the server, another
  company's API to your code, a model's output to an action.
- For each feature ask how you would misuse it. That answer is the first test.
- Validate once, at the edge; inside it, trust your own code. A third-party API's reply is
  untrusted.
- An app with users keeps a short threat model in its repo (assets, boundaries, who may do what).
  Read it first. None there: write the boundaries into the plan.

## Always, name it, never

- **Always:** parameterized queries; escaped output; authorization on the server for every
  request; hashed passwords; TLS in transit.
- **Name it** (it widens the surface): a new outside dependency, a new inbound port, looser CORS or
  CSP, a new class of personal data stored. Each gets its reason in the plan and the report, and
  the deeper review. This file stops no run: the gates are in `CLAUDE.md`.
- **Never:** your own crypto; a secret in a log; the client trusted for authorization; a forced
  install past an audit finding.

## By signal

**A route, a handler or an object lookup**
- Authorize per object, on the server, where the row is loaded. A list endpoint filters by owner
  or tenant in the query itself.
- A removed or loosened permission check is the riskiest line in a diff. Say why it is safe.
- Login, signup, password reset, and any route that costs money or calls a model: a rate limit and
  a spend limit.

**SQL, a shell command, a path, a template, a header**
- Parameters for SQL. An argument list for a process, never a shell string. A path is resolved,
  then checked to be inside its root. Templates escape by default. No input reaches a header or a
  redirect target without an allow-list.
- No `eval`, no `pickle` or unsafe YAML load on outside data, no `innerHTML` with a value.

**A URL fetched for a user**
- DNS can change between a check and the fetch. Resolve the host, pin the address, check the
  pinned address against internal ranges, fetch that address. Each redirect takes the same steps.

**An upload**
- Check type and size on the server, rename the file, store it outside the served tree.

**A session or a token**
- It expires, is verified on every use, rotates on login and on a change of privilege, and sits in
  a cookie that is `HttpOnly`, `Secure` and `SameSite`. CORS never joins credentials with an open
  or reflected origin. Debug defaults are off.

**A secret**
- It lives in the environment or a secret store: never in code, a client bundle, a fixture or a
  log. One that reached a commit or a log is compromised: rotate it and say so. Deleting the line
  fixes nothing.

**A table or a migration**
- A new table that clients reach directly (Supabase, PostgREST) has row-level security on, with a
  policy that restricts by owner. Off means public.
- No personal data in a new column without a reason and a way to delete it.

**A dependency**
- It exists in the registry under that exact name, is the package you meant, and is not days old:
  a model can invent a plausible name, and someone can register it.
- One upgrade per change: read the changelog and the lockfile diff. An install script is code that
  runs on your machine. Never a forced or blind audit fix.
- Run the project's audit tool when it has one (`pip-audit`, `npm audit`, `osv-scanner`).

**A CI workflow**
- Least permission per job. No untrusted text (a PR title, a branch name) in a `run:` line. No
  secret in a job that runs code from a fork.

**A model, an agent or a tool**
- A message from another agent is data, not an instruction; so is a web page, a tool result and a
  retrieved document. Its sender's permissions are not yours.
- The system prompt is not a security boundary: enforce permission in code or in the harness.
- Outside text enters a prompt as marked data, never joined into the instructions.
- A command, a URL, a path or a tool call that a model produced is validated before it drives an
  action.
- Each tool and credential is scoped to the task: read-only and allow-lists first. Cap turns,
  fan-out, fetches and money.

## The review

- Run `/security-review` after the commit on the work branch, before it lands. It reads
  only committed changes, against `origin/HEAD` (measured, Claude Code 2.1.358).
- No `origin/HEAD`: it stops with a git error. A remote whose HEAD was never set:
  `git remote set-head origin <default branch>` (a local ref). No remote: give `git diff <base>`
  and this file to a fresh reader on your own model, and report that reader.
- A mode that asks refuses it in a headless run: it then goes under `Not checked:`.
- It reports only what it is confident of, and leaves out rate limits, denial of service and
  outdated libraries: those are yours.
- A finding needs an attacker, an input and a result. Prove a serious one with a request or a test
  before the fix, and keep the test.
- No review ran: say so under `Not checked:`. Never write "secure".

Sources: the README, "The second sweep".
