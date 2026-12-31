---
name: homelab
description: TEMPLATE, fill it in. Your own infrastructure, the hosts and how they connect, and the safe-change protocol. Load BEFORE any ssh, Docker, compose, systemd, NFS, storage, DNS or reverse-proxy work on a machine you run, and before you propose a change to one.
---

# Your infrastructure — TEMPLATE

> Fill in your own hosts and topology; the installer never overwrites this file once you have
> changed it. The safe-change protocol below needs almost no change. **Never put credentials in
> this file: say where they live.**

## First
- Say which host you are on before any command that changes something.
- Inspect the current state before a change that is hard to reverse, and say it back.
- A change to live infrastructure goes through the safe-change protocol below, one reviewed step
  at a time. It is prepared, backed up and queued; it never runs in a loop.

## Hosts (fill in your own)

Keep a table so the agent (and you) always know what's what. Example shape:

| Host | Address | Role |
|------|---------|------|
| `<host-a>` | `<addr>` | e.g. primary Docker host — config source of truth in `<path>` |
| `<host-b>` | `<addr>` | e.g. second resolver / replication target |
| `<gateway>` | `<addr>` | e.g. router/firewall — VLANs, DNS |

**Facts here drift. Verify against the live host before you rely on them.**

## The safe-change protocol (networking, firewall, storage, DNS, containers)

This is the spine. For any change to live infrastructure:

**Auto mode is the default everywhere else; it stops at this heading.** Nothing below relaxes because
nobody's watching — real people depend on this infrastructure, the "checker" is production, and
rollback isn't `git reset`. A hands-off session does not get to apply infra changes on its own: it
prepares them, and the applying step goes to the approvals queue (`NEEDS-APPROVAL.md`) with its backup
and rollback already written. Self-hosted infra is also never pre-release, so that carve-out can't
reach here either.

1. **Discover current state first, and say it back.** For firewall/routing, analyze the actual
   traffic flows before proposing anything. Ground the change in what's really there, not what you
   assume.
2. **Propose the most minimal change** that meets the goal. Keep everything else behaving identically.
3. **Default to reversible + observe-only.** New firewall rules start in logging mode; behavior
   changes are a *separate, explicit* step. Back up any config you replace (timestamped) and state
   the exact rollback before touching anything.
4. **No unattended flips.** If something is meant to be reviewed "in a week," set it up so it's inert
   until you come back — never a timer that changes behavior or fills a disk on its own.
5. **Say which host you're on** before any mutating command. (The `session_start` hook and status
   line help; `hostname` confirms.)
6. **Prefer supported config integrations over hacks;** never defeat protections (cert pinning, 2FA).
7. **For a non-trivial change, get a fresh-eyes pre-flight review** — delegate to the
   **infra-reviewer** agent. It checks blast radius, reversibility, host-correctness, and the
   "how do we know we got it right" verification steps *before* you apply.

## Why infra never loops

The autonomy slider (see the `loops` skill) runs *hot* for software because rollback is `git reset` and a
gate catches regressions. Infra is the **cold** end: its "checker" is production, and a bad step can
take down DNS, the network, or storage for everyone. So infra changes go through this protocol —
one reviewed, reversible, observe-first step at a time — and are **never** put in an autonomous loop.

## Intent maps (optional but worth it)

For anything with non-obvious policy — a firewall, VLAN layout, DNS design — keep a short document of
the *intent* (the "why"), separate from the live config (the "what"). When you later change a rule,
the intent map tells you whether the change respects the original design or quietly breaks it. Point
the infra-reviewer at it so it can flag contradictions with stated policy.
