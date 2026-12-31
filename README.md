# `~/.claude` — a versioned, opinionated Claude Code setup

The goal is to leave an agent working safely, without waiting on routine decisions. Keep approval
gates visible, load procedures as needed, and measure tokens per completed task alongside quality.
This tree serves software, infrastructure and knowledge work.

- [Agent instructions, research and quality checks](docs/AGENT-DESIGN.md)
- [Local capture for Claude and Codex, native OTLP and Morph](docs/OTEL.md)
- [Resumable plans with bounded retries](docs/RUNS.md)

## Layout

```
CLAUDE.md             Global Claude defaults and approval gates.
AGENTS.md             Project guidance for work on this setup.
skills/               Loaded on demand: homelab, networking, containment, voice, loops,
                      agent-orchestration, prerelease, software, ui-craft.
agents/               doc-steward, editor, infra-reviewer, thought-partner, ui-reviewer.
commands/             The four typed commands.
hooks/                Run by Claude Code on its events.
  guardrail.py        Judges every Bash, Write and Edit call. Rules: guardrail_rules.py.
  away.py             Refuses a prompt nobody is there to answer.
  session_start.sh    Injects host and git context.
  checkpoint.py       Writes a resumable state file every turn.
  denial_log.py       Logs each classifier refusal.
  vault_curator.py    Records durable knowledge in the background.
  py_autoformat.sh    Runs ruff on edited Python, where the project uses ruff.
  statusline.sh       host │ dir ⎇ branch │ model.
  morph-global-*.sh   Record each session's trace in Morph.
  experimental/       Prototypes, not wired.
bin/                  Plain scripts. They run without Claude Code.
  run-tests           Runs every test.
  context-map         Lists instruction sources and direct dependency edges.
  run-graph           Reports ready work from a plan and an evidence journal.
  token-report        Counts Claude and Codex usage per response and week.
  agent-capture       Launches with local OTLP and snapshots private sessions.
  claude-bootstrap    Sets up a new machine (bootstrap.profile.example).
  repo-origin         Says whose mainline a repo's is.
  waived              Reads the guardrail's audit trail.
  headless-budget     Caps and logs short headless checks: 300 runs a day.
  hook-beats-allow    Proves the guardrail's ask still beats an allow rule.
  trace-counts        Weekly counts from the transcripts: run length, asks, redo, reverts.
  session-archive     Keeps every session transcript (+ service, timer, plist).
  morph-import        Builds a Morph store from that archive.
  morph-mirror        Mirrors a git commit into Morph.
  morph-recover-orphans  Assembles traces of sessions that died.
  otel-spooler.py     Buffers telemetry offline (+ service).
  otel-query          Reads the telemetry back.
  vault-write         Enqueues one knowledge note.
  vault-spooler.py    Drains that queue (+ service, plist, env example).
docs/                 OTEL.md, OTEL-QUERY.md, mainline-gate.md.
.gitignore            A whitelist.
```

Also here, for a new machine: `install.sh` (read `INSTALL.md` first, then `docs/ADOPTING.md` for
what to change), `settings.json` (built from my shared base, with the parts that name my own
machines taken out), `otel.env.example` and `LICENSE`. Three skills are templates to fill in:
`homelab`, `networking` and `voice`. Nothing here needs any tool beyond Claude Code.

## Commands

A slash command is a file in `commands/`; the filename is the command.

| Command | What it does |
|---|---|
| `/resume` | Reconstructs where we left off. Takes no action. |
| `/save` | Commits, lands what the repo allows, writes the next step for `/resume`. |
| `/safe-change <what>` | Walks an infra change through the staged, reversible protocol. |
| `/doc-sweep [area]` | Checks the docs for accuracy and coherence with the `doc-steward` agent. |

Four, because four are typed: over five months `/resume` and `/save` ran 41 times, `/safe-change` 7
and `/doc-sweep` 4.

## The mechanisms

A rule in `CLAUDE.md` is a request the model usually honors. A hook is a fact of the environment.
So what must hold every time is a hook, and what must work without Claude is a script in `bin/`.

**The guardrail** (`hooks/guardrail.py`) judges every Bash, Write and Edit call before it runs. It
denies the catastrophic: wiping a disk or a system root. It asks on a destructive command that is
sometimes right (`zfs destroy`, a Docker volume prune, a force-push), a push to the main of a repo
with another person's commits, a scheduled unattended job, and a private key in written content.
Commits and feature-branch pushes never ask. It reads the scripts a command runs; a file it cannot
read passes. Of 244 such asks on the laptop I approved 133, and none hid a gated step. It is a net
for accidents, not a security boundary. It fails closed: its own error asks, and
`"onFailure": "block"` in its settings entry covers an import error or a hang. So a broken guardrail
stops all three tools until I run, in my own terminal,
`git -C ~/.claude checkout <last good commit> -- hooks/guardrail.py hooks/guardrail_rules.py`.

