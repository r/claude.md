#!/usr/bin/env bash
# Statusline:  host │ ~/dir ⎇ branch* │ Model
#              + under rota, with no zellij bar showing it: the session's rota row
# Reads Claude Code's session JSON on stdin. Always prints something; never fails.
set +e

# Kill switch -- CLAUDE_HOOKS_OFF=<id>[,<id>...] or =all silences this hook.
# Full rationale, and why guardrail.py has none, is in session_start.sh.
_hoff=",${CLAUDE_HOOKS_OFF:-},"; _hoff=${_hoff// /}
case "$_hoff" in *,all,*|*,statusline,*) exit 0 ;; esac

# The statusline runs constantly and on a short timeout — a SIGKILL mid-`git
# status` orphans a zero-byte .git/index.lock in whatever repo the owner is in, and
# every later git command then refuses to run. `git status` looks read-only but
# rewrites the index to cache refreshed stat info, taking the lock to do it.
# GIT_OPTIONAL_LOCKS=0 skips that refresh (git(1); git-status(1) recommends
# exactly this for "scripts running status in the background"). Cost: a file
# that is only stat-dirty may show the * for one refresh. Never take a lock we
# might not live long enough to release.
export GIT_OPTIONAL_LOCKS=0

input=$(cat)
model=$(printf '%s' "$input" | python3 -c 'import json,sys
try:
    d=json.load(sys.stdin); print((d.get("model") or {}).get("display_name",""))
except Exception: print("")' 2>/dev/null)
cwd=$(printf '%s' "$input" | python3 -c 'import json,sys
try:
    d=json.load(sys.stdin); print((d.get("workspace") or {}).get("current_dir") or d.get("cwd") or "")
except Exception: print("")' 2>/dev/null)
[ -z "$cwd" ] && cwd=$(pwd)

host=$(hostname -s 2>/dev/null || hostname 2>/dev/null || echo "?")
short=$(printf '%s' "$cwd" | sed "s|^$HOME|~|")

git_part=""
if br=$(git -C "$cwd" rev-parse --abbrev-ref HEAD 2>/dev/null); then
  star=""; [ -n "$(git -C "$cwd" status --porcelain 2>/dev/null | head -1)" ] && star="*"
  git_part=" ⎇ ${br}${star}"
fi

printf '%s │ %s%s │ %s' "$host" "$short" "$git_part" "${model:-Claude}"

# parley: an unread count, when another session has written to this one at a
# table (parley's docs/interfaces.md). Display-only, kept by parley's steward;
# the file is named by the session corral named, else by this zellij pane.
# On the first row, which shows under a zellij bar too. Nothing without parley.
pid_file=""
if [ -n "${PARLEY_SESSION:-}" ]; then pid_file="$HOME/.parley/status/$PARLEY_SESSION.unread"
elif [ -n "${ZELLIJ_SESSION_NAME:-}" ] && [ -n "${ZELLIJ_PANE_ID:-}" ]; then
  pid_file="$HOME/.parley/status/${ZELLIJ_SESSION_NAME}-p${ZELLIJ_PANE_ID}.unread"
fi
if [ -n "$pid_file" ] && [ -r "$pid_file" ]; then
  n=$(head -c 12 "$pid_file" | tr -cd '0-9')
  [ -n "$n" ] && [ "$n" != 0 ] && printf ' │ ✉ %s' "$n"
fi

# rota: this session's seat, windows and state, rendered by its supervisor into
# the control dir (rota's docs/status-file.md, decision 0028), which a sandboxed
# session can read too. Skipped where a zellij bar already shows it (ROTA_BAR=1,
# set by dotfiles' layout) or paddock's toolbar does (PADDOCK=1, paddock ADR
# 0017) -- the same row twice is noise. Both rows, as
# zellij's bar shows them: the second holds the other seats' limits (and leads
# with an error count when there is one), which is what a bare `claude` at a
# prompt has no other way to see.
bar="${ROTA_CONTROL_DIR:+$ROTA_CONTROL_DIR/bar.txt}"
if [ -n "$bar" ] && [ "${ROTA_BAR:-}" != "1" ] && [ "${PADDOCK:-}" != "1" ] && [ -r "$bar" ]; then
  r1=""; r2=""
  { IFS= read -r r1; IFS= read -r r2; } < "$bar"
  [ -n "$r1" ] && printf '\n%s' "$r1"
  if [ -n "$r2" ]; then printf '\n%s' "$r2"; fi
fi
