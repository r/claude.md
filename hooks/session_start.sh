#!/usr/bin/env bash
# SessionStart hook — inject host/git/docker context so Claude always knows
# which machine it's on (multi-host environment). Read-only; always exits 0.
set +e

# Kill switch. CLAUDE_HOOKS_OFF=<id>[,<id>...] (or =all) silences this hook for
# the session -- for when the hook itself is the thing you are debugging. Ids are
# the filename without extension, '-' written as '_'. Pure bash, no subprocess,
# no file to be missing: an absent switch leaves the hook ON, which is the only
# safe direction for a kill switch. guardrail.py deliberately has none.
# (The other hooks point here for this note.)
_hoff=",${CLAUDE_HOOKS_OFF:-},"; _hoff=${_hoff// /}
case "$_hoff" in *,all,*|*,session_start,*) exit 0 ;; esac

# Read-only means read-only: `git status` normally rewrites the index to cache
# refreshed stat info, and a hook killed by a timeout would leave that lock
# orphaned. See the note in statusline.sh.
export GIT_OPTIONAL_LOCKS=0

host=$(hostname 2>/dev/null || echo unknown)
ips=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^(10|192\.168)\.' | head -4 | tr '\n' ',' | sed 's/,$//; s/,/, /g')
cwd=$(pwd)

git_line=""
if br=$(git -C "$cwd" rev-parse --abbrev-ref HEAD 2>/dev/null); then
  dirty=""; [ -n "$(git -C "$cwd" status --porcelain 2>/dev/null | head -1)" ] && dirty=", dirty"
  git_line=" · git: ${br}${dirty}"
fi

docker_line=""
# Bounded or not at all: a stuck docker daemon must not stall every session start.
bound=""
if command -v timeout >/dev/null 2>&1; then bound="timeout"
elif command -v gtimeout >/dev/null 2>&1; then bound="gtimeout"; fi
if [ -n "$bound" ] && command -v docker >/dev/null 2>&1; then
  n=$("$bound" 3 docker ps -q 2>/dev/null | wc -l | tr -d ' ')
  [ -n "$n" ] && [ "$n" != "0" ] && docker_line=" · docker: ${n} containers up"
fi

# Which skill this session needs first is decided here, by where it runs, and not
# left to the model's reading of a description: a skill that is not named in the
# prompt is loaded far less often than one a hook names. On a homelab host, or in
# an infra directory, that skill is `homelab`. The file path is given too, so a
# plain Read works where the Skill tool is not offered.
infra=""
case "$host" in host-*|nas*|rpi-*|workstation*) infra=1 ;; esac
case "$cwd" in "$HOME"/infra|"$HOME"/infra/*) infra=1 ;; esac
if [ -n "$infra" ]; then
  ctx="Host context: you are on ${host} (${ips}) in ${cwd}${git_line}${docker_line}. This is a multi-host homelab. Load the \`homelab\` skill (~/.claude/skills/homelab/SKILL.md) before any ssh, Docker, storage or DNS step, and the \`networking\` skill before a firewall, VLAN or DNS-record change. Before any host-mutating command, confirm this is the intended machine. A hands-off session prepares an infra change and queues the applying step; it does not apply it."
else
  ctx="Host context: you are on ${host} (${ips}) in ${cwd}${git_line}${docker_line}. Before any host-mutating command, confirm this is the intended machine. Work on the homelab hosts (ssh, Docker, DNS, storage) starts with the \`homelab\` skill (~/.claude/skills/homelab/SKILL.md)."
fi

# Inside a corral sandbox the homelab protocol is not the relevant frame: the
# agent cannot mutate a host, and what it needs is to know the walls and ask for
# what the project needs ONCE, up front, rather than meet them one refusal at a
# time (corral's ADR 0001, "What a contained agent is told, and when", and its
# docs/agent-guide.md).
if [ -n "${ZNUC_CONTAINED:-}" ]; then
  proj="${ZNUC_CONTAINED_PROJECT:-$cwd}"
  if [ "$ZNUC_CONTAINED" = no-agent ]; then
    ctx="Host context: contained session (corral) on ${host}, guest tier, in ${proj##*/}${git_line}. No gateway: no push, no ssh, no actions."
  else
    ctx="Host context: contained session (corral) on ${host}, project ${proj##*/}${git_line}. The project is your only writable tree; git push/fetch, ssh, Apple signing and anything needing a secret go through a gateway outside, and secrets never come in. Before your first task here, run \`corral grants\` (what this session may do, and which changes count at once) and load the \`containment\` skill (~/.claude/skills/containment/SKILL.md), section \"First session in a project\". If the work will need anything not granted, ask for all of it at once with \`corral request KEY=VALUE\` and ONE short message to the owner — never discover walls one refusal at a time, never route around one. Something only the owner can run outside (a container restart, a merge, an install) is \`corral request --run 'CMD' --why ...\` (add --wait to block for the answer), never a chat message asking for a second terminal."
  fi
