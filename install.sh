#!/usr/bin/env bash
# install.sh — install this portable Claude Code config into ~/.claude.
#
# Safe by design:
#   * Only writes the AUTHORED config (CLAUDE.md, settings.json, skills/, commands/,
#     agents/, hooks/, bin/, docs/, README/INSTALL, .gitignore, the *.example files).
#   * NEVER touches runtime state — projects/, sessions/, history.jsonl, caches,
#     credentials — if a ~/.claude already exists.
#   * Backs up anything it would overwrite into ~/.claude/.backup-<timestamp>/.
#   * Three skills are templates you fill in (homelab, networking, voice). Once one
#     differs from its template, a later install keeps yours and never overwrites it.
#   * Idempotent: re-running produces the same result.
# Works on macOS (bash 3.2, BSD userland) and Linux.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-$HOME/.claude}"
TS="$(date +%Y%m%d-%H%M%S)"
BACKUP="$DEST/.backup-$TS"

ITEMS="CLAUDE.md settings.json .gitignore README.md INSTALL.md LICENSE otel.env.example bootstrap.profile.example commands agents hooks bin skills docs"

# The skills that are templates for you to fill in, relative to the config root.
PERSONAL="skills/homelab/SKILL.md skills/networking/SKILL.md skills/voice/SKILL.md"

echo "Installing portable Claude Code config"
echo "  from: $SRC"
echo "  into: $DEST"
echo

mkdir -p "$DEST"

# Back up + copy each authored item; leave everything else in $DEST untouched.
# skills/ is copied as a whole, so a template skill you have filled in is first
# preserved and put back afterwards (never overwritten, never lost — and it is in
# the backup too).
backed_up=0
preserved="$DEST/.install-preserve-$TS"
for target in $PERSONAL; do
  if [ -f "$DEST/$target" ] && ! cmp -s "$DEST/$target" "$SRC/$target"; then
    mkdir -p "$preserved/$(dirname "$target")"
    cp -p "$DEST/$target" "$preserved/$target"
  fi
done

for item in $ITEMS; do
  [ -e "$SRC/$item" ] || continue
  if [ -e "$DEST/$item" ]; then
    mkdir -p "$BACKUP"
    cp -R "$DEST/$item" "$BACKUP/"
    rm -rf "$DEST/$item"
    backed_up=1
  fi
  cp -R "$SRC/$item" "$DEST/$item"
done

# Put back each template skill you had filled in; say which ones are still templates.
for target in $PERSONAL; do
  if [ -f "$preserved/$target" ]; then
    cp -p "$preserved/$target" "$DEST/$target"
    echo "Kept your existing $target (not overwritten)."
  elif [ -f "$DEST/$target" ]; then
    echo "$target is a template — fill it in."
  fi
done
rm -rf "$preserved"

# Ensure executables are executable regardless of how the tree was obtained
# (a clone on a core.fileMode=false filesystem, a copied directory, an archive).
chmod +x "$DEST"/hooks/*.sh "$DEST"/hooks/*.py "$DEST"/bin/* 2>/dev/null || true

if [ "$backed_up" -eq 1 ]; then
  echo "Existing config backed up to: $BACKUP"
  echo
fi
echo "Config installed."
echo

# --- preflight: report what's present, install nothing without your say-so ---
echo "Preflight checks:"
have() { command -v "$1" >/dev/null 2>&1; }

if have python3; then
  echo "  ✓ python3 (all hooks are stdlib-only — nothing to pip install)"
else
  echo "  ✗ python3 MISSING — REQUIRED. The guardrail fails closed: without python3 every Bash, Write and Edit call is blocked."
  echo "      macOS:  install the Xcode Command Line Tools ('xcode-select --install') or 'brew install python'"
fi

if have git; then
  echo "  ✓ git"
else
  echo "  ✗ git MISSING — required for the loop/commit workflow."
fi

if have ruff; then
  echo "  ✓ ruff (Python auto-format hook active)"
elif have uv; then
  echo "  ✓ uv (Python auto-format hook active via 'uv run ruff')"
else
  echo "  · ruff/uv not found — Python auto-format hook will no-op (optional)."
fi

if have docker; then
  echo "  ✓ docker (session banner will show container count)"
else
  echo "  · docker not found — session banner just omits it (optional)."
fi

if have timeout; then
  echo "  ✓ timeout available"
elif have gtimeout; then
  echo "  ✓ gtimeout available (the hooks use it)"
else
  echo "  · no 'timeout' — the format hook runs unbounded and the banner omits the container count (macOS: 'brew install coreutils' adds gtimeout)."
fi

if have morph; then
  echo "  ✓ morph (VCS mirror active)"
else
  echo "  · morph not found — bin/morph-mirror no-ops cleanly (optional)."
fi

echo
echo "Done. Open a new Claude Code session; the status line and session banner confirm it's live."
echo "First thing to do: read ~/.claude/CLAUDE.md and edit it to match how YOU work."
