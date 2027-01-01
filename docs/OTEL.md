# Agent telemetry and the conversation archive

**Two records answer different questions.** Native OTLP exports show timing, cost and tool activity.
A private copy of the client's session files keeps the prompts, replies, commands and results
that client wrote. Clients can truncate or omit data before writing it. An OTLP batch is neither
a backup nor proof that a collector retained every span.

## Local capture with no service

Run from this checkout, or use the installed path under `~/.claude/bin/`.

```sh
bin/agent-capture claude
bin/agent-capture codex
bin/agent-capture status
bin/token-report --days 28
```

Each launcher starts a capture-only loopback receiver on an ephemeral port and points the
client's three exporters there for that invocation. It clears inherited OTEL and spooler settings.
**These launches replace the normal export destination for that process.** Use the normal client
when it must keep reporting to a shared collector. Managed policy, custom client configuration,
client flags or a separate app server may override client settings. Check effective settings
before using sensitive data. The launcher keeps prompt logging off in its own OTLP settings.
Raw text remains available in the separate transcript archive.

On normal exit the launcher prints counts for the three paths and runs a local snapshot.
The counts and every line of the snapshot go to stderr. Stdout holds the client's output alone,
so a caller can parse it (`--output-format json`).
The first snapshot also copies earlier sessions. A kill can miss that step. Recover from
the client's files with `bin/agent-capture snapshot --codex` or omit `--codex` for Claude alone.
A snapshot reads the default Claude and seat folders plus the selected Codex home. If you use
other Claude profile directories, set `SESSION_ARCHIVE_ROOTS` with `bin/session-archive` directly.
The launcher clears those overrides to avoid mixing local and remote archive settings.
It keeps four disk limits from your environment: `SESSION_ARCHIVE_MIN_FREE_GB`,
`SESSION_ARCHIVE_HOST_MAX_GB`, `MORPH_IMPORT_FLOOR_GB` and `MORPH_IMPORT_MAX_MB`.
A snapshot runs every step, then exits non-zero if one failed. A file that another live session
adds between the sweep and the check is such a failure, and the next snapshot takes it.
An index that another snapshot holds is not a failure. After a session, a failed snapshot prints
the reason and the client's exit status still returns. A client that a signal killed returns 128
plus the signal number, as a shell reports it. Ctrl-C goes to the client; the launcher
waits for it and then takes the snapshot. A second Ctrl-C after the client left stops the snapshot
step that is running. The launcher prints `snapshot not complete`, runs the steps that remain and
still returns the client's exit status. The next snapshot takes what that one left. A sweep also
removes a partial copy (`NAME.part-PID`) that a killed run left, once no live process has that PID.

The local directory is **`~/.local/share/agent-capture/`**, owner-only. Keep it off shared drives.

| Directory | Contents | Limit |
|---|---|---|
| `otel/` | Private encoded HTTP batches for all three signals | 200 MB across requests, oldest evicted |
| `archive/` | Original bytes retained across rewrites | Stops at 300 GB per host or under 20 GB free by default |
| `morph/` | Optional derived index of settled sessions | Import stops under 20 GB free and skips traces over 256 MiB by default |

File permissions are the local boundary for the files. The loopback receiver has no credential:
**any local process can write to it.** Such a process can add batches, push the owner's oldest
pending batches out at the cap and, with a forwarder, have its own data sent upstream under the
owner's token. **Raw sessions can contain credentials, personal data,
code and tool output.** There is no content scrubber or encryption layer in the archive. Never
commit it, attach it to a support ticket or enable sync casually. Disabling the launcher leaves
existing records intact. The normal client and its own history settings are independent.

## Morph readback

To add Morph to local snapshots, initialize an empty private store once. Run these from the setup checkout.

```sh
root="$HOME/.local/share/agent-capture"
store="$root/morph"
mkdir -p "$store"
chmod 700 "$root" "$store"
morph init --git-init "$store"
printf '*\n' >> "$store/.git/info/exclude"
bin/agent-capture snapshot --codex
bin/agent-capture status
```

From the store directory, `morph session list` shows imported runs. Only use
`morph session show --with-trace HASH` in a private terminal. Import waits six hours after
the last write. An unchanged file is skipped. A resumed or replaced session may produce
a new version. A session that cannot be read fails alone: the summary names it, the run exits 1
and the other sessions are still imported.
Use the source path and session ID to correlate with exported telemetry.
A session ID and a trace ID refer to different things. One session can have many turn traces.

The Codex reader indexes response messages and pairs tool calls and results by call ID.
It avoids repeating UI notifications. Context and internal records remain in the raw archive.
Claude's legacy prompt and stop hooks still support an existing `~/.claude/morph-traces` store.
They truncate at 2,000 characters and can repeat the session per turn. Keep any existing
capture until its replacement verifies successfully.

For the lower-level tools, use the same directory for both commands.

```sh
export SESSION_ARCHIVE_DIR="$HOME/.local/share/agent-capture/archive"
export MORPH_IMPORT_STORE="$HOME/.local/share/agent-capture/morph"
bin/session-archive verify --codex
bin/morph-import status
```

Zero missing and zero different establish matching copies or verified prefixes. A positive
`behind` count means more bytes arrived. Sweep and verify again once the session is idle.
An existing remote job does **not** expand to Codex. Only after reviewing its destination and
access controls, use `session-archive push --codex --to HOST` and
`session-archive verify --codex --remote --to HOST`. The default launcher never pushes.

## Native exports to an existing receiver

First identify what listens and where it forwards data. Loopback can be a forwarder.
`bin/agent-capture serve` starts a separate foreground receiver on 127.0.0.1 port 4319
with no upstream. The templates below target **4318**, the conventional OTLP/HTTP port.
Change every endpoint to 4319 if you want that foreground receiver.

