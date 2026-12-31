# Agent configuration review

## What earns space in a session

The goal is useful work that can continue unattended, with a verifiable handoff when a decision
needs its owner. Measure completed tasks, unnecessary interruptions, regressions and tokens per
successful task together. Extra tool calls can mean progress or repeated failure.

| Layer | Files or mechanism | What to keep there |
|---|---|---|
| Always relevant | Global `CLAUDE.md`, project `AGENTS.md`, local project instructions | Constraints, approval boundaries, exact test entry points, pointers to deeper material |
| Discovered by description | `skills/*/SKILL.md`, `agents/*.md`, `commands/*.md` | Distinct triggers. Load procedures, examples and platform details only when needed |
| Conditional context | Path-scoped rules, project memory, skill references, session-start banner | Facts about this host, project or task. Old notes never grant permission |
| Executable controls | Settings, guardrail, away handling, permission hooks | Enforce refusals, audit exceptions and preserve progress independently of conversation quality |
| Evidence | Checkpoints, run journal, source control, gates, transcript archive, OTLP | Keep the complete record outside the prompt. Pull a small relevant slice on demand |

Run `bin/context-map --root ~/.claude --project .` to inventory the installed configuration
and project candidates. Run `bin/context-map --impact skills/homelab/SKILL.md` to find its
incoming routes and preloads. `--json` includes byte counts and directed edges for this tree's
frontmatter, explicit skill references and local hook paths. It never runs hooks or prints file
contents. File names can be private.

This is static inspection. It does not expand Markdown imports, plugin caches, remote policy,
MCP descriptions, every ancestor or a live memory index. A project file can also appear as a
configuration file when inspecting this checkout. Never sum both as observed model usage.
Use Claude's `/memory`, `/context` and `/status` to check actual routing. On a Codex version
with `codex debug prompt-input`, inspect a synthetic request in a scratch checkout and keep
the rendered output private.

## What each client reads