To tune it, edit `hooks/guardrail_rules.py` only. A rule is a dict in `RULES`: `action` (`deny` or
`ask`), `why`, `all` (regexes that must all match one command segment) and an optional `hint` that
tells the agent how to keep working. `UNREADABLE` says which unreadable scripts ask. Add a case to
`CASES` in `hooks/test_guardrail.py` and run `python3 hooks/test_guardrail.py`. It also runs the
hook as the harness does: as a process, under the system Python.

**The audit trail** (`bin/waived`). Each ask the guardrail waives writes one JSON line to
`~/.claude/waived.jsonl` and to the transcript. `waived --unattended` lists what passed with nobody
there: on the servers 206 of 962 push asks came from such sessions. With nobody there, no record
means no pass. A command that begins `git push` is an allow rule, so the guardrail is its only
judge and records every push it lets through (`docs/mainline-gate.md` has the table).

**The away rule** (`hooks/away.py`). When I have sent no prompt for `CLAUDE_AWAY_MINUTES` (default
20), a permission request in a terminal session is refused at once, and the model is told to queue
the step and go on. It can only refuse. On the servers 197 approvals waited over ten minutes: 418
hours in three months. `CLAUDE_AWAY=off` turns it off; `waived --away` lists what it refused.

**Auto mode and the approval queue.** `permissions.defaultMode` is `auto`. Reversible work runs.
Gated work goes into `NEEDS-APPROVAL.md` with the exact command, and the run goes on. Over 29 days I
accepted 97.6% of about 495 prompts: a gate cleared that often carries no information. So
`permissions.allow` covers read-only and routine local commands, never a verb that runs arbitrary
code. `hooks/denial_log.py` logs each classifier refusal to
`~/.claude/denials.jsonl`.

**Skill discovery.** Descriptions consume context even before a skill loads. Keep global gates
in `CLAUDE.md`. `bin/test_skills.py` checks the gate language, skill names and reviewer preloads.
`bin/context-map` lists unscoped rules and flags possible duplication.

**Is it working? (`bin/trace-counts`)** prints one row a week from the transcripts on the machine:
typed prompts, tool calls between one prompt and the next (how long a run goes before I am
needed), asks, prompts I had to approve, refusals, corrections, reverts, reviews and their
findings. Counts only, free, and a trend, never a score. Under the table it prints the free space
of each disk named in `trace-counts.disks` (a path, then a label), and LOW under 25% free: the
watch on a store that has to stay inside a quota.

**The session-start hook** (`hooks/session_start.sh`) injects the host, directory, git branch and
running containers. It names the skill for where the session runs, and warns when the last session
in this directory ended without a clean Stop. Prompt and command text stay in the checkpoint.

**Checkpoint** (`hooks/checkpoint.py`) writes `state.json` and `timeline.jsonl` under
`checkpoints/<session-id>/` on every prompt, after every mutating tool call and at Stop, so a killed
session costs one turn. `/resume` reads them first. They prune at 14 days.

**Session capture.** `bin/agent-capture claude` and `bin/agent-capture codex` run one client
with a private OTLP receiver and archive sessions on exit. `bin/session-archive` also supports
separate server sweeps and explicit uploads. Existing jobs add Codex only with `--codex`.
The raw archive can contain secrets. Keep it private and verify the copies.
`bin/morph-import` builds an optional index after six quiet hours. The older hooks truncate
each message at 2,000 characters.

**Telemetry.** `bin/otel-spooler.py` queues all three signals locally. The default 200 MB cap
includes dead letters. A configured upstream forwards the batches. `bin/otel-query` reads a
Grafana backend. See [setup and privacy](docs/OTEL.md) and [queries](docs/OTEL-QUERY.md).

**The vault curator and spooler.** When a session did real work and recorded nothing,
`hooks/vault_curator.py` starts a detached agent at Stop. That agent may only read a digest of the
session, and has no shell: it returns its notes as JSON. The hook's runner checks each note and
writes it with `bin/vault-write`, body on stdin: a plain file write into `vault-queue/`, so capture
works offline. (With the body inside a command line, 13 notes that held a backtick or a newline
were refused.) `bin/vault-spooler.py` drains the queue to one inbox. Unlike the telemetry buffer, the queue never
evicts: past 50 MB it refuses new notes.

**`repo-origin` and the mainline gate.** The push rule protects another person's mainline.
`bin/repo-origin` says whose a repo is: `claude` (Claude made the root commit), `solo` (every commit
is mine or Claude's) or `human`. A fast-forward push to main passes in the first two (in `solo`,
only in a session I sit in): when it asked, I approved 49 of 49. A force-push always asks.
`repo-origin --set human` brings the ask back. Detail: `docs/mainline-gate.md`.

