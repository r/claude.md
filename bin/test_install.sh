#!/usr/bin/env bash
# install.sh into an empty home: the authored config lands, the generated
# settings parse, every hook is executable, a template skill that was filled in is
# never overwritten, and a second run changes nothing.
set -u
HERE=$(cd -- "$(dirname -- "$0")/.." && pwd)
# An installed ~/.claude holds no installer: this test belongs to the clone.
[ -f "$HERE/install.sh" ] || { echo "skip — no install.sh beside this copy (an installed config, not the clone)"; exit 0; }
W=$(mktemp -d "${TMPDIR:-/tmp}/claude-test.XXXXXX"); trap 'rm -rf "$W"' EXIT
pass=0; fail=0
check() { if [ "$2" = "$3" ]; then echo "  ok    $1"; pass=$((pass+1)); else echo "  FAIL  $1: want [$2] got [$3]"; fail=$((fail+1)); fi; }

D="$W/home/.claude"
out=$(HOME="$W/home" bash "$HERE/install.sh" "$D" 2>&1); rc=$?
check "install.sh exits 0 into an empty home" 0 "$rc"
for f in CLAUDE.md settings.json README.md INSTALL.md skills/loops/SKILL.md skills/containment/SKILL.md skills/homelab/SKILL.md hooks/session_start.sh hooks/statusline.sh bin/run-tests; do
    check "installed: $f" yes "$([ -e "$D/$f" ] && echo yes || echo no)"
done
check "settings.json is JSON" 0 "$(python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$D/settings.json" >/dev/null 2>&1; echo $?)"
check "every hook settings.json names exists and is executable" "" \
    "$(python3 - "$D" <<'PY'
import json, os, re, sys
d = sys.argv[1]
s = json.load(open(os.path.join(d, "settings.json")))
cmds = []
def walk(x):
    if isinstance(x, dict):
        if x.get("type") == "command" and "command" in x: cmds.append(x["command"])
        for v in x.values(): walk(v)
    elif isinstance(x, list):
        for v in x: walk(v)
walk(s)
bad, seen = [], 0
for c in cmds:
    for rel in re.findall(r"\.claude/((?:hooks|bin)/[A-Za-z0-9_./-]+)", c):
        seen += 1
        path = os.path.join(d, rel)
        if not (os.path.isfile(path) and os.access(path, os.X_OK)): bad.append(rel)
if seen < 5: bad.append("only %d hook files found in settings.json" % seen)
print(" ".join(bad))
PY
)"
check "the template skills are installed" yes "$([ -f "$D/skills/homelab/SKILL.md" ] && [ -f "$D/skills/voice/SKILL.md" ] && echo yes || echo no)"
check "the first run says they are templates" yes "$(printf '%s' "$out" | grep -q 'skills/voice/SKILL.md is a template' && echo yes || echo no)"
echo "mine" > "$D/skills/voice/SKILL.md"
out2=$(HOME="$W/home" bash "$HERE/install.sh" "$D" 2>&1)
check "a second run keeps a template skill that was filled in" mine "$(cat "$D/skills/voice/SKILL.md")"
check "and says so" yes "$(printf '%s' "$out2" | grep -q 'Kept your existing skills/voice/SKILL.md' && echo yes || echo no)"
check "an untouched template is refreshed, not kept" yes "$(cmp -s "$HERE/skills/homelab/SKILL.md" "$D/skills/homelab/SKILL.md" && echo yes || echo no)"
check "and leaves the config as installed" yes "$(diff -rq "$HERE/hooks" "$D/hooks" >/dev/null && echo yes || echo no)"
echo "$pass passed, $fail failed"; [ "$fail" -eq 0 ]
