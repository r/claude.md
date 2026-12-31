# Working on this agent setup

This repository contains executable hooks and private-by-default session capture.
Use the project gate `bin/run-tests`. Run the affected test first, then the suite.
Use `bin/context-map --impact PATH` for direct wiring. A hook runs as a separate process.
Keep scripts standard-library only, Python 3.8 compatible and executable in the Git index.

- A checkout with `mirror/manifest.json` is the private source. Change the shared files or
  `mirror/overlay/` there. Generate with `bin/mirror-build --worktree` after tracking new files.
- A checkout with `install.sh` is the public build. If the private source is available, edit it
  and rebuild. Keep private paths, machine settings, credentials and telemetry out of the mirror.
- Never install over a live configuration to test. Use a scratch HOME, fake credentials,
  synthetic sessions and loopback OTLP. Keep the guardrail fail-closed. Preserve opt-in capture.
- A clean test run does not authorize publication, a remote push, a deploy or a change to a live host.
- For multi-step work, record the goal, checks, evidence and next action. A blocked branch
  leaves independent work available. See `docs/RUNS.md` for bounded retries and resume.
- Verify the changed path end to end. Report the result, evidence, and missing checks.