fi

# Assemble morph traces for sessions that died before their Stop hook ran.
# Detached and fully backgrounded: starting a session must never wait on morph,
# and the recovery script self-limits (6h min age, 5 per run, lockfile).
if [ -x "$HOME/.claude/bin/morph-recover-orphans" ]; then
  ( "$HOME/.claude/bin/morph-recover-orphans" >/dev/null 2>&1 & ) >/dev/null 2>&1
fi

# Append a continuity line if a previous session in THIS cwd died without a
# clean Stop. checkpoint.py only ever writes state=completed from its Stop hook,
# so anything still "active" is an interruption. Surfacing it here is the whole
# point of checkpointing — a record nobody reads is not resilience.
python3 - "$ctx" "$cwd" <<'PY' 2>/dev/null || true
import json, os, sys
from datetime import datetime, timedelta
from pathlib import Path

ctx, cwd = sys.argv[1], sys.argv[2]
root = Path(os.environ.get("CLAUDE_CHECKPOINT_DIR") or (Path.home() / ".claude" / "checkpoints"))
best = None
try:
    cutoff = datetime.utcnow() - timedelta(days=7)
    for state_file in root.glob("*/state.json"):
        try:
            with state_file.open() as fh:
                s = json.load(fh)
        except Exception:
            continue
        if not isinstance(s, dict) or s.get("state") == "completed":
            continue
        if s.get("cwd") != cwd:
            continue
        try:
            when = datetime.strptime(s.get("updatedAt", ""), "%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            continue
        if when < cutoff:
            continue
        if best is None or when > best[0]:
            best = (when, s)
except Exception:
    best = None

# Vault queue health. A queue that has silently stopped draining looks exactly
# like a queue with nothing to do, so say something when it needs a human.
try:
    vq = Path(os.environ.get("VAULT_QUEUE_DIR") or (Path.home() / ".claude" / "vault-queue"))
    dead = list((vq / "dead").glob("*.md")) if (vq / "dead").is_dir() else []
    over = (vq / "OVER_CAP").exists()
    pending_n = len(list(vq.glob("*.md"))) if vq.is_dir() else 0
    notes = []
    if dead:
        notes.append("{} vault note(s) were REJECTED by the inbox and are in "
                     "{}/dead/ — they need a look".format(len(dead), vq))
    if over:
        notes.append("the vault queue is over its size cap: nothing was dropped, but new "
                     "entries are being refused until it drains "
                     "(`python3 ~/.claude/bin/vault-spooler.py --status`)")
    elif pending_n > 50:
        notes.append("{} vault note(s) are queued and undelivered — the spooler may not "
                     "be draining".format(pending_n))
    if notes:
        ctx = ctx + " Vault queue: " + "; ".join(notes) + "."
except Exception:
    pass

if best is not None:
    when, s = best
    detail = s.get("detail") or "unknown"
    bits = "A previous session in this directory ended without a clean Stop ({}Z, {} turn(s)). Last activity: {!r}.".format(
        when.strftime("%Y-%m-%d %H:%M"), s.get("turns", "?"), detail)
    if s.get("needs"):
        bits += " It recorded needs: {!r}.".format(s["needs"])
    if s.get("dirty"):
        bits += " The working tree was dirty at the time."
    bits += " Full record: ~/.claude/checkpoints/{}/ (state.json + timeline.jsonl). Consider /resume before starting new work.".format(s.get("resumeSessionId", ""))
    ctx = ctx + " " + bits

print(json.dumps({"hookSpecificOutput": {
    "hookEventName": "SessionStart",
    "additionalContext": ctx,
}}))
PY
exit 0
