---
name: ui-craft
description: The quality floor and the check for anything a person looks at. Load BEFORE building or changing a page, a screen, a view, a component, a form, a table, a dashboard, a modal, an empty or error state, CSS or a layout, a SwiftUI or AppKit view, or the interface of an internal tool. Load it also before calling such work done. It holds the numeric floor, the states every screen needs, the looks to refuse, and the capture-and-review step. Not for charts (use dataviz) and not for a Claude Design canvas (use design-loop).
---

# UI craft: the floor and the check

Anthropic's `frontend-design` skill sets direction (subject, palette, type, one bold choice). This
skill is the floor under it and the check after it. Where the two differ, the brief wins, then this
floor. `frontend-design` says to confirm the subject with the client: in a walk-away run, pick it
yourself and log the pick.

## First

1. **Name the mode before anything else.** *Operate*: an app screen or an internal tool. Precision,
   known patterns, dense where the work is dense, no hero, no marketing voice. *Persuade*: a landing
   page. *Read*: docs or long text. Most of my work is Operate.
2. **Done means you looked.** Capture the changed screen, run the measurements, and get one
   fresh-eyes verdict (the last section). Code that compiles is not evidence of a screen.
3. Use the project's own tokens, components and patterns before any new one. A `DESIGN.md` or a
   design canvas in the repo outranks this file.

## The floor (web)

- **Contrast:** 4.5:1 for text, 3:1 for large text and for the edges of controls.
- **Type:** body 16 px or more; line length 45 to 75 characters; line height 1.4 to 1.6 for body,
  1.1 to 1.3 for headings; `text-wrap: balance` on headings; tabular numerals in tables and data.
- **Space:** one scale (4, 8, 12, 16, 24, 32, 48, 64). More space above a heading than below it.
  Related things sit closer than unrelated things. Align to a grid: no stray pixel offsets.
- **Targets:** 44 px on touch; 24 px at least for a pointer. Never two targets closer than 8 px.
- **Width:** no horizontal scroll at 390 px. Tables scroll inside their own box or reflow.
- **Keyboard:** every control reachable, focus visible, order follows the page. `Esc` closes what opened.
- **Motion:** 100 to 150 ms for feedback, 150 to 300 ms for a change of state, exit faster than
  entrance, and a `prefers-reduced-motion` path. One authored moment per screen at most.
- **Dark and light** both work when the project has both.

## States: every screen has all of them

Default, hover, focus, active, disabled, loading, empty, error, and long or missing content (a
300-character name, zero rows, 10,000 rows). An empty state names the next action. An error names
what went wrong and the fix; it does not apologize. A slow action shows progress within 400 ms.
A destructive action can be undone or asks once, in the words of the action.

## Refuse, unless the brief asks for it (list dated 2026-12)

Purple-to-blue gradients. Gradient text. Cream background with a serif and a terracotta accent.
Near-black with one acid accent. A grid of identical rounded cards with icons. Cards inside cards.
An ALL-CAPS eyebrow above each heading. `01 / 02 / 03` on things that are not a sequence. A strip of
big invented numbers. Emoji as icons. A colored stripe down the side of a card. Glow shadows. Glass
blur as decoration. A fade-up on every section. One word of a headline in another style. Centered
everything. In Operate mode also: a hero, a tagline, a testimonial.

## Words on the screen

A control names what it does ("Save changes", not "Submit"). One name for one action through the
whole flow. Sentence case. No invented numbers, quotes or claims: real content, or content plainly
marked as sample.

## Native Mac and iOS

Read `native.md` in this folder before any SwiftUI or AppKit view. It has the platform floor and the
build, launch and capture commands.

## The check, before "done"

1. **Capture.** Web: 1440×900 and 390×844, the changed screen in its main states. Native: see
   `native.md`. A blank, loading or wrong capture is not evidence: capture again.
2. **Measure (web).** Run `measure.js` from this folder in the page through the browser tool, at
   both widths. It returns JSON: overflow, contrast, small text, long lines, heading order, small
   targets, missing names. Fix each item or say why it stands. Read the console: no errors.
3. **Review.** Start the `ui-reviewer` agent with the brief, the mode, the capture paths and the
   measure output. It answers `ship`, `fix` or `recapture`, with at most eight ordered fixes.
4. **Fix in one batch, capture again, review once more.** Two rounds at most. Then record the
   verdict and what stands, and go on. Do not loop on taste.

Record in the commit body: the capture paths, the measure summary, the verdict.

Sources of the ideas, rewritten here: Anthropic `frontend-design` (the defaults to refuse, words on
the screen), Impeccable (the craft floor, surface modes, the fresh reviewer with a verdict word), UI
UX Pro Max (the review agent's shape), Taste Skill (test a skill against a strong plain prompt).
