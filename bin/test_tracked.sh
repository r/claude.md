#!/usr/bin/env bash
# Every authored file is tracked.
#
# .gitignore here is a whitelist: "/*" ignores everything, then each authored folder is let back
# in by name. A file in a folder the list forgot is ignored in silence: it works on the machine
# that wrote it and never reaches another one. That happened twice (retired/README.md, and the
# routing eval's cases in evals/), and a test that read the file passed here all the same.
#
# The rule: in a top-level folder that holds at least one tracked file, nothing may be ignored by
# the catch-all alone. A file ignored by a pattern of its own (*.env, __pycache__/, skills/synced/)
# is ignored on purpose and is not a finding.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1 || { echo "skip — $ROOT is not a git checkout"; exit 0; }

bad=0
while IFS= read -r path; do
  [ -n "$path" ] || continue
  top="${path%%/*}"
  [ "$top" != "$path" ] || continue                       # a top-level file: the whitelist names each one
  [ -n "$(git -C "$ROOT" ls-files -- "$top" | head -1)" ] || continue   # a folder with nothing tracked is not authored
  why="$(git -C "$ROOT" check-ignore -v -- "${path%/}" 2>/dev/null | cut -f1)"
  case "$why" in
    *:"/*") echo "FAIL  $path is ignored by the catch-all in .gitignore; add '!/$top/' to the whitelist"; bad=$((bad + 1)) ;;
  esac
done < <(git -C "$ROOT" ls-files --others --ignored --exclude-standard --directory 2>/dev/null)

[ "$bad" -eq 0 ] || { echo "FAILED — $bad authored file(s) are not tracked"; exit 1; }
echo "ok — no authored file is hidden by the ignore whitelist"
