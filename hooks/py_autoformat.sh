#!/usr/bin/env bash
# PostToolUse(Write|Edit|MultiEdit) — auto ruff format + check --fix on edited
# .py files, but ONLY inside a project that opts into ruff (has pyproject/ruff
# config). Silent, and always exits 0 (never blocks or fails the turn).
set +e

# Kill switch -- CLAUDE_HOOKS_OFF=<id>[,<id>...] or =all silences this hook.
# Full rationale, and why guardrail.py has none, is in session_start.sh.
_hoff=",${CLAUDE_HOOKS_OFF:-},"; _hoff=${_hoff// /}
case "$_hoff" in *,all,*|*,py_autoformat,*) exit 0 ;; esac

input=$(cat)
file=$(printf '%s' "$input" | python3 -c 'import json,sys; print((json.load(sys.stdin).get("tool_input") or {}).get("file_path",""))' 2>/dev/null)

case "$file" in
  *.py) : ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0

# only format where a project opts into ruff
d=$(dirname "$file"); has_cfg=""
for _ in 1 2 3 4 5 6 7 8; do
  if [ -f "$d/pyproject.toml" ] || [ -f "$d/ruff.toml" ] || [ -f "$d/.ruff.toml" ]; then has_cfg=1; break; fi
  [ "$d" = "/" ] && break
  d=$(dirname "$d")
done
[ -n "$has_cfg" ] || exit 0

if command -v ruff >/dev/null 2>&1; then RUFF="ruff"
elif command -v uv >/dev/null 2>&1; then RUFF="uv run ruff"
else exit 0; fi

# $RUFF is unquoted on purpose: it is either `ruff` or `uv run ruff`, and the
# second one has to word-split into three argv entries. Quoting it looks tidier
# and silently breaks the uv path, which is the only path on a machine that has
# uv but no standalone ruff -- i.e. most of them.
#
# `timeout` is GNU: a Mac may have none, and Homebrew's is `gtimeout`. With
# neither, ruff runs unbounded. Calling `timeout` by name made the whole hook a
# no-op on such a machine, in silence.
if command -v timeout >/dev/null 2>&1; then BOUND="timeout 30"
elif command -v gtimeout >/dev/null 2>&1; then BOUND="gtimeout 30"
else BOUND=""; fi
# shellcheck disable=SC2086
$BOUND $RUFF format "$file"    >/dev/null 2>&1
# shellcheck disable=SC2086
$BOUND $RUFF check --fix "$file" >/dev/null 2>&1
exit 0
