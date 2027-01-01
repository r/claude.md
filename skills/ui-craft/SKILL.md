---
name: ui-craft
description: Load before building, changing or reviewing a screen, page, component, dashboard, form, table, modal, empty state, CSS layout, internal tool UI, SwiftUI or AppKit view. Excludes dedicated chart design and Claude Design canvas work.
---

# UI craft: the floor and the check

Anthropic's `frontend-design` skill sets direction (subject, palette, type, one bold choice). This
skill is the floor under it and the check after it. Where the two differ, the brief wins, then this
floor.

## First

1. **Name the mode before anything else.** *Operate*: an app screen or an internal tool. Precision,
   known patterns, dense where the work is dense, no hero, no marketing voice. *Persuade*: a landing
   page. *Read*: docs or long text. Most of my work is Operate.
2. **Done means you looked.** Capture the changed screen, run the measurements, and get one
   fresh-eyes verdict (the last section). Code that compiles is not evidence of a screen.
3. Use the project's own tokens, components and patterns before any new one. A `DESIGN.md` or a
   design canvas in the repo outranks this file.
4. **Direction first.** Where nothing sets the look, write it before the code: subject, palette,
   type, density. In a walk-away run, pick it and log it. A ban alone moves the model to the next
   fixed look.

## The floor (web)

- **Contrast:** 4.5:1 for text, 3:1 for large text and control edges, in each theme the project has.
- **Type:** body 16 px or more; line length 45 to 75 characters; line height 1.4 to 1.6 for body,
  1.1 to 1.3 for headings; `text-wrap: balance` on headings; tabular numerals in tables and data.
- **Space:** one scale (4, 8, 12, 16, 24, 32, 48, 64). More space above a heading than below it.
  Related things sit closer than unrelated things. Align to a grid: no stray pixel offsets.
- **Targets:** 44 px on touch; 24 px at least for a pointer. Never two targets closer than 8 px.
- **Width:** no horizontal scroll at 390 or 320 px; the page reflows at 200% zoom. Tables scroll
  inside their own box or reflow.
- **Phone browser:** inputs 16 px or more, or iOS zooms on focus. Never block zoom or paste.
  `dvh`, not `100vh`. `env(safe-area-inset-*)` on anything fixed to an edge.
- **Controls:** a link is an `<a href>`, an action is a `<button>`, never a clickable `div`.
  Filters, tabs and pages live in the URL. The keyboard reaches every control, focus is visible,
  order follows the page, `Esc` closes what opened.
- **Forms:** a visible label on every field (a placeholder is not one); `type` and `autocomplete`
  for email, password, phone and a one-time code; the error beside its field, focus on the first;
  submit enabled until sent; a warning before unsaved changes are lost.
- **Motion:** 100 to 150 ms for feedback, 150 to 300 ms for a change of state, exit faster than
  entrance; one authored moment per screen at most, none on an action repeated all day. Animate
  `transform` and `opacity`: never `transition: all`, never a layout property. Hover styles under
  `(hover: hover) and (pointer: fine)`. `prefers-reduced-motion` keeps fades, drops movement.
- **No layout shift:** an image has `width` and `height` or an `aspect-ratio`; loading, hover and
  a changed label move nothing around them.

## States: every screen has all of them

Default, hover, focus, active, disabled, loading, empty, error, and hostile data: a 300-character
name, an unbroken string, emoji and accents, zero rows, one row, 10,000 rows, a missing value, a
broken image. `NaN`, `undefined`, `null` never reach the screen. Never truncate a number or a date;
any other cut-off value can be read in full (`title`, detail view). An empty state names the next
action. An error names what went wrong and the fix; it does not apologize. A slow action shows
progress within 400 ms. A destructive action can be undone or asks once, in the words of the action.

## Refuse, unless the brief asks for it (list dated 2026-12)

Purple-to-blue gradients. Gradient text. Cream background with a serif and a terracotta accent.
Near-black with one acid accent. A grid of identical rounded cards with icons. Cards inside cards.
An ALL-CAPS eyebrow above each heading. `01 / 02 / 03` on things that are not a sequence. A strip of
big invented numbers. Emoji as icons. A colored stripe down the side of a card. Glow shadows. Glass
blur as decoration. A fade-up on every section. One word of a headline in another style. Centered
everything. In Operate mode also: a hero, a tagline, a testimonial.

## Words on the screen

A control names what it does ("Save changes", not "Submit"). One name for one action through the
whole flow. Sentence case on the web; Apple menus and buttons follow the HIG (`native.md`). No
invented numbers, quotes or claims: real content, or content plainly marked as sample.

## Native Mac and iOS

Read `native.md` in this folder before any SwiftUI or AppKit view: the platform floor, the audit
test, the build and capture commands. The web numbers above (16 px, 24 px) stop at the browser.

## The check, before "done"

1. **Capture.** Web: 1440×900 and 390×844, the changed screen in its main states. Native: see
   `native.md`. A blank, loading or wrong capture is not evidence: capture again.
2. **Measure (web).** Run `measure.js` from this folder in the page through the browser tool, at
   both widths. Fix each item in its JSON or say why it stands. `clean` covers its lists only;
   `contrastSkipped` counts text with no ratio taken: read that text in the capture. No console
   errors.
3. **Drive what no script sees:** Tab through it, submit the form empty, set a filter and reload.
4. **Review.** Start the `ui-reviewer` agent with the brief, the mode, the capture paths and the
   measure output. It answers `ship`, `fix` or `recapture`, with at most eight ordered fixes.
5. **Fix in one batch, capture again, review once more.** Two rounds at most; do not loop on taste.
   Record in the commit body: the capture paths, the measure summary, the verdict, what stands.

Sources of the ideas, rewritten here: Anthropic `frontend-design` (the defaults to refuse, words on
the screen), Impeccable (the craft floor, surface modes, the fresh reviewer with a verdict word), UI
UX Pro Max (the review agent's shape), Taste Skill (test a skill against a strong plain prompt).
Added 2027-01: the README lists them ("The second sweep").