**Turning a hook off.** `CLAUDE_HOOKS_OFF=checkpoint,morph claude` silences the named hooks for one
session. Eight hooks have the switch: `session_start`, `py_autoformat`, `statusline`, `checkpoint`,
`vault_curator`, `denial_log`, `morph_global_prompt`, `morph_global_stop` (`morph` is the last two,
`all` is all eight). A misspelled id leaves the hook on. The guardrail has no switch, because an
injection could set it. `hooks/test_hookswitch.sh` asserts both.

**`bin/run-tests`** runs every `test_*` file in `hooks/` and `bin/`, offline, in scratch
directories. `--lint` adds ruff and shellcheck. It exits 0 only when everything passed.

## Settings

This mirror ships one `settings.json`. In my own tree it is generated: a tracked base that every
machine shares, plus an untracked overlay per machine, because Claude Code writes into its settings
file on every machine and one tracked file drifts. If you run more than one machine, split yours the
same way.

An `autoMode` list replaces the built-in one unless its first entry is `"$defaults"`: without it, a
two-line `allow` discarded seventeen built-in exceptions. `claude auto-mode config` shows the
effective lists. `crossSessionInbound` is `hold`: another session's message shows as a notice, not
as a turn.

## Changing it safely

1. Edit.
2. Run `bin/run-tests`.
3. Commit code, tests and docs together.
4. Start a new session: hooks and settings are read at launch.

A new hook or script uses the standard library only, and runs on Python 3.8: `Dict` and `Optional`
from `typing` in anything evaluated at run time. Every hook but the guardrail fails open (exit 0 on
every path), and each has a test that runs it as a process. Git does not record `chmod +x` in this
home (`core.fileMode=false`): run `git update-index --chmod=+x <file>`, which
`bin/test_exec_bits.sh` checks. An agent cannot widen its own permission rules: the auto-mode
classifier refuses, so I apply such a change by hand.


**Writing or changing a skill.** A skill stays only while it beats the same model asked plainly.
- The description says when to load the skill, in the words a request would use, and never what the
  skill does. One trigger per kind of request.
- Gates and the lines that matter most come first: after a compaction only the first 5,000 tokens of
  a loaded skill survive. A file stays under 20,000 characters (`bin/test_skills.py` checks).
- Say what to do. Cut a line the model already obeys without it. Edit, don't append.
- A mistake a machine can catch becomes a hook, a test or a tool's error message, not a line of prose.
- A rule that must hold every time goes in `CLAUDE.md` or a hook: a skill loads only when the model
  picks it. An agent that always needs a skill names it under `skills:` in its own file.
- Add twelve requests that need it and six near misses to `evals/routing.json`.

**What came from outside (2026-12-31).** Ideas only, rewritten here; no code or text was copied and
none of these is installed. `skills/software`: Ponytail (the smallest-change ladder, the floor that
is never cut, one small test), gstack (evidence words, review depth by what a revert cannot undo,
the plain-prompt bar for a skill), superpowers (evidence before claims, three failed fixes), Andrej
Karpathy's guidelines (each changed line traces to the request). `skills/loops` and
`skills/agent-orchestration`: superpowers (rulings not stalls, the four stops, the ledger after a
compaction, paths not pastes, a model named per dispatch, one fixer). `skills/ui-craft` and
`agents/ui-reviewer`: Impeccable (the craft floor, surface modes, a fresh reviewer with a verdict
word), Anthropic `frontend-design` (the default looks, words on the screen), UI UX Pro Max, Taste
Skill. The skill-writing rules above: Anthropic `skill-creator`, superpowers, Matt Pocock's skills.
Report style: `0xpili/simplified-technical-english`. Looked at and left out: caveman's voice (1% of
the bill), Graphify (more tokens than grep in independent runs), every plugin's hooks and routers.
Plugin and account-synced skills vary by installation.

This tree is a mirror. A script builds it from my private tree and nobody edits it by hand: the
build drops what names my own machines, and one private name anywhere stops it.

## Secrets and versioning

`~/.claude` is full of secrets: credentials, chat history, session transcripts. So `.gitignore` is a
whitelist. It ignores everything at the top level, then re-includes authored config. A new top-level
folder stays ignored until it is re-included. A re-included folder is tracked whole, so pattern
ignores (`*.env`, `*.key`, `*.pem`, `id_rsa*`, `.credentials.json`) are the defense inside one. Live
secrets never reach git or chat. `env` is not on the allow list for that reason: it prints every
variable of the process, tokens included, into a transcript. The spoolers' credentials live in `~/.config/*.env`, outside this
tree.

What a machine writes (`checkpoints/`, `vault-queue/`, `projects/`) is not tracked, and each file
that grows is bounded where it is written: checkpoints prune at 14 days, `denials.jsonl` rotates at
5 MB, `waived.jsonl` stops at 20 MB.