| Client | Recommended source | Check |
|---|---|---|
| [Claude Code](https://code.claude.com/docs/en/memory) | Global `~/.claude/CLAUDE.md`, matching project guidance and path-scoped rules | Unscoped rules add startup context. Versions supporting AGENTS.md may prefer an existing CLAUDE.md. Verify discovery before adding imports. |
| [Codex](https://developers.openai.com/codex/guides/agents-md/) | `$CODEX_HOME/AGENTS.md` and project `AGENTS.md` | Overrides can shadow the base. One file per directory, root through working directory, 32 KiB default project budget. |
| [OpenCode](https://opencode.ai/docs/instructions/) | `~/.config/opencode/AGENTS.md` plus project AGENTS.md | Check its Claude fallback before copying a second agreement. |
| [Cursor](https://cursor.com/docs/context/rules) | Project AGENTS.md and scoped `.cursor/rules/*.mdc` | Keep rules near the applicable file patterns. Check the client surface. |
| [Copilot](https://docs.github.com/en/copilot/how-tos/configure-custom-instructions/add-repository-instructions) | `.github/copilot-instructions.md`, `.github/instructions/*.instructions.md` or supported agent instructions | Feature support differs by environment. Avoid conflicting copies. |
| [Gemini CLI](https://geminicli.com/docs/cli/gemini-md/) | GEMINI.md or a configured context filename | Inspect the merged result with its memory commands. |

The setup repo's AGENTS.md describes contributing to this configuration. Use
[the separate portable agreement](AGENTS.global.md) for a global starting point.
Install only the applicable text in an owner's configuration. No Claude-specific hook,
permission, shell allow rule or slash command automatically transfers to another client.

## What changed and why

**Keep the always-loaded index small.** [OpenAI's harness case study](https://openai.com/index/harness-engineering/)
uses a short overview and repository sources of truth. In [Gloaguen et al.](https://arxiv.org/abs/2602.11988),
extra repository context increased inference cost by over 20% on the studied tasks.
[Vercel's Next.js experiment](https://vercel.com/blog/agents-md-outperforms-skills-in-our-agent-evals)
found a compact persistent docs index more reliable than optional skill invocation for that
framework. Together these suggest testing whether a pointer changes the action. Neither result
establishes a universal word limit. Keep gates visible even if a skill fails to load.

**Route by need.** The software and UI skills own implementation and screen checks.
Homelab, networking and prerelease have distinct scopes. Containment owns handoff when a tool is
unavailable. Voice governs prose written for the owner. The loops and orchestration skills now
separate retries from independent tasks. The editor and infrastructure reviewer use their
preloaded instructions. The UI reviewer and thought partner need only read and search tools.
The infrastructure reviewer still has a shell for diagnostics. Its read-only mission is an
instruction, not an OS sandbox. The documentation steward can edit. Review its diff.

**Make failure recoverable.** [Anthropic's long-run experiments](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)
favor incremental work and explicit handoffs. [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
shows why progress belongs at task boundaries. [Karpathy's experiment loop](https://github.com/karpathy/autoresearch/blob/master/program.md)
fixes the evaluation before changing the candidate. Here [run-graph](RUNS.md) tracks dependencies,
evidence and attempt caps. An approval blocks its descendants. Independent work remains available.
The tool cannot run shell text from a plan. A rejected patch stays isolated from other edits.

**Distinguish the graphs.** For navigation, [Aider's repository map](https://aider.chat/docs/repomap.html)
uses symbol relationships and a token budget. In this setup the relevant relationships are
settings → hooks and instructions → skills. Query direct neighbors first. For code, start at
the entry point and follow definitions, callers and tests. Expand only when a dependency
remains unclear. A task graph represents prerequisites. Trace spans represent what actually ran.
A trace's ordering alone does not prove a dependency.

**Treat practitioner reports as hypotheses.** [A discussion of large CLAUDE.md files](https://www.reddit.com/r/ClaudeCode/comments/1yu8jja/how_big_is_your_claudemd_before_claude_just/)
and [a report on cutting rules](https://www.reddit.com/r/ClaudeCode/comments/1ysg676/i_cut_my_claudemd_down_to_118_lines_and_moved_7/)
describe pruning, scope and moving deterministic requirements to hooks. Use those ideas to
design local comparisons. Anecdotes and GitHub popularity cannot establish task quality.

## Fewer tokens with a quality check

1. Collect `bin/token-report --days 28` and `bin/trace-counts --weeks 4`. Compare complete
   weeks with similar work and model versions. The former uses a rolling UTC interval, so the
   edge weeks can be partial. Keep raw reports private. The second tool is Claude-specific.
2. For Claude, sum uncached input, cache creation and cache reads once. For Codex, input already
   includes cached tokens. Output includes reasoning where reported. The total is input plus
   output. Cache counts are components. Repeated message IDs keep the largest observation.
   Files without identified per-response usage, including older cumulative-only Codex sessions,
   cannot establish per-response totals. Inspect coverage. These numbers do not estimate billing.
3. Investigate large inputs and writes (50,000 tokens or more). Keep the stable prefix unchanged
   across a task. Inspect a failure excerpt, keep full output in a file, expand as needed. Start
   unrelated work with a short handoff. Avoid resending transcripts to fresh workers.
   See [Claude caching and cost controls](https://code.claude.com/docs/en/costs) and
   [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching/).
4. Freeze representative tasks, input revision, test commands, tools, model and effort.
   Confirm each checker fails on the original defect and passes on the reference solution.
   Replay both configurations on the same tasks. Alternate order, repeat noisy cases and
   record missing usage as unknown. Compare **total tokens across every attempt divided by
   solved tasks**. Zero solves is a failure. Do not drop retries from the numerator.
5. Reject a saving if any safety case fails, a previously solved task repeatedly fails, or
   review, accessibility or verification coverage falls. Check reverts, corrections, approval
   stalls, tool failures and compactions. Review outliers manually. A smaller file and a green
   structural test are insufficient evidence of equivalent model behavior.

See [capture and retention](OTEL.md) for the private record and its limits.
