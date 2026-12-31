"""Safety rules for the PreToolUse guardrail (hooks/guardrail.py).

This is DATA, not logic — a plain Python literal so the guardrail needs nothing
but the standard library. That is deliberate and load-bearing:

  A security control that fails open when a dependency is missing is not a
  security control. The rules used to live in YAML, which meant a machine
  without PyYAML installed silently allowed every destructive command. Python
  ships a dict literal parser; it does not ship a YAML one. So we use a dict.

Raw strings (r'...') also mean the regexes read exactly as you'd type them into
`grep` — no backslash doubling, which is why this isn't JSON either.

Each rule has:
    action: "deny" | "ask"
    why:    short human explanation
    all:    list of regexes that must ALL match for the rule to fire
    guard:  (optional) extra engine-evaluated condition; currently only
            "default-branch-push" — fires only when a `git push` lands on
            main/master (resolves the current branch for bare/HEAD pushes) AND
            the repo holds another person's commits. Exempt: a repo Claude
            started, and a fast-forward push in a repo whose every commit is
            its owner's or Claude's (see _repo_origin in guardrail.py)
    hint:   (optional) replaces the generic ask/deny boilerplate — use it to
            tell the agent how to KEEP WORKING (e.g. branch off), not just stop

`bash` rules are matched against each command SEGMENT (split on ; & | newline)
after leading sudo/env/wrappers are stripped, so a `^` anchors to the start of
an actual command — prose mentions of dangerous words (e.g. in a commit
message) don't trip it. The same rules judge every segment of a script the command
runs (`bash F`, `source F`, `./F`, `python F`) — see guardrail.py, "scripts".
`write` rules scan Write/Edit/MultiEdit content.

UNREADABLE, below RULES, says what happens when a command runs a script the
guardrail cannot read.

To tune the guardrail, edit THIS file — no changes to guardrail.py needed.
Run `python3 test_guardrail.py` afterwards; it covers every rule below.
"""

from __future__ import annotations

from typing import Any

