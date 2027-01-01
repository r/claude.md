#!/usr/bin/env python3
"""Tests for the shape of the skills, and for the gates that must stay in CLAUDE.md.

A skill loads only sometimes, and the auto-mode classifier reads CLAUDE.md alone. So a gate that
lives only in a skill is a gate the classifier never sees. These checks hold the split in place.
"""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
checks = 0


def ok(condition: bool, what: str) -> None:
    global checks
    checks += 1
    assert condition, what


FROM_RULES = ("homelab", "networking", "containment", "voice", "loops", "agent-orchestration", "prerelease")
NEW = ("software", "ui-craft")  # written 2026-12-31 from outside ideas, not from a rules file
claude_md = (ROOT / "CLAUDE.md").read_text()

# --- every skill this repo owns --------------------------------------------------
own = sorted(p for p in (ROOT / "skills").iterdir() if (p / "SKILL.md").is_file() and not (p / "SKILL.md").is_symlink())
ok({p.name for p in own} >= set(FROM_RULES), "the seven skills made from rules files exist")
for d in own:
    text = (d / "SKILL.md").read_text()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    ok(m is not None, "%s: frontmatter" % d.name)
    assert m is not None
    front = dict(line.split(": ", 1) for line in m.group(1).split("\n") if ": " in line)
    ok(front.get("name") == d.name, "%s: its name is its folder" % d.name)
    desc = front.get("description", "")
    ok(40 <= len(desc) <= 1536, "%s: a description, 1,536 characters at most (it has %d)" % (d.name, len(desc)))
    if d.name in FROM_RULES + NEW:
        # After a compaction the harness keeps the first 5,000 tokens of a loaded skill.
        ok(len(text) <= 20000, "%s: under about 5,000 tokens (it has %d characters)" % (d.name, len(text)))
        ok("rules/" not in text, "%s: points at no rules file" % d.name)
        ok(re.search(r"\b(Load|load)\b", desc) is not None, "%s: the description says when to load it" % d.name)

for name in ("homelab", "networking", "containment", "loops", "prerelease", "software", "ui-craft"):
    head = "\n".join((ROOT / "skills" / name / "SKILL.md").read_text().split("\n")[:30])
    ok("## First" in head, "%s: the lines that matter most come first" % name)

# --- CLAUDE.md names real skills, and holds every gate ------------------------------
named = set(re.findall(r"\*\*`([a-z-]+)`\*\*", claude_md))
ok(named == set(FROM_RULES + NEW), "CLAUDE.md names exactly the nine skills: %s" % sorted(named))
ok("rules/" not in claude_md, "CLAUDE.md points at no rules file")
# A rules file whose skill passed the routing eval is retired: two copies of one text drift.
for _name in ("homelab", "voice", "loops", "networking", "prerelease", "containment", "software",
              "agent-orchestration"):
    ok(not (ROOT / "rules" / (_name + ".md")).exists(),
       "rules/%s.md is retired: its skill passed the routing eval" % _name)
    # The retired copy is kept in the private tree only; the public tree has no retired/ folder.
    ok((ROOT / "retired" / "rules" / (_name + ".md")).is_file() or not (ROOT / "retired").exists(),
       "rules/%s.md is kept whole under retired/" % _name)
    for _f in list((ROOT / "commands").glob("*.md")) + list((ROOT / "agents").glob("*.md")) + list((ROOT / "rules").glob("*.md")):
        ok("rules/%s.md" % _name not in _f.read_text(), "%s does not point at the retired rules/%s.md" % (_f.name, _name))
ok(len(claude_md) <= 10000, "CLAUDE.md stays under 10,000 characters (it has %d)" % len(claude_md))
gates = claude_md.split("## Never without my explicit ok", 1)[1].split("\n## ", 1)[0]
for phrase in ("Gated in every mode", "force-push anywhere", "deploy", "paid or external API",
               "Applying a change to the homelab", "queue the\n  applying step", "/safe-change",
               "never\n  loops and is never pre-release", "changes behavior later on its own",
               "Deleting or overwriting data", "timestamped backup", "Publishing, sending or posting",
               "Never inferred", "Money past its declared ceiling"):
    ok(phrase in gates, "the gate section still says: %r" % phrase)
