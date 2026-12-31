#!/usr/bin/env bash
# Tests for statusline.sh's rota line: the session's row from rota's bar.txt,
# shown only where no zellij bar already shows it.
#
# No network, no real repo, no ~/.claude or ~/.rota state touched: the control
# dir is a temp dir holding a bar.txt written here.
set -u

HOOKS="$(cd "$(dirname "$0")" && pwd)"
TMP=$(mktemp -d "${TMPDIR:-/tmp}/claude-test.XXXXXX")
trap 'rm -rf "$TMP"' EXIT

pass=0; fail=0
ok()  { printf '  ok   %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  FAIL %s\n' "$1"; fail=$((fail+1)); }

ctl="$TMP/control"
mkdir -p "$ctl" "$TMP/cwd"
printf '\033[48;5;236msecondary  5h 4%%  7d 56%%  ok\033[0m\n\033[48;5;236mprimary 5h 12%% 7d 88%%\033[0m\n' >"$ctl/bar.txt"
json="{\"model\":{\"display_name\":\"Opus\"},\"workspace\":{\"current_dir\":\"$TMP/cwd\"}}"

run() { printf '%s' "$json" | env -u ROTA_BAR -u ROTA_CONTROL_DIR "$@" bash "$HOOKS/statusline.sh"; }
lines() { printf '%s\n' "$1" | wc -l | tr -d ' '; }

out=$(run)
[ "$(lines "$out")" = 1 ] && ok "not under rota: one line" || bad "not under rota: $out"

out=$(run ROTA_CONTROL_DIR="$ctl")
if [ "$(lines "$out")" = 3 ] && printf '%s' "$out" | sed -n 2p | grep -q "secondary  5h 4%" \
    && printf '%s' "$out" | tail -1 | grep -q "primary 5h 12%"; then
    ok "under rota, no bar: both rows below, as zellij's bar shows them"
else
    bad "under rota: $out"
fi

printf 'secondary  ok\n' >"$ctl/bar.txt"
out=$(run ROTA_CONTROL_DIR="$ctl")
[ "$(lines "$out")" = 2 ] && ok "a bar with one row: no empty second line" || bad "one row: $out"
run ROTA_CONTROL_DIR="$ctl" >/dev/null; rc=$?
[ "$rc" = 0 ] && ok "and it still exits 0" || bad "one row: exit $rc"
printf '\033[48;5;236msecondary  5h 4%%  7d 56%%  ok\033[0m\n\033[48;5;236mprimary 5h 12%% 7d 88%%\033[0m\n' >"$ctl/bar.txt"

out=$(run ROTA_CONTROL_DIR="$ctl" ROTA_BAR=1)
[ "$(lines "$out")" = 1 ] && ok "a zellij bar shows it: not twice" || bad "with ROTA_BAR=1: $out"

out=$(run ROTA_CONTROL_DIR="$TMP/nowhere")
[ "$(lines "$out")" = 1 ] && ok "no bar.txt (an older rota, --exec): one line" || bad "no bar.txt: $out"

printf 'secondary  ok\n⚠ 2 errors · rota logs --errors  primary 5h 12%%\n' >"$ctl/bar.txt"
out=$(run ROTA_CONTROL_DIR="$ctl")
if [ "$(lines "$out")" = 3 ] && printf '%s' "$out" | tail -1 | grep -q "⚠ 2 errors"; then
    ok "an error count brings the second row"
else
    bad "error count: $out"
fi

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
