---
name: networking
description: TEMPLATE, fill it in. Your network, the VLANs, firewall zones, routes, DNS records and VPN. Load BEFORE any change to a firewall rule, a VLAN, a route or a DNS record, together with the homelab skill.
---

# Your network — TEMPLATE

> Fill in your own map; the installer never overwrites this file once you have changed it.
> **Never put credentials in this file: say where they live.**

## First
- A network change can lock you out. Before you start, know the way back in: the out-of-band path
  and the exact rollback.
- A new firewall rule starts in logging mode. Turning it on is a separate step.
- Change one thing at a time, and test from both sides of it.

## The map (fill in your own)

| Network | VLAN | Subnet | What lives there | May reach |
|---------|------|--------|------------------|-----------|
| `<trusted>` | `<id>` | `<subnet>` | e.g. laptops, the servers | everything |
| `<devices>` | `<id>` | `<subnet>` | e.g. cameras, speakers | the internet, one named service |
| `<guest>` | `<id>` | `<subnet>` | visitors | the internet only |

## Firewall intent (fill in your own)

Write the *why* of each zone rule in a sentence, apart from the live rules. A later change is
checked against this intent, not against the rules as they happen to stand.

## DNS (fill in your own)

Where the records live, which resolver is the source of truth, how a second resolver gets its
copy, and how to check a record from a client after a change.
