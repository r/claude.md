#!/usr/bin/env python3
"""PreToolUse guardrail — a small, data-driven safety net over the ~/.claude
safe-change rules.

The specifics live in guardrail_rules.py (action + why + regexes). This file
is just the engine: for a Bash command it checks each command segment (leading
sudo/env stripped, so prose mentions don't trip it; a heredoc body is data, not
commands, unless a shell reads it), and when a segment runs a file (`bash F`,
`source F`, `./F`, `python F.py`) it reads that file and checks its commands by
the same rules, asking when it cannot read one; for Write/Edit it scans the
content for secrets.

FAILS CLOSED, since 2026-12-31 (the owner's decision). Until then any error here
allowed the action, so that a bug could never block every tool call on every
host. That traded a loud failure for a silent one, and the silent one happened
twice: an import error on a Python 3.8 box let `rm -rf /` through, and a
NameError written in December would have switched the whole guardrail off with
nothing to show for it. Now its own error asks about the call instead of passing
it (run(), at the bottom), and the settings entry carries `"onFailure": "block"`
for what this file cannot catch itself: an import error, a missing interpreter,
a timeout. The price is real and accepted: a broken guardrail stops Bash, Write
and Edit until its owner repairs it, in his own terminal, with a revert.

STDLIB ONLY — deliberately. A guardrail that needs a third-party import is a
trap: the rules used to be YAML, so any machine without PyYAML installed had a
guardrail that silently allowed everything. A security control you can disarm by
NOT installing something is not a control. The rules are now a Python dict
literal, which every Python can read.

NO KILL SWITCH, for the same reason. Every other hook honours CLAUDE_HOOKS_OFF
so you can silence it while debugging it; this one does not, and naming
`guardrail` (or `all`) in that variable does nothing. The other hooks are
ergonomics — a nudge, a formatter, a status line — and the cost of a wrong
silence is a missing reminder. This one is the deterministic half of the "never
do these" list, and a control an env var can switch off is a control an
injection can switch off: one settings.json `env` block, or one exported
variable, and the gate is gone with nothing in the transcript to say so. If it
is genuinely in the way, edit settings.base.json and say so out loud in the diff —
that is a change with an author and a commit, which is the whole difference.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
# Callable from typing, NOT collections.abc: subscripting the collections.abc
# version (`Callable[[], ...]`) is PEP 585 and also needs 3.9. typing.Callable
# is subscriptable everywhere we run. Same reasoning as Rule/BranchFn below.
from typing import Any, Callable, Dict, Optional, Tuple

WRAPPER = re.compile(r"^(?:\s*(?:\w+=\S+|sudo|nohup|time|env|command|exec)\s+)*")
SEGMENT = re.compile(r"[;&|\n]+")
# A heredoc operator and its delimiter word: `<<EOF`, `<<-EOF`, `<<'EOF'`, `<<"EOF"`,
# `<<\EOF`. Not `<<<` (a here-string: one word, no body). The quoting of the word
# changes expansion, not where the body ends, so it is read and dropped.
HEREDOC = re.compile(r"<<(-?)\s*(?:'([^']+)'|\"([^\"]+)\"|\\?([^\s;&|<>()]+))")
# Commands that run a heredoc body AS COMMANDS. Fed to anything else (`cat`,
# `tee`, `python3 -`, `git commit -F -`), the body is data: a file's content,
# a commit message, source code in another language.
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "ssh", "eval", "su"}
DEFAULT_BRANCHES = {"main", "master"}
PUSH_REF_PREFIX = "refs/heads/"
# Dict[str, Any], NOT `dict[str, Any]` — same trap as BranchFn below, one
# version lower. This is a runtime assignment, so `from __future__ import
# annotations` does not defer it, and PEP 585 builtin subscripting needs 3.9.
# host-a runs Ubuntu 20.04 / Python 3.8.10, where this raised TypeError at
# import: the hook exited 1 with a traceback, PreToolUse treated that as a
# non-blocking error, and every dangerous command sailed straight through.
# The floor is the OLDEST python across the fleet (3.8), not the newest.
Rule = Dict[str, Any]
# Optional[str], NOT `str | None`. This line is a runtime assignment, not an
# annotation, so `from __future__ import annotations` does not defer it — and
# PEP 604 unions need Python 3.10. macOS ships 3.9, where `str | None` raises
# TypeError at import and the hook crashes: when it failed open that meant no
# guardrail at all, in silence; now it means every call is blocked. The floor is
# 3.8, as above.
BranchFn = Callable[[], Optional[str]]
# Takes the command segment (so a `git -C <dir> push` is judged against the repo
# it actually pushes, not the session cwd) and returns "claude" | "solo" |
# "human" | None. "solo": a person started it and nobody else has a commit in it.
OriginFn = Callable[[str], Optional[str]]
# Author addresses that are nobody's mainline to protect.
NOT_A_PERSON = {"noreply@anthropic.com"}
BOT_ADDRESS = re.compile(r"\[bot\]@users\.noreply\.github\.com$")

# Who is at the keyboard. Claude Code records how a session was started: "cli"
# is a person in a terminal. Anything else (the SDK, a pipeline worker, the
# vault curator) is a session nobody watches, and so is one where the variable
# is missing: unknown reads as unattended, which is the direction that asks.
ENTRYPOINT_ENV = "CLAUDE_CODE_ENTRYPOINT"
ATTENDED_ENTRYPOINTS = {"cli"}


def attended(env: dict[str, str] | None = None) -> bool:
    if env is None:
        import os  # local, like every os use here: most calls never need it

        return os.environ.get(ENTRYPOINT_ENV, "") in ATTENDED_ENTRYPOINTS
    return env.get(ENTRYPOINT_ENV, "") in ATTENDED_ENTRYPOINTS


# --- the audit trail: every ask the guardrail waives --------------------------
#
# Three things pass that would once have asked: a fast-forward push to the main
# of a repo Claude started, the same in a repo that is its owner's alone, and a
# script the guardrail cannot read. The owner's yes to the last two (the owner,
# 2026-12-30) came with a condition: "we need an audit trail if things happen
# without me." classify() notes each waiver here; main() writes them down when
# the call then goes through on the guardrail's silence.
#
# A waiver records what the guardrail did not ask. Whether the command ran, and
# what it did, is in the session transcript under the same tool_use_id.
WAIVER_MARK = "guardrail-waived"
WAIVER_MAX = 8  # per tool call; a script that runs twenty scripts is one event
WAIVER_CONTEXT_MAX = 9000  # the harness cuts a hook's context at 10,000 characters
WAIVER_LOG_ENV = "CLAUDE_WAIVED_LOG"
WAIVER_STATE_ENV = "CLAUDE_CHECKPOINT_DIR"  # a contained session's one writable corner of ~/.claude
WAIVER_LOG_NAME = "waived.jsonl"
WAIVER_LOG_MAX = 20 * 1024 * 1024  # past this the file stops growing; nothing is ever dropped
WAIVED: list[dict[str, str]] = []
URL_LOGIN = re.compile(r"://[^/@\s]+@")


def waive(kind: str, subject: str, detail: str = "") -> None:
    """Note one ask that was not made. It decides nothing."""
    WAIVED.append({
        "kind": kind,
        "subject": URL_LOGIN.sub("://...@", " ".join(subject.split()))[:300],
        "detail": " ".join(detail.split())[:200],
    })
# The origin overlay is deliberately NOT in the repo it describes: a repo's own
# history already says who started it, and a marker committed into the tree
# would leak this setup's bookkeeping into every project.
ORIGIN_DB_ENV = "CLAUDE_REPO_ORIGINS"
ORIGIN_DB_DEFAULT = "~/.claude/repo-origins.json"


def _unknown_branch() -> str | None:
    return None


def _unknown_origin(_segment: str) -> str | None:
    """Default: origin unknown => human => the mainline gate stands."""
    return None


def _words(segment: str) -> list[str]:
    """The words of a segment as git gets them: the shell has removed quotes and backslashes.
    `'+main'` is `+main`. A segment with an open quote is split on spaces, as before."""
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _readings(segment: str) -> tuple[list[str], list[str]]:
    """A push, read twice: as the words git gets, and cut at blanks alone. The second was the only
    reading until 2027-01-01. Each new reading since then lost a case the old one caught
    (`-o -o main`, `"$(echo +HEAD:x)"`), so a push is free only when both readings say so."""
    return _words(segment), segment.split()


def push_repo_dir(segment: str, cwd: str) -> str | None:
    """The repo a `git … push` acts on: its -C directory, else the session cwd.
    None when the two readings disagree (`-C "/srv/app"`, `'-C' /srv/app`): no repo is sure."""
    found = []
    for tokens in _readings(segment):
        if "push" in tokens:
            tokens = tokens[: tokens.index("push")]
        found.append(next((tokens[i + 1] for i, t in enumerate(tokens[:-1]) if t == "-C"), cwd or "."))
    return found[0] if found[0] == found[1] else None


def push_rewrites(segment: str) -> bool:
    """True if this `git push` can do more than fast-forward: a force in any
    spelling (`-f`, `--force`, `--force-with-lease`, `+refspec`), a deletion
    (`-d`, `--delete`, `:branch`), `--mirror` or `--prune`. A plain push cannot
    rewrite the remote: the server refuses anything that is not a fast-forward.
    An option's value read as a refspec only errs toward True, toward asking."""
    return any(_rewrites(tokens) for tokens in _readings(segment))


def _rewrites(tokens: list[str]) -> bool:
    rest = tokens[tokens.index("push") + 1 :] if "push" in tokens else tokens
    for token in rest:
        if token.startswith("--"):
            if token.startswith(("--force", "--mirror", "--delete", "--prune")):
                return True
        elif token.startswith("-"):
            if "f" in token or "d" in token:
                return True
        elif token.startswith(("+", ":")):
            return True
    return False


def push_leased_only(segment: str) -> bool:
    """True if `--force-with-lease` is the only thing here that can rewrite."""
    for tokens in _readings(segment):
        kept = [t for t in tokens if not t.startswith(("--force-with-lease", "--force-if-includes"))]
        if len(kept) == len(tokens) or _rewrites(kept):
            return False
    return True


# `Bash(git push:*)` is an allow rule (2026-12-31), so no classifier and no
# prompt reads a `git push …` after this hook. These are the shapes a classifier
# used to stop, and that the mainline guard never looked at: a push that goes
# somewhere other than a remote of the repo, one that names the program the far
# end runs, and one that asks the server to merge by itself.
PUSH_VALUE_OPTS = ("-o", "--push-option", "--repo", "--receive-pack", "--exec")
PUSH_REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
PUSH_SERVER_MERGE = re.compile(r"merge_request\.(?:merge_when_pipeline_succeeds|auto_merge)")
# `$'…'` or `$"…"`. In `$$'x'` the `$$` is the shell's pid and the quote is a plain one.
PUSH_DOLLAR_QUOTE = re.compile(r"(?<!\$)(?:\$\$)*\$['\"]")


def _expands(word: str) -> bool:
    """`{a,b}` or `{1..3}`: the shell makes several words of this one.
    `${VAR}` and `@{u}` hold no comma and no `..` after the brace: each stays one word."""
    at = word.find("{")
    return at >= 0 and ("," in word[at:] or ".." in word[at:])


