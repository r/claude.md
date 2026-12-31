---
description: Save state so I can quit — commit, land what may land, and write down the next step. Use when the owner says "save state", "we're done for now", "wrap up", or "so I can quit".
---

I am about to leave this session. Leave it so that `/resume`, in a new session, needs nothing else.
**Do the saving. Ask nothing.**

1. **Finish or park the work in flight.** A half-made edit is finished or reverted; say which.
2. **Commit.** Gate green: commit code, tests and docs together, on the branch. Gate red: commit
   nothing and say what fails. Before the commit, read the docs this work touched: a line that is
   now false is fixed in the same commit. This is the one docs check; no hook reminds any more.
3. **Land only green work** within the global and project gates. Check `~/.claude/bin/repo-origin`.
   Queue uncertain or gated pushes, including unattended solo mainline pushes. Never publish a mirror
   without approval. Do not push after a failed check.
4. **Write the state where `/resume` reads it:** the continuity doc the repo already has
   (`STATUS.md`, `docs/STATUS.md`, `RUNBOOK.md`); if it has none, `STATUS.md` at the root. Four
   things: what we were doing, the last thing completed, the next step as the exact command or file
   to open, and anything risky or half-done. Link the run plan and journal. Keep the handoff short. Outside a
   repo, write the same four things to a memory note for this directory.
5. **Background work.** List what is still running (a `corral request --wait`, a build, a loop) and
   what happens to each when this session ends.
6. **Memory.** Save only what matters in other sessions: a decision I made, a correction I gave, a
   fact about a machine. Task state is step 4, not memory.
7. **Tell me**, in five lines or fewer: the commit (hash, branch, pushed or not), where the state
   is, the next step, what is queued for me, what is still running.