For Claude, copy the [shell example](../otel.env.example) into a new owner-only file.
Merge with existing settings when present. Source it in the launching shell.
The [monitoring reference](https://code.claude.com/docs/en/monitoring-usage) also describes
managed and user settings. Repository-local configuration is unsuitable for enabling export.

```sh
export CLAUDE_CODE_ENABLE_TELEMETRY=1
export CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1
export OTEL_METRICS_EXPORTER=otlp
export OTEL_LOGS_EXPORTER=otlp
export OTEL_TRACES_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
export OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=cumulative
```

Check `/status` and the actual receiver. The tracing selector alone can leave spans disabled.
Cumulative temporality supports Prometheus receivers that reject delta metrics.
A typical trace includes an interaction root, model calls, tools, permission waits and hooks.

For Codex, merge [the TOML example](codex-otel.toml.example) into the user config
at `$CODEX_HOME/config.toml` (usually `~/.codex/config.toml`). Keep one `[otel]` table.
Use the signal-specific paths. Check against the installed version with `codex --strict-config`.
See [configuration](https://developers.openai.com/codex/config-reference/) and
[events](https://developers.openai.com/codex/config-advanced/). Some clients can log tool
arguments, metadata or snippets even when the prompt switch is off. Inspect a synthetic run first.

### Content is a separate decision

| Purpose | Claude environment | Codex user config |
|---|---|---|
| Prompt text in telemetry | `OTEL_LOG_USER_PROMPTS=1` | `otel.log_user_prompt = true` |
| Response text | `OTEL_LOG_ASSISTANT_RESPONSES=1` | `otel.log_agent_responses = true` |
| Tool details | `OTEL_LOG_TOOL_DETAILS` and `OTEL_LOG_TOOL_CONTENT` | `otel.tool_result.max_bytes` limits logged results |

Claude's response switch can inherit the prompt setting. Set both explicitly for any approved
content export. Leave raw API bodies off. One export can otherwise include earlier turns,
tool results and system context. A backend may truncate fields, reject oversized batches or
expose them to its readers. The defaults here do not opt a machine into remote content export.

## Offline buffering and verification

`bin/otel-spooler.py` accepts OTLP/HTTP on loopback port 4318. With no `SPOOL_UPSTREAM` it
captures only. Use a **different** `SPOOL_DIR` for forwarding. Never point a forwarder at a
private capture directory. Protect the token and CA in a mode 0600 environment file.
Use verified HTTPS for non-local upstreams. See the script header and
[systemd unit](../bin/otel-spooler.service). Bootstrap installs a separate service copy,
so replacing the checkout alone does not update a running receiver.

```sh
curl -fsS http://127.0.0.1:4318/status
```

1. Record counters. Start the configured client in a disposable project with a unique synthetic
   prompt, use one harmless tool and exit normally. Wait for exporter shutdown.
2. Confirm `received` increases for logs, metrics and traces. A zero points to a missing
   exporter, unsupported client path or overridden destination. A version check produces no turn.
3. For forwarding, check `forwarding`, `forwarded`, `pending` and `dead`. Counters reset at restart.
   Confirm a matching event and turn trace in the backend via [OTEL-QUERY.md](OTEL-QUERY.md).
4. Verify the archive and check the same session in the private reader after settling.

The receiver accepts JSON or protobuf, with optional gzip, up to 32 MiB per request.
It returns success after a local write. It replays the encoded bytes with the original encoding.
It closes a connection that stays silent for 10 seconds.
Any 2xx reply counts as delivered. The queue stays whole on a connection failure, a redirect,
HTTP 401, 403, 407, 408, 421, 429 and every 5xx: those describe the upstream, and the next cycle
tries again. HTTP 404 and 405 describe one signal path (a collector with no metrics pipeline, or
a wrong URL): that path's batches stay and wait, and the other paths still leave. A redirect is
never followed, so the token never reaches another
host. Another 4xx rejects that one batch, which moves to `dead/`. The
[OTLP specification](https://opentelemetry.io/docs/specs/otlp/) lets an exporter retry only 429,
502, 503 and 504. A buffer keeps more, so an expired token, a restart or a proxy whose backend is
away does not empty it.
A file that cannot be read stays in place and does not hold the batches behind it. So does a
folder or a FIFO that has a batch's name: the cap does not count it or evict it. The log names
each one once.
`SPOOL_UPSTREAM` must be an `http://` or `https://` URL, and `SPOOL_TOKEN` printable ASCII. Neither
may hold a space or a line ending in the wrong place. A value saved with a Windows line ending is
the common case. With such a value the spooler still starts and still captures. It forwards
nothing, logs one line that names the setting, and `/status` shows `"forwarding": "off: ..."` with
the same reason. Correct the value and restart the service: the queue then drains.
A token is never sent over plain `http://` to a host that is not loopback. That setting is the
same kind of fault: forwarding is off, every batch stays queued, and `/status` names `SPOOL_TOKEN`.
Use `https://`. A loopback upstream is reached directly: `http_proxy` is not used for it.
A listener on loopback answers `403` to a request whose `Host` header names another
machine. That stops a web page that points its own name at `127.0.0.1` (DNS rebinding).
The log names the cause of a connection failure (`ConnectionRefusedError`,
`gaierror`, `SSLCertVerificationError`) once for each outage. A delivered batch ends the outage.
A file that is not a spool record moves to `dead/` before any request is made.
The queue cap evicts dead letters before pending traffic. Retry uses a fixed interval.
A 2xx reply can include partial rejection. The spooler does not decode that response or prove
backend retention. A lost acknowledgement may cause duplicate delivery.
