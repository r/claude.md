# Whose repo is it? The mainline gate

The detail behind one line of `CLAUDE.md` ("Never without my explicit ok": the push rule) and one
rule of the guardrail. `~/.claude/bin/repo-origin` gives the verdict for a repo, and why.

The gate protects *another person's* mainline: their history, their bisect, their review. Three
answers (`repo-origin` gives the one for this repo):

- **claude** — Claude started it. Pushing its main is ordinary work: no branch, no queue, no asking.
- **solo** — I started it and every commit is mine or Claude's. Branch first
  (`git switch -c <topic>`); when the gate is green and the work is done, fast-forward main to the
  branch (`git merge --ff-only`) and push it, and say so in one line. No ask. If main moved, rebase
  the branch and run the gate again; never force. This holds only in a session I am sitting in (the
  CLI): a session a program started (a pipeline worker, a curator, the SDK) still asks, because the
  yes this rests on was mine at a prompt. Each push that passes this way is recorded;
  `~/.claude/bin/waived` prints the trail.
- **human** — someone else has a commit in it, or it could not be read. Branch first, push the
  branch freely, and the merge to main waits for my ok (in auto mode: skip it, stage the merge
  command in `NEEDS-APPROVAL.md`, keep going).

**Which is which is the repo's own history, and nothing is written into the repo to record it.**
No marker file and no `.claude/` directory lands in someone else's tree. A root commit carrying
`Co-Authored-By: Claude` means Claude scaffolded it, and a repo Claude started doesn't grow a human
mainline because I edited a file in it. A root commit of mine makes it mine; it is mine *alone*
while every author address is my `user.email`, one of my `guardrail.me` addresses in git's config,
Claude's, or a bot's. Fails closed: no repo, no commits, a shallow clone, disagreeing roots, or a git error
all read as human.

```bash
~/.claude/bin/repo-origin [path]                       # the verdict, and why
~/.claude/bin/repo-origin --set human --note "reason"  # or --set claude / --unset / --list
git config --global --add guardrail.me me@other.address # another address I commit under
```

`--set human` on a solo repo brings the ask back: use it where a push to main deploys something.

Overrides live in `~/.claude/repo-origins.json`, keyed by root SHA so one entry follows a project
across clones and hosts (`~/.claude` is an NFS home; an off-NFS laptop keeps its own, and the
root-commit test still works there unaided). **Read, never inferred** — `--set claude` is a note *I*
leave for you, not a lock you may pick, and writing one to unblock yourself is the move this whole
mechanism exists to prevent.

## Every other push: the guardrail is the only reader

`Bash(git push:*)` is an allow rule in `settings.base.json` (2026-12-31). A command that begins
`git push` meets no prompt and no auto-mode classifier: the guardrail alone judges it. A headless
test on Claude Code 2.1.358 showed that the hook's ask beats an allow rule, in default mode and in
auto mode; the allow rule exists only because that test holds. So the hook now covers what the
classifier used to:

| The push | Verdict |
|---|---|
| New commits to a branch that is not main | passes; recorded as `push:branch` |
| `--force-with-lease` on such a branch, in a **claude** or **solo** repo | passes; recorded as `push:rewrite` |
| The same in a **human** repo, or with nobody in the session | asks |
| `--force`, `-f`, `+branch`, `--delete`, `:branch`, `--mirror`, `--prune` | asks, on any branch |
| A URL, a path or an expanded word as the destination; `--repo` | asks |
| A word with a brace or a wildcard (`{a,b}`, `refs/heads/*`) | asks |
| `$'…'` quoting, or a redirect attached to a word (`main>/dev/null`) | asks |
| `--receive-pack` / `--exec`; `git -c … push` | asks |
| A push option that makes the server merge (`merge_request.merge_when_pipeline_succeeds`) | asks |
| Lands on main | the three answers above |

A push that names no branch lands on the current one. A redirect names none, and neither does an
option's value: `git push origin 2>&1 | tail` and `git push -o ci.skip origin` on main are pushes of
main. Until 2027-01-01 the `2>&1` and the `ci.skip` were read as names, and both pushes passed.

A push is read twice: as the words git gets, and cut at blanks alone, which was the only reading
until 2027-01-01. It is free only when both readings say so. Some false alarms of the old reading
stay for that reason: a quoted remote (`"origin"`), a quoted `-C` directory, and `> "$LOG"` after a
push all ask in a repo with someone else's commits. A heredoc is read three ways (today's reading,
the old one, and with no body at all) and the strongest answer stands. Taking a reading away needs
a reviewed change: each rewrite of a reading lost a case that the reading before it caught.

Two limits, known and left (second security read, 2027-01-01). The scan of a command stops at its
first ask: `git push origin main; rm -rf /` asks, it is not denied. More pushes ask now, so a push
hides a later deny more often than before. Text nested more than about 490 levels (`$($(…))`) asks
as too deep to read; before, the limit was about 985.

`~/.claude/bin/waived` prints every push that passed. With nobody in the session, a push whose
record cannot be written asks instead. A push spelled another way (`git -C DIR push`, a push inside
a script) matches no allow rule: the guardrail reads it first and the classifier second, as before.

To re-run the test that the allow rule rests on after a Claude Code upgrade:
`python3 ~/.claude/bin/hook-beats-allow` (six short headless runs; it prints HOLDS or DOES NOT HOLD).

**Still gated in a Claude-origin repo:** force-push anywhere, a push that *triggers* something
outward (deploy, package publish, release workflow, Pages), and any repo with another collaborator or
a downstream consumer. Origin lifts "whose history is this," not "who feels it" — which is why this
setup's own two repos are recorded `human` despite Claude having started both.
