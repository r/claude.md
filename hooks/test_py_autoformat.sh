#!/usr/bin/env bash
# py_autoformat.sh runs ruff whether the machine has `timeout`, only `gtimeout`,
# or neither. It once called `timeout` by name, so on a machine without it the
# hook formatted nothing, in silence. Every tool here is a fake on a PATH this
# test builds: nothing real is formatted.
set -u
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
W=$(mktemp -d "${TMPDIR:-/tmp}/claude-test.XXXXXX"); trap 'rm -rf "$W"' EXIT
pass=0; fail=0
check() { if [ "$2" = "$3" ]; then echo "  ok    $1"; pass=$((pass+1)); else echo "  FAIL  $1: want [$2] got [$3]"; fail=$((fail+1)); fi; }

BASH_BIN=$(command -v bash)
# A PATH with only what the hook needs, each tool reached by its full path, so
# the machine's own `timeout` cannot leak in.
mkdir -p "$W/sys" "$W/proj/pkg" "$W/plain"
for tool in python3 dirname cat; do
  real=$(command -v "$tool")
  printf '#!/bin/sh\nexec "%s" "$@"\n' "$real" > "$W/sys/$tool"; chmod +x "$W/sys/$tool"
done
echo '[tool.ruff]' > "$W/proj/pyproject.toml"
echo 'x=1' > "$W/proj/pkg/a.py"
echo 'x=1' > "$W/plain/b.py"
echo 'x' > "$W/proj/notes.md"

fakes() {  # fakes NAME...: a fresh tool folder holding a fake ruff and the named bounders
  rm -rf "$W/fake" "$W/calls"; mkdir -p "$W/fake"
  printf '#!/bin/sh\necho "ruff $*" >> "%s/calls"\n' "$W" > "$W/fake/ruff"; chmod +x "$W/fake/ruff"
  for b in "$@"; do
    printf '#!/bin/sh\necho "%s $1" >> "%s/calls"\nshift\nexec "$@"\n' "$b" "$W" > "$W/fake/$b"; chmod +x "$W/fake/$b"
  done
}
run() {  # run FILE: the hook, as the harness calls it
  printf '{"tool_name":"Edit","tool_input":{"file_path":"%s"}}' "$1" | PATH="$W/fake:$W/sys" "$BASH_BIN" "$HERE/py_autoformat.sh"
  echo $?
}
calls() { if [ -f "$W/calls" ]; then grep -c "$1" "$W/calls" || true; else echo 0; fi; }

fakes timeout gtimeout
check "exit 0 with timeout" 0 "$(run "$W/proj/pkg/a.py")"
check "ruff ran twice (format, then check --fix)" 2 "$(calls '^ruff ')"
check "bounded by timeout, 30 seconds" 2 "$(calls '^timeout 30')"
check "gtimeout is not used when timeout exists" 0 "$(calls '^gtimeout')"
check "the file is named to ruff" 2 "$(calls "pkg/a.py")"

fakes gtimeout
check "exit 0 with only gtimeout" 0 "$(run "$W/proj/pkg/a.py")"
check "ruff still ran twice" 2 "$(calls '^ruff ')"
check "bounded by gtimeout" 2 "$(calls '^gtimeout 30')"

fakes
check "exit 0 with neither" 0 "$(run "$W/proj/pkg/a.py")"
check "ruff still ran twice, unbounded" 2 "$(calls '^ruff ')"

fakes timeout
check "a project with no ruff config is left alone" 0 "$(run "$W/plain/b.py")"
check "  (ruff did not run)" 0 "$(calls '^ruff ')"
check "a file that is not Python is left alone" 0 "$(run "$W/proj/notes.md")"
check "  (ruff did not run)" 0 "$(calls '^ruff ')"
rm -f "$W/fake/ruff"
check "no ruff and no uv: exit 0, nothing runs" 0 "$(run "$W/proj/pkg/a.py")"

echo "$pass passed, $fail failed"; [ "$fail" -eq 0 ]