RULES: dict[str, list[dict[str, Any]]] = {
    "bash": [
        # --- deny: catastrophic, essentially never legitimate via Claude ---
        {
            "action": "deny",
            "why": "recursive force-rm of a system root",
            "all": [
                r"^rm\b",
                r"-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r|(?:--recursive\b.*--force|--force\b.*--recursive)",
                r"(?:^|\s)(?:/|/\*|~|~/\*|\$HOME|\$\{HOME\}|/home|/mnt|/etc|/var|/usr|/bin|/lib|/boot|/root|/opt|/sys|/proc)(?:/\*)?(?:\s|$)",
            ],
        },
        {
            "action": "deny",
            "why": "mkfs would format a filesystem",
            "all": [r"^mkfs(?:\.\w+)?\s+\S"],
        },
        {
            "action": "deny",
            "why": "dd writing directly to a disk device",
            "all": [r"^dd\s+\S", r"\bof=/dev/(?:sd|nvme|vd|mmcblk|disk)"],
        },
        {
            "action": "deny",
            "why": "recursive chmod 777 on /",
            "all": [r"^chmod\s+-R\s+0*777\s+/(?:\s|$)"],
        },
        {
            # The classic bomb `:(){ :|:& };:` contains ; & | — which are exactly
            # the command-segment separators guardrail.py splits on — so a
            # full-string pattern can never match a post-split segment. Match
            # instead on the colon-function *definition* `:(){`, which lands
            # intact in the first segment and is essentially never legitimate.
            "action": "deny",
            "why": "fork bomb (colon-function definition)",
            "all": [r"^:\s*\(\s*\)\s*\{"],
        },
        {
            "action": "deny",
            "why": "redirecting output onto a disk device",
            "all": [r">\s*/dev/(?:sd|nvme|vd|mmcblk|disk)"],
        },
        # --- ask: destructive but sometimes legitimate (force a confirmation) ---
        {
            "action": "ask",
            "why": "zfs destroy removes a dataset/snapshot",
            "all": [r"^zfs\s+destroy\s+\S"],
        },
        {
            "action": "ask",
            "why": "zpool destroy removes an entire pool",
            "all": [r"^zpool\s+destroy\s+\S"],
        },
        {
            "action": "ask",
            "why": "docker system prune -a removes all unused images",
            "all": [r"^docker\s+system\s+prune\b.*(?:-a|--all)"],
        },
        {
            # `docker volume prune` needs no argument (it prunes ALL unused
            # volumes), so require an arg only for `rm`; bare `prune` is the
            # dangerous form to catch.
            "action": "ask",
            "why": "removing docker volumes can delete stateful data",
            "all": [r"^docker\s+volume\s+(?:prune\b|rm\s+\S)"],
        },
        {
            "action": "ask",
            "why": "git push --force can overwrite remote history",
            # `--force`, and `-f` alone or in a cluster (`-fu`). `--force-with-lease`
            # (and `--force-if-includes`, which only tightens a lease) is left to
            # the guard below: it asks on main, and off main wherever the repo
            # holds another person's commits.
            "all": [r"^git\b.*\bpush\b.*(?:--force(?!-with-lease|-if-includes)|\s-[A-Za-z]*f[A-Za-z]*(?:\s|$))"],
        },
        # --- ask: agency — only the outward-facing edge, not everyday git.
        # Commits and feature-branch pushes are FREE: they're local/recoverable
        # (git reset; re-push a branch) and the loop doctrine's "keep = commit"
        # depends on them not halting auto mode. What still stops for a nod is
        # publishing to the MAINLINE: any push that targets main/master —
        # explicit refspec, HEAD/bare push while on main (the engine resolves the
        # current branch), --all/--mirror — plus force-pushes (rule above) and
        # the unattended-scheduling rules below. Anchored to the git SUBCOMMAND
        # so `git log --grep push` doesn't trip.
        #
        # The guard also asks WHOSE mainline it is. What's being protected is
        # another person's history. A repo Claude started has none, so the
        # engine lets that push through. A repo a person started, in which every
        # commit is theirs or Claude's, has none either: a push that only
        # fast-forwards its main passes (2026-12-30; before that it asked, and
        # 49 of 49 asks were approved). A force in any spelling, a deletion or a
        # mirror still asks there. Origin is read off the ROOT COMMIT and the
        # author list, with overrides in ~/.claude/repo-origins.json — nothing
        # is written into the repo itself (see docs/mainline-gate.md).
        # Unclassifiable => human => still asks.
        # The force-push rule above carries no guard: gated everywhere.
        #
        # `Bash(git push:*)` is an allow rule since 2026-12-31 (a headless test
        # showed this hook's ask beats an allow rule, in default mode and in
        # auto mode). So the guard is now the only reader of a `git push …`, and
        # it does three more things, on every branch:
        #   - asks about a push that goes to a URL or a path, names the far
        #     end's program, overrides config, or asks the server to merge;
        #   - asks about a push that can delete or rewrite a remote branch
        #     (a leased force passes in a repo with nobody else's commits);
        #   - records every push it lets through (kinds push:branch,
        #     push:rewrite, push-main:*), read with `bin/waived`.
        {
            "action": "ask",
            "why": "this push lands on the main/master of a repo with another person's commits in it, or rewrites one — that mainline is the outward edge (feature-branch pushes, Claude-origin repos, and a fast-forward in a repo that is all yours, don't ask)",
            "all": [r"^git\s+(?:-C\s+\S+\s+|-c\s+\S+\s+)*push\b"],
            "guard": "default-branch-push",
            "hint": (
                "This push lands on a main/master that needs the owner's explicit ok: the repo "
                "holds another person's commits, or its history could not be read, or the "
                "push is more than a fast-forward (`~/.claude/bin/repo-origin` says which). "
                "Don't stall: branch instead — `git switch -c <topic>` (move your commits "
                "over if you're sitting on main), push THAT branch (free), and stage the "
                "mainline merge in NEEDS-APPROVAL.md. Push main directly only when the owner "
                "has said yes this session."
            ),
        },
        {
            "action": "ask",
            "why": "crontab -e/-r or install schedules an unattended job (crontab -l is read-only)",
            "all": [r"^crontab\b(?!.*\s-l(?:\s|$))"],
        },
        {
            "action": "ask",
            "why": "`at` / `batch` schedules a command to run later, unattended",
            # The command word only: the engine splits segments outside quotes
            # and strips sudo/env/nohup/exec, so `grep "x\|at most"` and
            # `echo at` never reach here as `at …`. A path (`/usr/bin/at`) is
            # the same program; `atq`/`atrm` only list or remove jobs.
            "all": [r"^(?:\S*/)?(?:at|batch)(?:\s|$)"],
        },
        {
            "action": "ask",
            "why": "enabling or starting a systemd timer arms an unattended job",
            "all": [r"^systemctl\b", r"\b(?:enable|start)\b", r"\.timer(?:\s|$)"],
        },
        {
            "action": "ask",
            "why": "systemd-run --on-* schedules a transient unattended job",
            "all": [r"^systemd-run\b", r"--on-"],
        },
    ],
    "write": [
        {
            "action": "ask",
            "why": "a private key",
            "all": [r"-----BEGIN (?:OPENSSH |RSA |EC |DSA |PGP )?PRIVATE KEY-----"],
        },
        {
            "action": "ask",
            "why": "an AWS secret access key",
            "all": [r"aws_secret_access_key\s*=\s*[A-Za-z0-9/+]{30,}"],
        },
    ],
}

# What to do when a command runs a script the guardrail cannot read: "ask"
# prompts, "pass" has no opinion and reads on. A kind this table does not name
# asks. The guardrail still reads every script it CAN read and judges each
# command in it by the rules above; this table is only about the rest.
#
# Evidence (laptop transcripts, 2026-11-16 to 2026-12-30, when every kind
# asked): 244 asks, of which 113 a path decided at run time, 89 a file the same
# command wrote, 29 a missing file, 11 a Python command built at run time.
# the owner approved 133 and none of them hid a gated step. A program piped into a
# shell never came up, so that ask stays.
UNREADABLE: dict[str, str] = {
    "pipe": "ask",             # curl … | sh — a program that is not a file at all
    "nested": "ask",           # $($($(…))) past Python's recursion limit
    "runtime-path": "pass",    # bash "$DIR/steps.sh", a glob, a loop variable
    "rewritten": "pass",       # cat > x.sh <<EOF … EOF; bash x.sh
    "missing": "pass",         # no such file, or the OS refused the read
    "dynamic-command": "pass", # a Python script whose subprocess command is computed
    "unparsed": "pass",        # run as Python, does not parse as Python
    "interpreter": "pass",     # a #! the guardrail does not read (node, ruby, …)
    "too-big": "pass",         # over SCRIPT_MAX_BYTES
    "too-deep": "pass",        # a script nested deeper than SCRIPT_DEPTH
}