def _late(word: str) -> bool:
    """Decided at run time, so the text of its `$(…)` names no branch: push_targets_default
    judges such a word."""
    return "$(" in word or "`" in word


def push_odd_shape(segment: str) -> str | None:
    """Why this push asks whatever branch it lands on, or None.

    The destination is the first word after `push` that is not an option or an
    option's value; an option may follow it. A remote's name is letters, digits, `.`, `_` and `-`;
    anything else (a URL, a path, a quoted or expanded word) is not read as one.
    That errs toward asking."""
    tokens, plain = _readings(segment)
    old = _push_names(plain, segment) if "push" in plain else (None, [])
    words: list[str] = []
    if "push" in tokens:
        try:
            unread = bool(PUSH_DOLLAR_QUOTE.search(segment)) or not shlex.split(segment)
        except ValueError:
            unread = True
        if unread:
            return "its quoting is not read here (`$'…'`, or a quote left open)"
        odd, words = _push_names(tokens, segment)
        if odd:
            return odd
        rest = [t for t in tokens[tokens.index("push") + 1 :] if not _late(t)]  # options and values too
        early = [word for word in words if not _late(word)]
        if any(_expands(t) for t in rest) or any(c in word for word in early for c in "*?["):
            return "a word of it has a brace or a wildcard, so it may name other branches"
        if any(("<" in word or ">" in word) and not REDIRECT.match(word) for word in early):
            return "a redirect is attached to a word of it: put a space before `>`"
    if old[0]:
        return old[0]
    if any(names and not PUSH_REMOTE_NAME.match(names[0]) for names in (words, old[1])):
        return "its destination is a URL, a path or an expanded word, not a remote of this repo"
    return None


def _push_names(tokens: list[str], segment: str) -> tuple[str | None, list[str]]:
    """One reading of a push: why its options make it odd (or None), then its remote and refspecs."""
    at = tokens.index("push")
    if "-c" in tokens[:at]:
        return "it overrides git's configuration for this one push (`-c`)", []
    if PUSH_SERVER_MERGE.search(segment):
        return "it asks the server to merge the branch by itself", []
    words: list[str] = []
    skip = False
    for token in tokens[at + 1 :]:
        if skip:
            skip = False
            continue
        if token.startswith(("--receive-pack", "--exec")):
            return "it names the program the far end runs (`--receive-pack`)", words
        if token.startswith("--repo"):
            return "it names its destination with `--repo`, not as a remote of this repo", words
        if token in PUSH_VALUE_OPTS:
            skip = True
            continue
        if not token.startswith("-"):
            words.append(token)
    return None, words


PUSH_ODD_HINT = (
    "This push needs the owner's explicit ok: {reason}. Push to a remote the repo already has, by "
    "its name (`git remote -v` lists them), with no such option, and it is judged as an "
    "ordinary push. If this shape is what the task needs, stage the exact command in "
    "NEEDS-APPROVAL.md and go on with the work that does not depend on it."
)
PUSH_REWRITE_HINT = (
    "This push can delete or rewrite a branch on the remote, and that needs the owner's explicit "
    "ok. A plain push of new commits is free on any branch but main. To drop a remote branch, "
    "or to replace one after a rebase, stage the exact command in NEEDS-APPROVAL.md; "
    "meanwhile push the new work under a new branch name, which is free."
)


def push_targets_default(segment: str, branch_of: BranchFn) -> bool:
    """True if this `git push` segment lands on main/master.

    Explicit refspecs are read from the command; a bare push (or a HEAD
    refspec) is resolved via branch_of(). Unknown branch => True — when we
    can't tell, the push might be the mainline, so we ask. A redirect and an
    option's value (`-o ci.skip`) are no refspec. Until 2027-01-01 each was
    read as one: `git push origin 2>&1` and `git push -o ci.skip origin` on
    main looked like a push of some other branch, and passed. That reading
    still runs beside this one (see _readings), and either can say True.
    """
    tokens, plain = _readings(segment)
    if "push" not in tokens or "push" not in plain:
        return True  # regex matched but shape is odd — err toward asking
    rest = _split_redirects(tokens[tokens.index("push") + 1 :])[0]
    named = [t for i, t in enumerate(rest) if i == 0 or rest[i - 1] not in PUSH_VALUE_OPTS]
    return _lands_on_default(named, branch_of) or _lands_on_default(plain[plain.index("push") + 1 :], branch_of)


def _lands_on_default(rest: list[str], branch_of: BranchFn) -> bool:
    if any(t in {"--all", "--branches", "--mirror"} for t in rest):
        return True
    refspecs = [t for t in rest if not t.startswith("-")][1:]  # first positional is the remote
    if not refspecs:
        branch = branch_of()  # bare push: the current branch is the target
        return branch is None or branch in DEFAULT_BRANCHES
    for spec in refspecs:
        dst = spec.rsplit(":", 1)[-1].lstrip("+")
        # str.removeprefix() is 3.9+; this runs on 3.8. Failing here raised
        # AttributeError, which main()'s fail-open swallowed — so an explicit
        # `git push origin refs/heads/main` was silently ALLOWED.
        if dst.startswith(PUSH_REF_PREFIX):
            dst = dst[len(PUSH_REF_PREFIX) :]
        if "$" in dst or "`" in dst:
            # `git push origin "$BRANCH"`: the target is decided at run time,
            # the usual shape inside a script. It could be main, so ask.
            return True
        if dst in ("HEAD", "@"):  # `@` alone is git's short name for HEAD
            branch = branch_of()
            if branch is None or branch in DEFAULT_BRANCHES:
                return True
        elif dst in DEFAULT_BRANCHES:
            return True
    return False


def _heredoc_starts(line: str) -> list[tuple[bool, str]]:
    """Every heredoc opened on this line, in order: (strip_tabs, delimiter).

    Operators inside single or double quotes are text, not redirections
    (`echo "see <<EOF"` opens nothing). A `<<<` here-string opens nothing either.
    """
    starts: list[tuple[bool, str]] = []
    quote = ""
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if line.startswith("<<", i):
            if line.startswith("<<<", i):
                i += 3
                continue
            match = HEREDOC.match(line, i)
            if match:
                word = match.group(2) or match.group(3) or match.group(4)
                starts.append((match.group(1) == "-", word))
                i = match.end()
                continue
        i += 1
    return starts


HEREDOC_OP = re.compile(r"(?<!<)<<(?!<)")
# `2>&1`, `>&2`, `<&-`: a redirect with no file. Its `&` ends no command.
AMP_DUP = re.compile(r"\d{0,3}[<>]&(?:\d{1,3}|-)(?![^\s;&|<>])")


def _no_amp_redirects(text: str) -> str:
    """The same line with no `&` inside a redirect, so a split at `&` cuts commands only.
    `&>log` and `>&log` become ` >log`: the file stays a redirect's target, and the blank
    keeps the word before it whole (`bash&>log`)."""
    text = AMP_DUP.sub(" ", text).replace("|&", "|")
    return text.replace("&>", " >").replace(">&", " >").replace("<&", " <")
HEREDOC_WORD = r"-?\s*(?:'[^']+'|\"[^\"]+\"|\\?[^\s;&|<>()]+)"
PIPED_ON = re.compile(HEREDOC_WORD + r"[^|;&\n]*\|(?!\|)([^|;&\n]*)")
COMPOUND_END = {"done", "fi", "esac", "}", ")"}


def _shell_in(segment: str) -> bool:
    """A shell is one of the words of this segment. Grouping marks do not hide it: `(bash)`."""
    words = WRAPPER.sub("", segment.strip().lstrip("({ ")).split()
    if words and words[0] in {".", "source"}:
        return True  # `. /dev/stdin <<EOF`: the shell itself reads the body
    return any(word.strip("(){}").rsplit("/", 1)[-1] in SHELLS for word in words)


def _feeds_a_shell(line: str, clean: Callable[[str], str] = str) -> bool:
    """True when a heredoc on this line is read by a shell, so its body runs.
    `clean` rewrites the text on each side of the operator before it is read.

    `bash <<EOF`, `ssh host bash -s <<'EOF'`, `docker exec -i c sh <<EOF`: the
    body is commands, and the rules apply to each of its lines as to any other
    segment. `sudo`, `env` and friends in front do not change what reads the body.

    The reader is the command the operator is attached to: the last one before
    it. An earlier command on the line is not the reader, so
    `bash test.sh && git commit -F - <<'EOF'` is a commit message, as it is
    without the `bash test.sh &&` (until 2026-12-31 any shell earlier on the
    line made the message commands: false asks, and false audit records).
    Three cases still look wider, toward judging the body:
      - the operator closes a compound command (`done <<EOF`, `} <<EOF`,
        `(…) <<EOF`): any shell inside it may be the reader;
      - the body goes down a pipe to a shell (`cat <<EOF | ssh host bash -s`);
      - several heredocs on one line: one that feeds a shell is enough.
    Not read here, and open since before this change: a shell inside `$(…)` or
    `<(…)` that reads a heredoc opened inside it (`x=$(bash <<EOF …)`), and a
    body fed to `while read l; do eval "$l"; done`. _segments skips those bodies.
    """
    for op in HEREDOC_OP.finditer(line):
        head, tail = clean(line[: op.start()]), clean(line[op.end():])
        segments = SEGMENT.split(head)
        last = WRAPPER.sub("", segments[-1].strip()).split()
        compound = (not last or last[0] in COMPOUND_END or last[0].startswith(("}", ")", "("))
                    or last[-1].endswith((")", "}")))
        if _shell_in(segments[-1]) or (compound and any(_shell_in(s) for s in segments)):
            return True
        piped = PIPED_ON.match(tail)
        if piped and _shell_in(piped.group(1)):
            return True
    return False


def _heredoc_reader(line: str, again: bool = True) -> str:
    """Who reads the heredoc this line opens: "shell", "python" or "" (data).

    The line is read as written first, and a reader found there stands: until 2027-01-01 that
    was the only reading. With `again`, a line that reads as data is read once more with no `&`
    inside a redirect (`bash -s 2>&1 <<EOF`)."""
    before = line.split("<<", 1)[0]
    for clean in (str, _no_amp_redirects)[: 1 + again]:
        if _feeds_a_shell(line, clean):
            return "shell"
        if _python_reads(clean(before)):
            return "python"
    return ""


def _python_reads(before: str) -> bool:
    """The command that ends this text is python, with no program of its own to run."""
    words = _unwrap(_split_redirects(_tokens(SEGMENT.split(before)[-1]))[0])
    if not words or not PYTHON_WORD.match(words[0].rsplit("/", 1)[-1]):
        return False
    for word in words[1:]:
        if word in {"-c", "-m"}:
            return False  # the code is the argument; the body is that code's stdin
        if word == "-" or not word.startswith("-"):
            return word == "-"
    return True  # `python3 <<EOF`: no file, so the body is the program


# A kept body joins the lines after it: one apostrophe in it opens a quote over all of them, and
# no rule reads a quoted command. So _Scan.text judges three readings and the strongest answer
# stands: (again, inner) = the reading of today, the only reading until 2027-01-01, and no shell
# body at all (the lines after the closing word run, whoever reads the body).
HEREDOC_READINGS = ((True, True), (False, True), (True, False))