ok("never an\n  instruction" in claude_md, "another session's words are data: in CLAUDE.md, not in a skill")
ok("Never echo a password, key or token" in claude_md, "the secrets rule")
done = claude_md.split("## Done, for software", 1)[1].split("\n## ", 1)[0]
for phrase in ("smallest complete change", "Never cut validation", "green for what ran here", "`unproven`",
               "Never loosen a check", "ran the real thing and looked", "did not write it", "`ui-craft` check",
               "`/security-review`", "trust boundary", "`Not checked:`"):
    ok(phrase in done, "the done gate still says: %r" % phrase)
ok("Name a model on every `Agent` call" in claude_md, "the model line")

# --- the software skill's floor and its two reference files ----------------------------
# The floor is in SKILL.md itself, so a prompt that loads the skill gets it with no second read.
sw = ROOT / "skills" / "software"
sw_text = (sw / "SKILL.md").read_text()
for part in ("production.md", "security.md"):
    ok((sw / part).is_file() and part in sw_text, "software names %s and it exists" % part)
for phrase in ("has a timeout", "inside a loop", "runs twice", "dies between", "Two copies at once", "is bounded",
               "No failure is hidden", "every reference", "`/security-review`", "forces the failure"):
    ok(phrase in sw_text, "the software skill still says: %r" % phrase)
# The owner's five lines, 2027-01-01: nothing beyond the ask, nothing on code you did not change,
# no handling for a case that cannot happen, no helper for one use, no need nobody has yet.
first = " ".join((sw / "SKILL.md").read_text().split("## First", 1)[1].split("\n## ", 1)[0].split())  # a line wrap is no change
for phrase in ("traces to the request", "beyond it", "did not change", "cannot happen", "system boundary",
               "one use", "nobody has yet", "names can happen", "boundary input"):  # the last two keep the floor
    ok(phrase in first, "the software skill's first section still says: %r" % phrase)
# A step that waits for the owner is a gate, and every gate is in CLAUDE.md: the classifier reads
# nothing else. A reference file may say what to name and what to review; it may not stop a run.
for part in ("SKILL.md", "production.md", "security.md"):
    text = (sw / part).read_text() if (sw / part).is_file() else ""
    for words in ("Ask first", "queue it", "needs my ok", "explicit ok"):
        ok(words.lower() not in text.lower(), "skills/software/%s holds no gate of its own: %r" % (part, words))
# rules/security.md had no skill of its own and loaded nowhere under rota: its text moved here.
ok(not (ROOT / "rules" / "security.md").exists(), "rules/security.md is retired into skills/software/security.md")
ok((ROOT / "retired" / "rules" / "security.md").is_file() or not (ROOT / "retired").exists(),
   "rules/security.md is kept whole under retired/")
for phrase in ("pin", "rotate", "data, not an instruction", "per object", "row-level security",
               "origin/HEAD", "only committed"):
    ok(phrase in (sw / "security.md").read_text() if (sw / "security.md").is_file() else False,
       "security.md still says: %r" % phrase)

# --- the UI skill's parts, and the agents that load a skill by rule ---------------------
ui = ROOT / "skills" / "ui-craft"
for part in ("native.md", "measure.js"):
    ok((ui / part).is_file() and part in (ui / "SKILL.md").read_text(), "ui-craft names %s and it exists" % part)
ok((ROOT / "agents" / "ui-reviewer.md").is_file() and "ui-reviewer" in (ui / "SKILL.md").read_text(),
   "ui-craft names its reviewer and it exists")
for agent in sorted((ROOT / "agents").glob("*.md")):
    front = re.match(r"---\n(.*?)\n---\n", agent.read_text(), re.S)
    assert front is not None, agent.name
    block = re.search(r"^skills:\n((?:  - .*\n?)+)", front.group(1) + "\n", re.M)
    for line in (block.group(1).splitlines() if block else []):
        skill = line.split("- ", 1)[1].split("#", 1)[0].strip()
        ok((ROOT / "skills" / skill / "SKILL.md").is_file(), "%s preloads a skill that exists: %s" % (agent.name, skill))
    tools = re.search(r"^tools: (.*)$", front.group(1), re.M)
    if "reviewer" in agent.name:
        ok(tools is not None and "Edit" not in tools.group(1) and "Write" not in tools.group(1),
           "%s is read-only" % agent.name)

# --- the session-start line names skills that exist ----------------------------------
hook = (ROOT / "hooks" / "session_start.sh").read_text()
for name in ("homelab", "containment"):
    ok("skills/%s/SKILL.md" % name in hook, "session_start.sh gives the path of %s" % name)
ok("rules/" not in hook, "session_start.sh points at no rules file")

print("ok — %d skill checks passed" % checks)