def _command_lines(
    command: str, again: bool = True, inner: bool = True
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """The lines of a command or a script that run, with their line numbers.

    Returns (lines, python_bodies). The engine judges every line as a command.
    A heredoc body is not one: `cat > notes.md <<'EOF'` followed by a line that
    begins with `at` is prose, and this used to ask about the `at` scheduler
    (three paddock milestones stopped on it, 2026-10). So the body of a heredoc
    is dropped, and the closing delimiter with it; the line that opens it stays,
    so the command itself is still judged. A body a shell reads (`bash <<EOF`,
    `ssh host bash -s <<EOF`) stays: those lines ARE commands, and `rm -rf /`
    inside one is still denied. A body Python reads (`python3 - <<'PY'`) is
    returned apart, as (first line number, source), for the Python reader.

    An unterminated heredoc runs to the end of the command. Several heredocs on
    one line take their bodies in order, as the shell does. `<<-` lets the
    closing word carry leading tabs.
    """
    kept: list[tuple[int, str]] = []
    bodies: list[tuple[int, str]] = []
    pending: list[tuple[bool, str]] = []  # bodies still to read, in order
    reader = ""
    body: list[str] = []
    body_start = 0
    for number, line in enumerate(command.split("\n"), 1):
        if pending:
            strip_tabs, word = pending[0]
            closer = line.lstrip("\t") if strip_tabs else line
            if closer == word:
                pending.pop(0)
                if reader == "python" and body:
                    bodies.append((body_start, "\n".join(body)))
                body = []
            elif reader == "shell":
                kept.append((number, line))
            elif reader == "python":
                if not body:
                    body_start = number
                body.append(line)
            continue
        kept.append((number, line))
        pending = _heredoc_starts(line)
        reader = _heredoc_reader(line, again) if pending else ""
        if reader == "shell" and not inner:
            reader = ""
    if reader == "python" and body:
        bodies.append((body_start, "\n".join(body)))

    return kept, bodies


def strip_heredocs(command: str) -> str:
    """The command with each heredoc body removed, unless a shell reads it."""
    return "\n".join(line for _, line in _command_lines(command)[0])


# The contexts whose body runs as commands, and those a `)` closes.
RUNS = {"$(", "`", "<(", ">("}
OPENS = {"$(", "<(", ">(", "("}


def _segments(lines: list[tuple[int, str]]) -> list[tuple[int, str, bool, list[str], str]]:
    """(line number, segment, read from a pipe?, command substitutions, the
    separator after it) for every command segment.

    Splits on ; & | and newline the way the shell does: not inside quotes, not
    inside `$(…)` or backticks, not inside a comment. So `python3 -c "…"` over
    five lines is one command, `echo "a; b"` is one, `ROOT="$(cd "$(dirname
    "$0")/.." && pwd)"` is one, and a script's `# then git push; done` is prose.
    The text of each outermost `$(…)`, backtick and process substitution
    (`<(…)`, `>(…)`) comes back too: those are commands, and the caller judges
    them. The separator (`;;`, `|`, `&&`, a newline…) tells a case arm's end
    and a pattern's `|` apart from the rest. A heredoc inside `$(…)` is skipped as
    the shell skips it, so an apostrophe in a commit message opens no quote. A
    backslash before a newline joins two lines; the segment keeps the first
    line's number. `2>&1` and `&>` are redirections, not separators. A quote
    left open runs to the end, as the shell reads it.
    """
    import bisect

    text = "\n".join(line for _, line in lines)
    starts: list[int] = []  # offset where each kept line begins
    offset = 0
    for _, line in lines:
        starts.append(offset)
        offset += len(line) + 1
    numbers = [number for number, _ in lines]

    out: list[tuple[int, str, bool, list[str], str]] = []
    buf: list[str] = []
    subs: list[str] = []
    begin = -1  # offset of the segment's first non-space character
    piped = False
    stack: list[tuple[str, int]] = []  # open contexts: ' " $( ( ` and where each began
    pending: list[tuple[bool, str]] = []  # heredocs opened inside $(…), bodies to skip
    i, n = 0, len(text)

    def close(sep: str) -> None:
        nonlocal buf, subs, begin, piped
        if begin >= 0 and "".join(buf).strip():
            number = numbers[bisect.bisect_right(starts, begin) - 1]
            out.append((number, "".join(buf), piped, subs, sep))
        elif out:  # an empty segment (`a)\n  ;;`): its separator ends the last one
            last = out[-1]
            out[-1] = (last[0], last[1], last[2], last[3], last[4] + sep)
        buf, subs, begin = [], [], -1
        piped = sep.replace("\n", "") in {"|", "|&"}

    def pop(at: int) -> None:
        kind, opened = stack.pop()
        if kind in RUNS and not any(k in RUNS for k, _ in stack):
            subs.append(text[opened:at])

    while i < n:
        ch = text[i]
        top = stack[-1][0] if stack else ""
        if begin < 0 and not ch.isspace():
            begin = i
        if top == "'":
            if ch == "'":
                stack.pop()
            buf.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(" " if text[i + 1] == "\n" else text[i : i + 2])
            i += 2
            continue
        if top == "`" and ch == "`":
            pop(i)
            buf.append(ch)
            i += 1
            continue
        if text.startswith(("$(", "${"), i) or (
            top != '"' and text.startswith(("<(", ">("), i)
        ):
            stack.append((text[i : i + 2], i + 2))
            buf.append(text[i : i + 2])
            i += 2
            continue
        if top == '"':
            if ch == '"':
                stack.pop()
            elif ch == "`":
                stack.append(("`", i + 1))
            buf.append(ch)
            i += 1
            continue
        # Code: the top level, or inside $( <( >( ( or `.
        if ch in "'\"":
            stack.append((ch, i))
        elif ch == "`":
            stack.append(("`", i + 1))
        elif ch == "(" and (top in OPENS or text[i - 1 : i] == "="):
            stack.append(("(", i))  # nested parens, or an array: `a=(x y)`
        elif ch == ")" and top in OPENS:
            pop(i)
        elif ch == "}" and top == "${":
            stack.pop()
        elif ch == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        elif stack and text.startswith("<<", i) and not text.startswith("<<<", i):
            match = HEREDOC.match(text, i)
            if match:
                pending.append((match.group(1) == "-", match.group(2) or match.group(3) or match.group(4)))
                buf.append(text[i : match.end()])
                i = match.end()
                continue
        elif ch == "\n" and pending:
            # Skip the bodies of heredocs opened on this line, if they are here
            # (at the top level _command_lines has already removed them).
            j = i + 1
            for strip_tabs, word in pending:
                k = j
                while k <= n:
                    end = text.find("\n", k)
                    end = n if end < 0 else end
                    line = text[k:end]
                    if (line.lstrip("\t") if strip_tabs else line) == word:
                        j = end
                        break
                    if end >= n:
                        break
                    k = end + 1
            pending = []
            if j > i + 1:
                buf.append(" ")
                i = j
                continue
        elif ch == "&" and (text[i - 1 : i] == ">" or text[i + 1 : i + 2] == ">"):
            pass  # `2>&1`, `&>file`: a redirection
        elif ch in ";&|\n" and not stack:
            j = i
            while j < n and text[j] in ";&|\n":
                j += 1
            close(text[i:j])
            i = j
            continue
        buf.append(ch)
        i += 1
    close("")
    return out


def _word_end(text: str, i: int) -> int:
    """Where the shell word starting at i ends: the first blank outside quotes,
    `$(…)`, `${…}`, backticks and `<(…)`. -1 if a quote or a `$(` never closes."""
    stack: list[str] = []
    n = len(text)
    while i < n:
        ch = text[i]
        top = stack[-1] if stack else ""
        if top == "'":
            if ch == "'":
                stack.pop()
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if top == "`" and ch == "`":
            stack.pop()
            i += 1
            continue
        if text.startswith(("$(", "${"), i) or (
            top != '"' and text.startswith(("<(", ">("), i)
        ):
            stack.append(text[i : i + 2])
            i += 2
            continue
        if top == '"':
            if ch == '"':
                stack.pop()
            elif ch == "`":
                stack.append("`")
            i += 1
            continue
        if ch in "'\"`":
            stack.append(ch)
        elif ch == "(" and stack:
            stack.append("(")
        elif ch == ")" and top in OPENS:
            stack.pop()
        elif ch == "}" and top == "${":
            stack.pop()
        elif ch.isspace() and not stack:
            return i
        i += 1
    return -1 if stack else n


def _strip_assignments(text: str) -> str:
    """`X=1 Y="a b" Z=$(f x) cmd` -> `cmd`. A value is a whole shell word, so a
    blank inside its quotes or its `$(…)` does not end it (WRAPPER's `\\S+`
    used to, and `x=$(bash f)` left `f)` behind). An assignment with nothing
    after it stays: _assigned records it."""
    while True:
        match = ASSIGN.match(text)
        if not match:
            return text
        end = _word_end(text, match.end())
        if end < 0 or not text[end:].strip():
            return text
        text = text[end:].lstrip()


def _bare(segment: str) -> str:
    """The segment with assignments, wrappers (sudo, env, time…) and shell
    keywords (if, then, do, `{`, `(`, a function header) stripped, so `^` in a
    rule anchors to the command that runs: `if git push origin main; then` is a
    push. A case pattern is not stripped here: only _case_arm knows one."""
    text = segment.strip()
    while True:
        stripped = KEYWORDS.sub("", WRAPPER.sub("", _strip_assignments(text))).strip()
        if stripped == text:
            return text
        text = stripped


def _pattern_end(text: str) -> int | None:
    """Where a case pattern at the start of text ends (just past its `)`), or
    None if text does not start with one. A pattern holds words, globs, quoted
    text and `$NAME` / `${NAME}`; never a `$(…)`, a backtick or `<(…)`, so a
    substitution cannot pass as a pattern and go unjudged. `a|b)` arrives as `a`
    and `b)`: _segments splits on the `|`."""
    i, n = 0, len(text)
    if text.startswith("("):
        i = len(text) - len(text[1:].lstrip())
    start = i
    while i < n:
        ch = text[i]
        if ch == ")":
            return i + 1 if i > start else None
        if ch.isspace():
            rest = text[i:].lstrip()
            return n - len(rest) + 1 if rest.startswith(")") and i > start else None
        if ch == "\\":
            i += 2
        elif ch == "'":
            close = text.find("'", i + 1)
            if close < 0:
                return None
            i = close + 1
        elif ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == "\\":
                    j += 1
                elif text.startswith("$(", j) or text[j] == "`":
                    return None
                elif text.startswith("${", j):
                    close = text.find("}", j)
                    if close < 0 or not PARAM.fullmatch(text[j : close + 1]):
                        return None
                    j = close
                j += 1
            if j >= n:
                return None
            i = j + 1
        elif ch == "$":
            param = PARAM.match(text, i)
            if not param:
                return None
            i = param.end()
        elif ch in "`(;&<>|":
            return None
        else:
            i += 1
    return None


# `$NAME`, `${NAME}`, `$1`, `$@`: a parameter, never a substitution.
PARAM = re.compile(r"\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*\}|[0-9@*#?!$-])")
CASE_HEAD = re.compile(r"case\s+")
CASE_IN = re.compile(r"\s+in(?=\s|$)")
ESAC = re.compile(r"esac(?=[\s;)]|$)")


def _case_arm(segment: str, sep: str, state: list[int]) -> str | None:
    """The segment without its case syntax, read structurally.

    state is [depth of open `case … in`, 1 if the next segment starts an arm].
    `case WORD in` opens a block and `esac` closes it; inside one, an arm
    starts after `in` or `;;` / `;&` / `;;&`, and only there is `pattern)`
    stripped. A pattern alternative (`a` in `a|b)`) is None: it runs nothing.
    Outside a block nothing is a pattern, so `f)` is never mistaken for one.
    """
    text = segment.strip()
    while True:
        before = text
        text = KEYWORDS.sub("", text).strip()
        if state[0] and state[1]:
            end = _pattern_end(text)
            if end is not None:
                text = text[end:].strip()
                state[1] = 0
            elif sep.strip(" \t") == "|" and _pattern_end(text + ")") == len(text) + 1:
                return None  # `a` of `a|b)`: the next segment carries the rest
        head = CASE_HEAD.match(text)
        if head:
            end = _word_end(text, head.end())
            tail = CASE_IN.match(text, end) if end >= 0 else None
            if tail:
                state[0] += 1
                state[1] = 1
                text = text[tail.end() :].strip()
        if state[0] and ESAC.match(text):
            state[0] -= 1
            state[1] = 0
            text = text[4:].strip()
        if text == before:
            break
    if state[0] and any(arm in sep for arm in (";;", ";&")):
        state[1] = 1
    return text


def load_rules() -> dict[str, list[Rule]]:
    # Sibling module, stdlib import — no parser, no dependency, nothing to install.
    # This import cannot fail for a reason the user can't see, which is the point.
    from guardrail_rules import RULES

    return RULES


def _first_hit(
    rules: list[Rule],
    text: str,
    branch_of: BranchFn = _unknown_branch,
    origin_of: OriginFn = _unknown_origin,
) -> tuple[str, str, str | None] | None:
    for rule in rules:
        if not all(re.search(pattern, text) for pattern in rule["all"]):
            continue
        if rule.get("guard") == "default-branch-push":
            odd = push_odd_shape(text)
            if odd:
                return "ask", "this push is not an ordinary one: " + odd, PUSH_ODD_HINT.format(reason=odd)
            if not push_targets_default(text, branch_of):
                # Off the mainline. A push of new commits is free, and since the
                # allow rule it is this hook alone that sees it: it leaves a
                # record. One that can delete or rewrite a remote branch asks,
                # except a leased force in a repo with nobody else's commits in
                # it (the rebase-and-push of one's own branch).
                if not push_rewrites(text):
                    waive("push:branch", text, "new commits to a branch that is not main")
                    continue
                if push_leased_only(text) and origin_of(text) in ("claude", "solo"):
                    waive("push:rewrite", text, "a leased force on a branch; no other person's commits in the repo")
                    continue
                return "ask", "this push can delete or rewrite a branch on the remote", PUSH_REWRITE_HINT
            # The gate protects ANOTHER person's mainline. A repo Claude started
            # has none. A repo whose every commit is its owner's or Claude's has
            # none either. Both only as long as the push only fast-forwards (the owner,
            # 2026-12-30: 49 of 49 such asks were approved). Anything we can't
            # classify reads as human — see _repo_origin.
            origin = origin_of(text)
            if origin == "claude" and not push_rewrites(text):
                waive("push-main:claude", text, "the repo was started by Claude")
                continue
            if origin == "solo" and not push_rewrites(text):
                waive("push-main:solo", text, "every commit is the owner's or Claude's")
                continue
        return rule["action"], rule["why"], rule.get("hint")
    return None


# --- scripts: the commands inside a file a Bash command runs ------------------
#
# `bash steps.sh` is one harmless segment; steps.sh may hold `git push origin
# main`. So a segment that runs a file makes the guardrail read that file and
# judge each of its segments by the same rules, as if typed (decision 8 of
# A decision brief of 2026-11-16 in another project: a script holds
# reversible project steps only; anything gated is its own call).
#
# What this cannot see, and never claimed to: a command a script runs by a name
# on PATH that is itself a script, the targets of `make` or `npm run`, and a file
# changed between this check and the run. It is a net for accidents.
#
# A file the guardrail cannot read — missing, unreadable, over SCRIPT_MAX_BYTES,
# a path decided at run time, an interpreter it does not know, nested deeper
# than SCRIPT_DEPTH, or rewritten earlier in the same command — asks or passes
# as UNREADABLE in guardrail_rules.py says for that kind; a kind the table does
# not name asks. From 2026-11-16 to 2026-12-30 every kind asked, and the asks
# were approved 133 times and caught nothing, so the table now passes the kinds
# that are about a FILE and keeps the ask for a program piped into a shell.
# Passing is not the fail-open case (that covers the guardrail's own bugs): it
# is a decision that the guardrail judges what it can read and has no opinion
# on the rest. A missing file behind its own test (`[ -s "$F" ] && . "$F"`,
# `if [ -f F ]; then`) runs nothing, because the test fails; see _file_test.
#
# What a command runs hides in more places than its first word: `$(…)`,
# backticks and `<(…)` / `>(…)` (judged whatever surrounds them, an assignment
# included), `eval` and `bash -c` (judged as typed), and a case arm (its pattern
# is read structurally, inside `case … in … esac` only; see _case_arm).
#
# Inside a shell file it reads, `$0` and `${BASH_SOURCE[0]}` are that file's
# path as given (see _Scan.run), and _expand computes dirname, basename,
# realpath, readlink -f and `cd X && pwd` of a known path. A value it still
# cannot know leaves a `$` in the path, and that path asks.

SCRIPT_MAX_BYTES = 256 * 1024
# 1 = the file a typed command runs; 2 = one file that file runs; and so on. Deeper asks.
# Four covers a repo gate: a typed `bash scripts/gate.sh` runs check.sh, which runs a
# tool script, which may start one more (suite's gate, 2026-11-18). Each level is still read.
SCRIPT_DEPTH = 4
SEPARATOR = re.compile(r"([;&|\n]+)")
# Shell syntax before a command: keywords, `{`, `(`, a function header
# `name() {`. A case pattern is read structurally, by _case_arm.
KEYWORDS = re.compile(
    r"^(?:\s*(?:(?:if|then|else|elif|do|while|until|!)\s+|[{(]\s*"
    r"|[A-Za-z_][\w-]*\s*\(\s*\)\s*\{?\s*))*"
)
SHELL_RUNNERS = {"bash", "sh", "zsh", "dash", "ksh"}
# Run by absolute path from here, a file is an installed program, not a step an
# agent wrote: writing there takes root, and `/usr/bin/x` is `x` on PATH.
SYSTEM_DIRS = (
    "/usr/", "/bin/", "/sbin/", "/lib/", "/opt/homebrew/", "/System/", "/Library/",
    "/Applications/", "/snap/", "/nix/",
)
PYTHON_WORD = re.compile(r"^python(?:3(?:\.\d+)?)?$")
# `X=1`, `X+=1`, `a[2]=x`, `args+=(…)`: an assignment, not a command.
ASSIGN = re.compile(r"^[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
# A redirection token: `>f`, `> f`, `2>>f`, `&>f`, `<f`, `2>&1` (a dup: no file).
REDIRECT = re.compile(r"^(?:\d+|&)?(>>|>\||>|<)(&\d*-?)?(.*)$")
# Wrappers that run the rest of the line, and their options that take a value.
WRAPPERS: dict[str, set[str]] = {
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-T"},
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
    "time": {"-f", "-o", "--format", "--output"},
    "nohup": set(),
    "command": set(),
    "exec": {"-a"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e"},
}
UV_RUN_VALUES = {
    "--project", "--directory", "--with", "--with-requirements", "--python", "-p",
    "--package", "--extra", "--group", "--only-group", "--env-file", "--index",
}
# `$(dirname "$0")`, `${BASH_SOURCE%/*}` and friends: the script's own folder,
# for text that is not a shell file's own (a Python program's commands). A
# shell file knows `$0` itself (SELF_REF). Inside `$(…)` the quotes stay, so
# they are optional here.
_SELF = r"(?:\$0|\$\{0\}|\$BASH_SOURCE|\$\{BASH_SOURCE(?:\[0\])?(?::-\$0)?\})"
SCRIPT_DIR = re.compile(
    r"\$\(\s*dirname\s+(?:--\s+)?\"?" + _SELF + r"\"?\s*\)|\$\{(?:0|BASH_SOURCE(?:\[0\])?)%/\*\}"
)
CD_PWD = re.compile(r"\$\(\s*cd\s+(?:--\s+)?(\"[^\"]*\"|[^\s;&()\"]+)\s*(?:&&|;)\s*pwd(?:\s+-[PL])?\s*\)")
# Inside a shell file the guardrail reads, `$0` and `${BASH_SOURCE[0]}` are
# known (see _Scan.run): `$0`, `${0}`, `${BASH_SOURCE[0]}` (with a `:-$0`
# default), and `${0%/*}` / `${BASH_SOURCE%/*}` (the folder). `$BASH_SOURCE`
# and `${BASH_SOURCE:-$0}` are ordinary names to VARIABLE.
SELF_REF = re.compile(
    r"\$\{(0|BASH_SOURCE(?:\[0\])?)(?::?-(?:\$0|\$\{0\}))?(%/\*)?\}|\$\{0\}|\$0"
)
# `$(dirname P)`, `$(basename P)`, `$(realpath P)`, `$(readlink -f P)` of one
# word already expanded: no `$`, backtick, glob or backslash left in it.
PATH_FN = re.compile(
    r"\$\(\s*(dirname|basename|realpath|readlink\s+-f)\s+(?:--\s+)?"
    r"(\"[^\"$`\\*?\[]*\"|[^\s;&|()<>\"'$`\\*?\[]+)\s*\)"
)
# `$X`, `${X}`, and `${X:-default}` / `${X-default}` (the default when the
# script never set X: the guardrail cannot see the caller's environment).
VARIABLE = re.compile(r"\$\{([A-Za-z_]\w*)(?::?-([^{}]*))?\}|\$([A-Za-z_]\w*)")
# Commands that do not change a file named in their arguments. Anything else
# that names the script before running it may have rewritten it.
LEAVES_FILES = {
    "cat", "ls", "head", "tail", "wc", "stat", "file", "test", "[", "[[", "chmod", "echo",
    "printf", "grep", "rg", "diff", "cd", "pushd", "popd", "shellcheck", "true",
    "less", "which", "type", "source", ".",
} | SHELL_RUNNERS
SCRIPT_RULE = (
    "A script holds reversible project steps only: run that step as its own call, "
    "so its gate fires on it alone."
)

Hit = Tuple[str, str, Optional[str], bool]  # action, why, hint, located?
ReadFn = Callable[[str], bytes]


def _cannot_read_any(path: str) -> bytes:
    """Default reader for classify(): nothing is readable, so a script asks."""
    raise OSError(2, "the guardrail was given no file reader")


def _read_head(path: str) -> bytes:
    """The real reader: at most one byte past the limit, so size is known."""
    with open(path, "rb") as fh:
        return fh.read(SCRIPT_MAX_BYTES + 1)


def _tokens(segment: str) -> list[str]:
    """The words of one segment, as the shell splits them: on blanks outside
    quotes and outside `$(…)`/backticks, with top-level quotes and backslashes
    removed, and a `$(…)` kept whole and verbatim (`root=$(cd "$(dirname
    "$0")/.." && pwd)` is one word). A `#` that starts a word ends the line."""
    words: list[str] = []
    buf: list[str] = []
    started = False  # a word has begun, even an empty quoted one
    stack: list[str] = []
    i, n = 0, len(segment)
    while i < n:
        ch = segment[i]
        top = stack[-1] if stack else ""
        if top == "'":
            if ch == "'":
                stack.pop()
            if ch != "'" or stack:
                buf.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            nxt = segment[i + 1]
            if not stack or (stack == ['"'] and nxt in '$`"\\\n'):
                buf.append(nxt)
            else:
                buf.append(segment[i : i + 2])
            started = True
            i += 2
            continue
        if top == "`" and ch == "`":
            stack.pop()
            buf.append(ch)
            i += 1
            continue
        if segment.startswith(("$(", "${"), i) or (
            top != '"' and segment.startswith(("<(", ">("), i)
        ):
            stack.append(segment[i : i + 2])
            buf.append(segment[i : i + 2])
            started = True
            i += 2
            continue
        if top == '"':
            if ch == '"':
                stack.pop()
                if stack:
                    buf.append(ch)
            else:
                if ch == "`":
                    stack.append("`")
                buf.append(ch)
            i += 1
            continue
        if ch in "'\"":
            if stack:
                buf.append(ch)
            stack.append(ch)
            started = True
        elif ch == "`":
            stack.append("`")
            buf.append(ch)
            started = True
        elif ch == "(" and (top in OPENS or segment[i - 1 : i] == "="):
            stack.append("(")
            buf.append(ch)
        elif ch == ")" and top in OPENS:
            stack.pop()
            buf.append(ch)
        elif ch == "}" and top == "${":
            stack.pop()
            buf.append(ch)
        elif ch.isspace() and not stack:
            if started:
                words.append("".join(buf))
            buf, started = [], False
        elif ch == "#" and not stack and not started:
            break
        else:
            buf.append(ch)
            started = True
        i += 1
    if started:
        words.append("".join(buf))
    return words


def _split_redirects(tokens: list[str]) -> tuple[list[str], str | None, list[str]]:
    """(words, the file stdin reads, the files output goes to)."""
    words: list[str] = []
    stdin: str | None = None
    outputs: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token in {"<<", "<<-", "<<<"}:
            i += 2
            continue
        if token.startswith("<<"):
            i += 1
            continue
        if token.startswith(("<(", ">(")):
            words.append(token)  # a process substitution: a path decided at run time
            i += 1
            continue
        match = REDIRECT.match(token)
        if match:
            op, dup, rest = match.groups()
            if dup:
                i += 1
                continue
            target = rest or (tokens[i + 1] if i + 1 < len(tokens) else "")
            i += 1 if rest else 2
            if op == "<":
                stdin = target
            else:
                outputs.append(target)
            continue
        words.append(token)
        i += 1
    return words, stdin, outputs


def _unwrap(words: list[str]) -> list[str]:
    """The words after wrappers that run the rest: `env -i X=1`, `sudo -u u`,
    `timeout 60`, `nice -n 5`, `uv run --project p` (and `uv run f.py` is
    `python f.py`)."""
    while words:
        while words and ASSIGN.match(words[0]):
            words = words[1:]
        if not words:
            break
        name = words[0].rsplit("/", 1)[-1]
        if name == "uv" and len(words) > 1 and words[1] == "run":
            i = 2
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in UV_RUN_VALUES else 1
            words = words[i:]
            if words and words[0].endswith(".py"):
                words = ["python"] + words
            continue
        if name not in WRAPPERS:
            break
        takes_value = WRAPPERS[name]
        i = 1
        while i < len(words) and words[i].startswith("-"):
            if words[i] == "--":
                i += 1
                break
            i += 2 if words[i] in takes_value else 1
        if name == "env":
            while i < len(words) and ASSIGN.match(words[i]):
                i += 1
        if name == "timeout" and i < len(words):
            i += 1  # the duration
        words = words[i:]
    return words


def _runs_a_file(words: list[str], stdin: str | None, piped: bool) -> tuple[str, str] | None:
    """What this command runs that the guardrail must read, as (kind, arg).

    kind: "shell" / "python" (arg is a path), "exec" (a path run directly; its
    first line says what it is), "shell-c" / "python-c" (arg is the code),
    "pipe-shell" / "pipe-python" (it reads its program from a pipe).
    """
    if not words:
        return None
    first = words[0]
    name = first.rsplit("/", 1)[-1]
    if first in {"source", "."}:
        return ("shell", words[1]) if len(words) > 1 else None
    if first == "eval":
        # eval joins its words and runs them, like `bash -c`
        return ("shell-c", " ".join(words[1:])) if len(words) > 1 else None
    if PYTHON_WORD.match(name):
        i = 1
        while i < len(words):
            word = words[i]
            if word == "-":
                break
            if not word.startswith("-"):
                return "python", word
            if word == "-c":
                return "python-c", words[i + 1] if i + 1 < len(words) else ""
            if word == "-m":
                return None  # a module by name: no file to read
            i += 2 if word in {"-W", "-X", "--check-hash-based-pycs"} else 1
        if stdin:
            return "python", stdin
        return ("pipe-python", "") if piped else None
    if name in SHELL_RUNNERS:
        i = 1
        reads_stdin = False
        while i < len(words):
            word = words[i]
            if word == "--":
                i += 1
                break
            if word in {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}:
                i += 2
                continue
            if word.startswith("--"):
                i += 1
                continue
            if word[:1] in {"-", "+"} and len(word) > 1:
                if word[0] == "-" and "c" in word[1:]:
                    return "shell-c", words[i + 1] if i + 1 < len(words) else ""
                if word[0] == "-" and "n" in word[1:]:
                    return None  # `bash -n f`: a syntax check, runs nothing
                reads_stdin = reads_stdin or "s" in word[1:]
                i += 1
                continue
            break
        if i < len(words) and not reads_stdin:
            return "shell", words[i]
        if stdin:
            return "shell", stdin
        return ("pipe-shell", "") if piped else None
    if first.startswith(("$(", "`", "((")):
        return None  # arithmetic or a substitution as the command: judged as subs
    if "/" in first:
        if first.startswith(SYSTEM_DIRS):
            return None  # an installed program, like anything on PATH
        return "exec", first
    return None


def _expand(expr: str, cwd: str | None, script: str | None, names: dict[str, str]) -> str:
    """Expand what can be known before the script runs: `$0` and
    `${BASH_SOURCE[0]}` (in a shell file, from names; else the old folder-only
    reading of `$(dirname "$0")`), `~`, `$HOME`, `$PWD`, `$(pwd)`, names the
    script set earlier to a known value, and `$(cd DIR && pwd)`, `$(dirname P)`,
    `$(basename P)`, `$(realpath P)` and `$(readlink -f P)` of a known P."""
    import os

    text = expr
    selves = "0" in names or "BASH_SOURCE" in names
    if script and not selves:
        # Not a shell file's own text (a Python program's commands): the folder
        # of the file they came from, as before.
        folder = os.path.dirname(script)
        text = SCRIPT_DIR.sub(lambda _m: folder, text)
    if selves:

        def self_ref(m: Any) -> str:
            which = m.group(1) or "0"
            value = names.get("0" if which == "0" else "BASH_SOURCE")
            if value is None:
                return str(m.group(0))
            if m.group(2):  # `${0%/*}`: drop the last `/part`, as the shell does
                return value.rsplit("/", 1)[0] if "/" in value else value
            return value

        text = SELF_REF.sub(self_ref, text)
    home = os.path.expanduser("~")
    if text == "~" or text.startswith("~/"):
        text = home + text[1:]
    known = dict(names)
    known.setdefault("HOME", home)
    if cwd:
        known.setdefault("PWD", cwd)
        text = text.replace("$(pwd)", cwd)

    def variable(m: Any) -> str:
        name = m.group(1) or m.group(3)
        if name in known:
            return known[name]
        default: str = m.group(2) if m.group(2) is not None else m.group(0)
        return default

    for _ in range(2):  # a default may itself name a variable
        text = VARIABLE.sub(variable, text)

    def cd_pwd(match: Any) -> str:
        target = _resolve(match.group(1).strip('"'), cwd, script, names)
        return target if target else match.group(0)

    def path_fn(match: Any) -> str:
        fn, arg = match.group(1), match.group(2)
        if arg.startswith('"'):
            arg = arg[1:-1]
        if not arg:
            return str(match.group(0))
        if fn in {"dirname", "basename"}:
            stripped = arg.rstrip("/")
            if not stripped:
                return "/"
            if fn == "basename":
                return stripped.rsplit("/", 1)[-1]
            if "/" not in stripped:
                return "."
            return stripped.rsplit("/", 1)[0].rstrip("/") or "/"
        target = _resolve(arg, cwd, script, names)  # realpath, readlink -f
        return os.path.realpath(target) if target else str(match.group(0))

    # Innermost first: `$(cd "$(dirname "$X")/.." && pwd)` takes two passes.
    for _ in range(SCRIPT_DEPTH * 2):
        expanded = PATH_FN.sub(path_fn, CD_PWD.sub(cd_pwd, text))
        if expanded == text:
            break
        text = expanded
    return text


def _resolve(
    expr: str, cwd: str | None, script: str | None, names: dict[str, str] | None = None
) -> str | None:
    """An absolute path for a path as written, or None if it is decided at run
    time (an unknown variable, a glob, a command substitution) or relative to
    an unknown directory."""
    import os

    path = _expand(expr, cwd, script, names or {})
    if not path or any(c in path for c in "$`*?[") or "<(" in path or ">(" in path:
        return None
    if not os.path.isabs(path):
        if cwd is None:
            return None
        path = os.path.join(cwd, path)
    path = os.path.normpath(path)
    # POSIX normpath keeps a leading `//`; `$root/x` with root=/ makes one.
    return "/" + path.lstrip("/") if path.startswith("//") else path


def _after_cd(
    words: list[str], cwd: str | None, script: str | None, names: dict[str, str]
) -> str | None:
    """The working directory after this command (cd, pushd, popd)."""
    import os

    if not words or words[0] not in {"cd", "pushd", "popd"}:
        return cwd
    if words[0] == "popd":
        return None
    args = [w for w in words[1:] if not w.startswith("-")]
    if words[1:2] == ["-"]:
        return None
    if not args:
        return os.path.expanduser("~")
    return _resolve(args[0], cwd, script, names)


def _assigned(
    tokens: list[str], cwd: str | None, script: str | None, names: dict[str, str]
) -> bool:
    """Record `NAME=value` (also after export/local/readonly/declare) when the
    segment is only assignments. A value that cannot be known forgets the name."""
    words = tokens
    if words and words[0] in {"export", "local", "readonly", "declare", "typeset"}:
        words = [w for w in words[1:] if not w.startswith("-")]
    if not words or not all(ASSIGN.match(w) for w in words):
        return False
    for word in words:
        target, value = word.split("=", 1)
        name = re.split(r"[\[+]", target, maxsplit=1)[0]
        expanded = _expand(value, cwd, script, names)
        if target != name or any(c in expanded for c in "$`"):
            names.pop(name, None)
        else:
            names[name] = expanded
    return True


def _touched(
    words: list[str],
    outputs: list[str],
    cwd: str | None,
    script: str | None,
    names: dict[str, str],
    runs: str | None = None,
) -> set[str]:
    """Files this command may write: its redirect targets, and every path
    argument of a command not known to leave its arguments alone. `runs` is
    the program the command runs (`python3 x.py`): running it is not writing
    it, so `python3 x.py A; python3 x.py B` reads x.py twice. A redirect into
    it still counts, and so do the arguments after it."""
    found = list(outputs)
    if words and words[0].rsplit("/", 1)[-1] not in LEAVES_FILES:
        args = [w for w in words[1:] if not w.startswith("-")]
        if runs is not None and runs in args:
            args.remove(runs)
        found += args
    return {p for p in (_resolve(n, cwd, script, names) for n in found) if p}


FILE_TESTS = {"-e", "-f", "-s", "-r", "-x"}
CONDITION = re.compile(r"\s*(?:if|elif|while)\s")
BRANCH_END = re.compile(r"\s*(?:else|elif|fi|done|esac)(?:\s|$)")


def _file_test(segment: str, words: list[str], sep: str) -> str | None:
    """The path P when this segment is `[ -f P ] &&` (or `test -f P`, `[[ -e P ]]`,
    or `if [ -f P ]; then`): what follows runs only if P exists. Never a
    negated test, and never `||`."""
    if "!" in _tokens(segment):
        return None
    shapes = (
        len(words) == 4 and words[0] == "[" and words[3] == "]",
        len(words) == 4 and words[0] == "[[" and words[3] == "]]",
        len(words) == 3 and words[0] == "test",
    )
    if not any(shapes) or words[1] not in FILE_TESTS:
        return None
    if sep.strip() == "&&" or CONDITION.match(segment):
        return words[2]
    return None


def _shebang(data: bytes) -> str:
    """"shell", "python", or the name of another interpreter, from line one."""
    if not data.startswith(b"#!"):
        return "shell"  # no #! line: the shell runs it as a shell script
    words = data[2:].split(b"\n", 1)[0].decode("utf-8", "replace").split()
    if not words:
        return "shell"
    name = words[0].rsplit("/", 1)[-1]
    if name == "env":
        rest = [w for w in words[1:] if not w.startswith("-") and not ASSIGN.match(w)]
        name = rest[0].rsplit("/", 1)[-1] if rest else ""
    if name in SHELL_RUNNERS:
        return "shell"
    if PYTHON_WORD.match(name):
        return "python"
    return name or "an empty #! line"


# The calls that start a process, and where their command is: "first" argument,
# "second" (an argv list), "all" positional arguments, or the "rest" after one.
SPAWN_CALLS: dict[tuple[str, str], str] = {
    **{("subprocess", n): "first" for n in (
        "run", "call", "check_call", "check_output", "Popen", "getoutput",
        "getstatusoutput")},
    ("os", "system"): "first",
    ("os", "popen"): "first",
    ("asyncio", "create_subprocess_shell"): "first",
    ("asyncio", "create_subprocess_exec"): "all",
    **{("os", n): "second" for n in ("execv", "execve", "execvp", "execvpe")},
    **{("os", n): "rest" for n in ("execl", "execle", "execlp", "execlpe")},
}
INHERIT = "\0inherit"  # a spawn with no cwd= runs where the script runs


def _python_commands(source: str) -> list[tuple[int, str | None, str | None]]:
    """(line, command, cwd) for each process a Python program starts.

    The command is rebuilt from the source: string literals, lists of them,
    f-strings and `+` (a part decided at run time reads `$X`), or a name
    assigned one of those in the same file (each assignment is checked). A
    command the source does not spell out — a function parameter, a value read
    from a file — is None, and the caller asks. cwd is INHERIT, a literal path,
    or None (decided at run time). Raises on source that does not parse.
    """
    import ast
    import shlex

    tree = ast.parse(source)
    modules: dict[str, str] = {}
    names: dict[str, tuple[str, str]] = {}
    assigned: dict[str, list[Any]] = {}
    spawning = {module for module, _ in SPAWN_CALLS}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in spawning:
                    modules[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module in spawning:
            for alias in node.names:
                names[alias.asname or alias.name] = (node.module, alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned.setdefault(target.id, []).append(node.value)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            if isinstance(node.target, ast.Name):
                assigned.setdefault(node.target.id, []).append(node.value)

    def render(node: Any, depth: int = 0) -> str | None:
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bytes):
                return node.value.decode("utf-8", "replace")
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, (ast.List, ast.Tuple)):
            return " ".join(piece(e, depth) for e in node.elts)
        if isinstance(node, ast.JoinedStr):
            return "".join(
                v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "$X"
                for v in node.values
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = render(node.left, depth), render(node.right, depth)
            if left is None and right is None:
                return None
            lists = (ast.List, ast.Tuple)
            sep = " " if isinstance(node.left, lists) or isinstance(node.right, lists) else ""
            return (left or "$X") + sep + (right or "$X")
        if isinstance(node, ast.Name) and depth < 3 and node.id in assigned:
            values = [render(v, depth + 1) for v in assigned[node.id]]
            if any(v is None for v in values):
                return None
            return "\n".join(v for v in values if v is not None)
        if isinstance(node, ast.Call) and node.args:
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "join" and (
                isinstance(func.value, ast.Constant)
                or (isinstance(func.value, ast.Name) and func.value.id == "shlex")
            ):
                return render(node.args[0], depth)
        return None

    def piece(node: Any, depth: int) -> str:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return shlex.quote(node.value)
        if isinstance(node, ast.Starred):
            return "$X"
        text = render(node, depth)
        return text if text is not None and "\n" not in text else "$X"

    found: list[tuple[int, str | None, str | None]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            key = (modules.get(func.value.id, ""), func.attr)
        elif isinstance(func, ast.Name):
            key = names.get(func.id, ("", ""))
        else:
            continue
        style = SPAWN_CALLS.get(key)
        if style is None:
            continue
        command: str | None = None
        if style == "first":
            arg = node.args[0] if node.args else next(
                (k.value for k in node.keywords if k.arg in {"args", "cmd", "command"}), None
            )
            command = render(arg) if arg is not None else None
        elif style == "second":
            command = render(node.args[1]) if len(node.args) > 1 else None
        else:
            items = node.args if style == "all" else node.args[1:]
            command = " ".join(piece(a, 0) for a in items) if items else None
        cwd: str | None = INHERIT
        for keyword in node.keywords:
            if keyword.arg == "cwd":
                value = keyword.value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    cwd = value.value
                else:
                    cwd = None
        found.append((node.lineno, command, cwd))
    return sorted(found, key=lambda item: item[0])


def _located(hit: Hit, where: str, line: int, segment: str) -> Hit:
    action, why, hint, _ = hit
    reason = f"{where} line {line} runs `{segment}`: {why}. {SCRIPT_RULE}"
    if hint:
        reason += " " + hint
    return action, f"{why} ({where} line {line})", reason, True


def _unreadable(subject: str, reason: str) -> Hit:
    return (
        "ask",
        f"{subject}, and the guardrail cannot read it: {reason}",
        f"Safety check: {subject}, and the guardrail cannot read it: {reason}. "
        "The guardrail checks each command inside a script before the script runs, "
        "and it cannot check this one. Confirm what it runs, or run each gated step "
        "as its own call.",
        True,
    )


def load_unreadable() -> dict[str, str]:
    """Which kinds of unreadable script ask (see UNREADABLE in the rules file).
    A rules file without the table asks for every kind: the older behaviour,
    and the conservative one."""
    try:
        from guardrail_rules import UNREADABLE
    except ImportError:
        return {}
    return UNREADABLE if isinstance(UNREADABLE, dict) else {}


class _Scan:
    """One Bash tool call, read through every file it runs."""

    def __init__(
        self,
        rules: list[Rule],
        cwd: str | None,
        branch_of: BranchFn,
        origin_of: OriginFn,
        read_file: ReadFn,
        resolvers_for: Callable[[str], Tuple[BranchFn, OriginFn]] | None,
        policy: dict[str, str] | None = None,
    ) -> None:
        self.policy = policy or {}
        self.rules = rules
        self.cwd = cwd
        self.branch_of = branch_of
        self.origin_of = origin_of
        self.read_file = read_file
        self.resolvers_for = resolvers_for

    def resolvers(self, cwd: str | None) -> Tuple[BranchFn, OriginFn]:
        """Branch and origin lookups for the repo at cwd: a script that does
        `cd /other/repo` pushes that repo's main, not the session's."""
        if cwd == self.cwd:
            return self.branch_of, self.origin_of
        if cwd is None or self.resolvers_for is None:
            return _unknown_branch, _unknown_origin
        return self.resolvers_for(cwd)

    def unreadable(self, kind: str, subject: str, reason: str) -> Hit | None:
        """A script it cannot read: ask, or no opinion, as the policy says for
        this kind. No opinion lets the scan go on to the next command."""
        if self.policy.get(kind, "ask") != "ask":
            waive("unreadable:" + kind, subject, reason)
            return None
        return _unreadable(subject, reason)

    def text(
        self,
        command: str,
        depth: int,
        where: str | None,
        cwd: str | None,
        script: str | None = None,
        known: dict[str, str] | None = None,
    ) -> Hit | None:
        """Judge shell text: a typed command (where=None) or a file's content.

        `script` is the file this code came from, for `$(dirname "$0")`; it is
        `where` for a shell file and the Python file for the commands it runs.
        """
        found: Hit | None = None
        read: list[object] = []
        for again, inner in HEREDOC_READINGS:
            parsed = _command_lines(command, again, inner)
            if parsed in read:
                continue
            read.append(parsed)
            hit = self.lines(parsed, depth, where, cwd, script or where, known)
            if hit and hit[0] == "deny":
                return hit
            found = found or hit
        return found

    def lines(
        self,
        parsed: tuple[list[tuple[int, str]], list[tuple[int, str]]],
        depth: int,
        where: str | None,
        cwd: str | None,
        script: str | None,
        known: dict[str, str] | None,
    ) -> Hit | None:
        """Judge one reading of shell text: its lines that run, and its Python bodies."""
        lines, python_bodies = parsed
        changed: set[str] = set()  # files an earlier step here may have rewritten
        # NAME=value set earlier, when knowable; a `$(…)` starts from its caller's
        names: dict[str, str] = dict(known or {})
        prev: list[str] = []
        case_state = [0, 0]  # see _case_arm
        guard: str | None = None  # a path the step before tested exists, see _file_test
        for number, segment, piped, subs, sep in _segments(lines):
            body = _case_arm(segment, sep, case_state)
            bare = _bare(body) if body is not None else ""
            shown = bare or segment.strip()
            # `$(…)`, backticks and `<(…)` run too, whatever surrounds them: an
            # assignment, a case pattern, or nothing else at all.
            for sub in subs:
                nested = self.text(sub, depth, None, cwd, script, names)
                if nested:
                    return _located(nested, where, number, shown) if where and not nested[3] else nested
            if BRANCH_END.match(segment):
                guard = None  # `else`, `fi`: the test no longer holds
            if not bare or bare in {"then", "do", "{"}:  # syntax alone runs nothing
                prev = []
                continue
            branch_of, origin_of = self.resolvers(cwd)
            found = _first_hit(self.rules, bare, branch_of, origin_of)
            if found:
                hit: Hit = (found[0], found[1], found[2], False)
                return _located(hit, where, number, bare) if where else hit
            # Words from the segment itself, not `bare`: WRAPPER strips `env` but
            # not its options, and _unwrap knows those (`env -i X=1 bash f`).
            tokens = _tokens(KEYWORDS.sub("", (body or "").strip()))
            if _assigned(tokens, cwd, script, names):
                prev = []
                guard = None
                continue
            words, stdin, outputs = _split_redirects(tokens)
            words = _unwrap(words)
            run = _runs_a_file(words, stdin, piped)
            if run:
                # What `$0` is in the file it runs: `. f` keeps this file's,
                # `bash < f` and `cat f | bash` make it the shell's name.
                if words[0] in {"source", "."}:
                    how = "source"
                elif run[0] == "shell" and stdin is not None and run[1] == stdin:
                    how = "stdin"
                else:
                    how = "file"
                nested = self.run(run, depth + 1, cwd, changed, where, number, bare, prev,
                                  script, names, guard, how)
                if nested:
                    return nested
            tested = _file_test(segment, words, sep)
            guard = _resolve(tested, cwd, script, names) if tested else None
            program = run[1] if run and run[0] in {"shell", "python"} else None
            changed |= _touched(words, outputs, cwd, script, names, program)
            cwd = _after_cd(words, cwd, script, names)
            prev = words
        for start, body in python_bodies:
            label = where or "the Python heredoc"
            nested = self.python(body, depth, label, start - 1, cwd)
            if nested:
                return nested
        return None

    def run(
        self,
        run: tuple[str, str],
        depth: int,
        cwd: str | None,
        changed: set[str],
        where: str | None,
        number: int,
        segment: str,
        prev: list[str],
        script: str | None,
        names: dict[str, str],
        guarded: str | None = None,
        how: str = "file",
    ) -> Hit | None:
        """guarded: a path the step before tested for (`[ -f P ] && . P`).
        how: "file" (`bash f`, `./f`), "source" (`. f`), or "stdin" (`bash < f`,
        `cat f | bash`), which decides what `$0` is inside f."""
        import os

        kind, arg = run
        here = f"{where} line {number}: " if where else ""
        if kind in {"shell-c", "python-c"}:
            # Inline code reads no file, so it costs no level of nesting.
            if kind == "shell-c":
                hit = self.text(arg, depth - 1, None, cwd, script)
            else:
                hit = self.python(arg, depth - 1, (where or "the `python -c` code"), 0, cwd)
            if hit and not hit[3] and where:
                return _located(hit, where, number, segment)
            return hit
        if kind.startswith("pipe-"):
            if len(prev) == 2 and prev[0].rsplit("/", 1)[-1] == "cat":
                kind, arg, how = kind[len("pipe-"):], prev[1], "stdin"
            else:
                return self.unreadable("pipe", f"{here}`{segment}` reads its program from a pipe",
                                       "a pipe is not a file it can open")
        subject = f"{here}`{segment}` runs {arg}"
        if depth > SCRIPT_DEPTH:
            return self.unreadable(
                "too-deep", subject, f"it is nested deeper than {SCRIPT_DEPTH - 1} levels inside a script")
        candidates = [_resolve(arg, cwd, script, names)]
        if candidates[0] is None and cwd is None and script and not os.path.isabs(arg):
            # A process started with a cwd= decided at run time, running a
            # relative path: try the folders that cwd usually is.
            folder = os.path.dirname(script)
            candidates = [_resolve(arg, d, script, names)
                          for d in (folder, os.path.dirname(folder), self.cwd) if d]
        paths = [c for c in candidates if c]
        if not paths:
            return self.unreadable("runtime-path", subject, "its path is decided at run time")
        data = b""
        error: OSError | None = None
        path = paths[0]
        for path in paths:
            if path in changed:
                return self.unreadable(
                    "rewritten",
                    subject,
                    "this same command writes or changes that file before running it, so "
                    "the file on disk now is not what will run. Write it first, then run "
                    "it as its own call",
                )
            try:
                data = self.read_file(path)
                error = None
                break
            except OSError as err:
                error = error or err
        if error is not None:
            if isinstance(error, FileNotFoundError) and guarded is not None and guarded in paths:
                return None  # `[ -f P ] && . P` with no P: the test fails, nothing runs
            return self.unreadable("missing", subject, (error.strerror or str(error)).lower())
        if kind == "exec":
            if data[:4] == b"\x7fELF" or b"\0" in data[:4096]:
                return None  # a compiled program, like any command on PATH
            kind = _shebang(data)
            if kind not in {"shell", "python"}:
                return self.unreadable(
                    "interpreter", subject, f"its interpreter is {kind}, which it does not read")
        if len(data) > SCRIPT_MAX_BYTES:
            return self.unreadable("too-big", subject, f"it is over {SCRIPT_MAX_BYTES // 1024} KiB")
        content = data.decode("utf-8", "replace")
        if kind == "python":
            return self.python(content, depth, path, 0, cwd)
        # `$0` and `${BASH_SOURCE[0]}` inside the file: the path as the shell
        # was given it (relative stays relative, to the cwd where it is used).
        # A file read from stdin knows neither.
        selves: dict[str, str] = {}
        if how != "stdin":
            given = _expand(arg, cwd, script, names)
            if cwd is None and not os.path.isabs(given):
                given = path  # found by trying the usual folders: the file it read
            selves["BASH_SOURCE"] = given
            zero = names.get("0") if how == "source" else given
            if zero is not None:
                selves["0"] = zero
        return self.text(content, depth, path, cwd, None, selves)

    def python(
        self, source: str, depth: int, label: str, offset: int, cwd: str | None
    ) -> Hit | None:
        """Judge each command a Python program starts, as if typed."""
        try:
            commands = _python_commands(source)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return self.unreadable("unparsed", f"{label} is run as Python", "it does not parse as Python")
        script = label if label.startswith("/") else None
        for line, command, run_cwd in commands:
            number = line + offset
            if command is None:
                unknown = self.unreadable(
                    "dynamic-command",
                    f"{label} line {number} starts a process",
                    "its command is built at run time, not written in the file",
                )
                if unknown:
                    return unknown
                continue  # no opinion on this one; the next command is still judged
            if run_cwd == INHERIT:
                where_cwd = cwd
            else:
                where_cwd = _resolve(run_cwd, cwd, script) if run_cwd else None
            hit = self.text(command, depth, None, where_cwd, script)
            if hit:
                return hit if hit[3] else _located(hit, label, number, _bare(command))
        return None


def classify(
    tool: str,
    tool_input: Rule,
    rules: dict[str, list[Rule]],
    branch_of: BranchFn = _unknown_branch,
    origin_of: OriginFn = _unknown_origin,
    cwd: str | None = None,
    read_file: ReadFn = _cannot_read_any,
    resolvers_for: Callable[[str], Tuple[BranchFn, OriginFn]] | None = None,
    unreadable: dict[str, str] | None = None,
) -> tuple[str, str, str | None] | None:
    """Return (action, why, hint) for the first matching rule, else None.

    Pure given the injected lookups — branch_of/origin_of for the session's
    repo, resolvers_for(dir) for a repo a script cd's into, read_file for the
    scripts a command runs. All default to "unknown" or "unreadable", which is
    the conservative answer, so tests stay deterministic. `unreadable` is the
    policy for a script it cannot read ({} asks for every kind); None loads the
    rules file's own table.
    """
    del WAIVED[:]
    if tool == "Bash":
        policy = load_unreadable() if unreadable is None else unreadable
        scan = _Scan(
            rules.get("bash", []), cwd, branch_of, origin_of, read_file, resolvers_for, policy
        )
        try:
            hit = scan.text(tool_input.get("command", "") or "", 0, None, cwd)
        except RecursionError:
            # Depth here comes from the text (`$($($(…)))`), not from a bug in
            # the guardrail, so it is the unreadable case, never fail-open: the
            # policy decides, and the shipped one asks.
            hit = scan.unreadable("nested", "the command nests too deep", "Python's recursion limit")
        return (hit[0], hit[1], hit[2]) if hit else None
    if tool in {"Write", "Edit", "MultiEdit"}:
        blob = " ".join(v for v in tool_input.values() if isinstance(v, str))
        blob += json.dumps(tool_input.get("edits", []))
        return _first_hit(rules.get("write", []), blob)
    return None


def emit(action: str, why: str, hint: str | None = None) -> None:
    # A rule's `hint` replaces the generic boilerplate: it tells the agent how
    # to keep working (e.g. branch off) instead of just stopping it.
    reason = (
        hint
        or {
            "deny": f"Guardrail blocked: {why}. Run it manually if truly intended, or edit guardrail_rules.py.",
            "ask": f"Safety check — {why}. Confirm the target host and that you have a backup/rollback "
            "(safe-change protocol: the homelab skill, ~/.claude/skills/homelab/SKILL.md) before proceeding.",
        }[action]
    )
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": action,
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def _git_branch_resolver(cwd: str) -> BranchFn:
    """Lazy, memoized current-branch lookup for the session's cwd.

    Only ever invoked when a rule's guard needs it (i.e. a bare/HEAD push),
    so ordinary commands never pay the subprocess. Detached HEAD or any
    failure => None, which the guard treats as "could be main" (ask).
    """
    cache: list[str | None] = []

    def resolve() -> str | None:
        if not cache:
            import subprocess

            try:
                out = subprocess.run(
                    ["git", "-C", cwd or ".", "symbolic-ref", "--short", "-q", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                cache.append(out.stdout.strip() or None)
            except Exception:
                cache.append(None)
        return cache[0]

    return resolve


def origin_db_path() -> str:
    """The shared origin overlay. ~/.claude is an NFS home, so one file serves
    every Claude instance on every host; $CLAUDE_REPO_ORIGINS overrides it (the
    tests point it at a temp file so they never read the real one)."""
    import os

    return os.path.expanduser(os.environ.get(ORIGIN_DB_ENV) or ORIGIN_DB_DEFAULT)


def load_origin_db(path: str | None = None) -> Rule:
    """The overlay's `repos` map, or {} if it's absent//unreadable/malformed."""
    try:
        with open(path or origin_db_path()) as fh:
            data = json.load(fh)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    repos = data.get("repos", data)
    return repos if isinstance(repos, dict) else {}


def repo_root_commits(git: Callable[..., Optional[str]]) -> list[str]:
    """Every parentless commit, newest first — [] if there's no history yet."""
    out = git("rev-list", "--max-parents=0", "HEAD")
    return out.split() if out else []


def _only_mine(git: Callable[..., Optional[str]]) -> bool:
    """True when every commit on HEAD was authored by this repo's owner or by
    Claude, so its mainline is nobody else's.

    The owner is `user.email` plus every `guardrail.me` value in git's config
    (`git config --global --add guardrail.me other@address`), for someone who
    commits under more than one address. Claude's own address and GitHub's bot
    addresses are nobody. Fails closed: no identity, a git error or a history
    too long to list in the time allowed all answer False, and the gate stands.
    """
    mine = set()
    for flag, key in (("--get", "user.email"), ("--get-all", "guardrail.me")):
        mine.update(e.lower() for e in (git("config", flag, key) or "").split())
    if not mine:
        return False
    authors = git("log", "--format=%ae", "HEAD")
    if authors is None:
        return False
    for address in set(authors.lower().split()):
        if address in mine or address in NOT_A_PERSON or BOT_ADDRESS.search(address):
            continue
        return False
    return True


def _repo_origin(directory: str) -> str | None:
    """"claude" if Claude started this repo; "solo" if a person did and every
    commit since is theirs or Claude's; "human" if someone else has a commit in
    it too; else None.

    Who *started* a repo is a fact its own history already records, so nothing
    has to be written into the repo to answer the question: a root commit
    carrying `Co-Authored-By: Claude` was scaffolded by Claude. Later commits
    don't enter into it — the gate protects a human's mainline, and a repo that
    never had one doesn't grow one because a person edited a file in it.

    The overlay (see origin_db_path) overrides that verdict in either direction
    and lives OUTSIDE the repo, keyed by root-commit SHA so one entry follows
    the project across clones, paths, and hosts.

    A recorded "human" re-imposes the gate on a solo repo as well.

    Fails closed: no repo, no commits, a shallow clone, a git error, or several
    roots that disagree all return None, and the mainline gate stands.
    """
    import subprocess

    def git(*args: str) -> str | None:
        try:
            out = subprocess.run(
                ["git", "-C", directory] + list(args),
                capture_output=True,
                text=True,
                timeout=5,
            )
        except Exception:
            return None
        return out.stdout if out.returncode == 0 else None

    roots = repo_root_commits(git)
    if not roots:
        return None

    overlay = load_origin_db()
    for sha in roots:
        entry = overlay.get(sha)
        declared = entry.get("origin") if isinstance(entry, dict) else entry
        if declared in {"claude", "human"}:
            return declared
    if (git("rev-parse", "--is-shallow-repository") or "").strip() != "false":
        return None  # a shallow clone hides its first commit and other people's commits

    # Several roots means a grafted or subtree-merged history; every one of
    # them has to be Claude's before the repo counts as Claude's.
    for sha in roots:
        trailers = git(
            "log", "-1", "--format=%(trailers:key=Co-Authored-By,valueonly,separator=%x2C)", sha
        )
        if trailers is None:
            return None
        if "Claude" not in trailers:
            return "solo" if _only_mine(git) else "human"
    return "claude"


def _git_origin_resolver(cwd: str) -> OriginFn:
    """Lazy, memoized per-repo origin lookup, keyed by the push's target dir.

    Like the branch resolver, only invoked when a rule's guard needs it — i.e.
    a push that already resolved to main/master — so ordinary commands never
    pay the two subprocesses.
    """
    cache: dict[str, str | None] = {}

    def resolve(segment: str) -> str | None:
        import os

        # A relative `git -C sub push` is relative to the cwd the push runs in,
        # which for a script that cd's is not the hook's own cwd.
        target = push_repo_dir(segment, cwd)
        if target is None:
            return None
        directory = os.path.join(cwd, target)
        if directory not in cache:
            cache[directory] = _repo_origin(directory)
        return cache[directory]

    return resolve


def record_base(data: Rule, watched: bool, now: float | None = None) -> Rule:
    """Who, where and when: the part every line of the audit file shares."""
    import os
    import socket
    import time

    return {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "host": socket.gethostname(),
        "session": data.get("session_id") or "",
        "entrypoint": os.environ.get(ENTRYPOINT_ENV, ""),
        "attended": watched,
        # auto, default, acceptEdits, bypassPermissions: what would have judged the call next
        "permission_mode": str(data.get("permission_mode") or "")[:40],
        "cwd": str(data.get("cwd") or "")[:300],
        "tool_use_id": str(data.get("tool_use_id") or "")[:80],
    }


def waiver_records(data: Rule, watched: bool, now: float | None = None) -> list[Rule]:
    """One record per distinct waiver in this tool call, with who and where."""
    base = record_base(data, watched, now)
    seen: set = set()
    records: list[Rule] = []
    for w in WAIVED:
        key = (w["kind"], w["subject"])
        if key not in seen:
            seen.add(key)
            records.append(dict(base, **w))
    return records[:WAIVER_MAX]


def waiver_output(records: list[Rule]) -> Rule:
    """What the hook prints for a call it lets through with a waiver.

    No permissionDecision: the call takes the normal path, as if the hook had
    said nothing. The harness keeps this output in the session transcript, which
    is the one place a contained session can always write, so the transcript is
    the trail. One line per record, each a JSON object after WAIVER_MARK, so a
    reader finds them with a string search. A push also says so to the person.
    """
    lines = ["{} {}".format(WAIVER_MARK, json.dumps(r, sort_keys=True)) for r in records]
    shown = list(lines)
    while len(shown) > 1 and sum(len(line) + 1 for line in shown) > WAIVER_CONTEXT_MAX:
        shown.pop()
    head = "Guardrail audit record, nothing to act on: this call was not held for approval."
    if len(shown) < len(lines):
        head += " ({} of {} records fit here.)".format(len(shown), len(lines))
    out: Rule = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": head + "\n" + "\n".join(shown),
        }
    }
    pushes = [r for r in records if r["kind"].startswith("push-main")]
    if pushes:
        whose = "yours alone" if pushes[0]["kind"].endswith("solo") else "one Claude started"
        out["systemMessage"] = (
            "guardrail: a fast-forward push to main was not held for approval "
            "(the repo is {}). Recorded for audit.".format(whose)
        )
    return out


def waiver_log_path(env: dict[str, str] | None = None) -> str:
    """Where the second copy goes: ~/.claude/waived.jsonl, beside denials.jsonl.

    A contained session cannot write ~/.claude. The one corner of it that it
    can write is its checkpoint root (~/.claude/checkpoints-contained/<project>),
    so its lines go there, and `bin/waived` reads both places.
    """
    import os

    env = dict(os.environ) if env is None else env
    if env.get(WAIVER_LOG_ENV):
        return os.path.expanduser(env[WAIVER_LOG_ENV])
    if env.get(WAIVER_STATE_ENV):
        return os.path.join(env[WAIVER_STATE_ENV], WAIVER_LOG_NAME)
    return os.path.join(os.path.expanduser("~/.claude"), WAIVER_LOG_NAME)


def append_waivers(records: list[Rule]) -> bool:
    """The second copy, for `bin/waived` and `jq`: one line each.

    Best effort: where the file cannot be written, the transcript still has the
    record. Past WAIVER_LOG_MAX the file stops growing rather than rotate,
    because an audit trail that drops its oldest lines is not one.
    """
    import os

    path = waiver_log_path()
    try:
        if os.path.exists(path) and os.path.getsize(path) > WAIVER_LOG_MAX:
            return False
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a") as handle:
            for record in records:
                handle.write(json.dumps(record, sort_keys=True) + "\n")
        return True
    except OSError:
        return False


UNRECORDED = (
    "Guardrail: this call would have passed without an ask, but its audit record could not be "
    "written, so it asks. Nothing passes unseen without a record: check that the audit file "
    "(~/.claude/waived.jsonl, or the session's checkpoint folder) can be written."
)


def note_waivers(data: Rule, watched: bool) -> bool:
    """Record this call's waivers. False means: not recorded well enough to pass.

    With a person in the session, the transcript line is enough; they are also
    told of a push. With nobody there, the file copy must land too: the owner's
    condition was a trail for what happens without him.
    """
    records = waiver_records(data, watched)
    if not records:
        return True
    if not append_waivers(records) and not watched:
        return False
    print(json.dumps(waiver_output(records)))
    return True


def note_away(data: Rule, kind: str, subject: str, detail: str, via: str) -> bool:
    """One line for a request met while nobody was there. hooks/away.py calls this too."""
    return append_waivers([dict(
        record_base(data, True),
        kind=kind,
        subject=URL_LOGIN.sub("://...@", " ".join(subject.split()))[:300],
        detail=" ".join(detail.split())[:200],
        via=via,
    )])


def when_away(hit: Tuple[str, str, Optional[str]], data: Rule, watched: bool) -> Tuple[str, str, Optional[str]]:
    """An ask that nobody is there to answer becomes a refusal that says how to go on.

    The rule and its reasons are in hooks/away.py. Only an ask changes, only in
    a terminal session, and only into a refusal: never into a pass. Under
    CLAUDE_AWAY=observe the ask stands and one line is written.
    Any error here leaves the ask exactly as it was.
    """
    if hit[0] != "ask" or not watched:
        return hit
    try:
        import os

        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import away

        mode = away.setting()
        if mode == "off":
            return hit
        state, idle = away.verdict(str(data.get("session_id") or ""))
        if state != "away" or idle is None:
            return hit
        note_away(data, away.KINDS[mode], away.describe(data), hit[1] + "; " + away.detail(idle), "guardrail")
        if mode != "enforce":
            return hit
        asked = hit[2] or "Safety check: {}.".format(hit[1])
        return ("deny", hit[1], away.refusal(asked, idle))
    except Exception:
        return hit


def origin_for_session(origin_of: OriginFn, is_attended: bool) -> OriginFn:
    """The origin as THIS session may use it.

    `solo` frees a fast-forward push because the owner always said yes to his
    own (the owner, 2026-12-30). That yes was a person's, at a prompt. A session
    nobody watches never had one: of 962 such asks on the nucs, 206 came from
    headless sessions, where the ask was an automatic no. So there a solo repo
    reads as `human` and its main still asks. `claude` is unchanged: a repo
    Claude started was free before this, attended or not.
    """
    if is_attended:
        return origin_of

    def resolve(segment: str) -> str | None:
        origin = origin_of(segment)
        return "human" if origin == "solo" else origin

    return resolve


def main() -> None:
    data = json.load(sys.stdin)
    cwd = data.get("cwd") or "."
    watched = attended()
    other_repos: dict[str, Tuple[BranchFn, OriginFn]] = {}

    def resolvers_for(directory: str) -> Tuple[BranchFn, OriginFn]:
        if directory not in other_repos:
            other_repos[directory] = (
                _git_branch_resolver(directory),
                origin_for_session(_git_origin_resolver(directory), watched),
            )
        return other_repos[directory]

    hit = classify(
        data.get("tool_name", ""),
        data.get("tool_input") or {},
        load_rules(),
        _git_branch_resolver(cwd),
        origin_for_session(_git_origin_resolver(cwd), watched),
        cwd=cwd,
        read_file=_read_head,
        resolvers_for=resolvers_for,
    )
    if hit:
        emit(*when_away(hit, data, watched))
    elif WAIVED:
        # The one place this hook does not fail open. A waiver that cannot be
        # recorded is asked about instead: no trail, no pass.
        try:
            recorded = note_waivers(data, watched)
        except Exception:
            recorded = False
        if not recorded:
            emit(*when_away(("ask", "an audit record could not be written", UNRECORDED), data, watched))


CRASHED = (
    "Guardrail: it could not judge this call because of an error of its own ({error}), so it "
    "asks instead of letting the call pass unjudged. One call that does this is a bug in the "
    "guardrail: a simpler form of the command may be readable. If every call does this, the "
    "guardrail is broken, and only its owner can repair it, in his own terminal: "
    "`git -C ~/.claude log --oneline -5 -- hooks` names the last good commit, and "
    "`git -C ~/.claude checkout <commit> -- hooks/guardrail.py hooks/guardrail_rules.py` restores it."
)


def run() -> int:
    """main(), failing closed. Its own error asks about the call; it never
    passes one unjudged. If even the ask cannot be printed, the non-zero exit
    reaches `"onFailure": "block"` in the settings entry, which blocks."""
    try:
        main()
    except Exception as error:
        try:
            emit("ask", "the guardrail failed", CRASHED.format(error=type(error).__name__))
        except Exception:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
