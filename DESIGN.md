---
name: Countersign
description: Governed automation for vendor risk onboarding. The reviewer dashboard.
colors:
  hema: "#3b2a5c"
  hema-2: "#4b3a70"
  hema-line: "#5a4a7e"
  hema-text: "#e4ddf0"
  hema-muted: "#c9bfdc"
  hema-wash: "#e7e0f2"
  hema-ring: "#6a5893"
  ramp-track: "#eceaf1"
  glass: "#f6f7f9"
  sheet: "#ffffff"
  sheet-2: "#faf9fc"
  ink: "#1c1a22"
  ink-2: "#55506a"
  rule: "#dcdae3"
  field: "#c8c4d4"
  control-edge: "#8a849c"
  eosin: "#a8325a"
  eosin-ink: "#3a1726"
  eosin-from: "#8a2a4b"
  eosin-wash: "#f9e3ea"
  eosin-line: "#ecbccb"
  low: "#1f6b45"
  medium: "#6b5a00"
  high: "#9a4f00"
  critical: "#9b1c3a"
  refused: "#9b1c3a"
  refused-wash: "#fdecef"
  refused-line: "#f0b3c0"
typography:
  headline:
    fontFamily: "Source Sans 3, Segoe UI, system-ui, sans-serif"
    fontSize: "25px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.015em"
  title:
    fontFamily: "Source Sans 3, Segoe UI, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 700
  body:
    fontFamily: "Source Sans 3, Segoe UI, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tnum"
  label:
    fontFamily: "Source Sans 3, Segoe UI, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
  data:
    fontFamily: "Roboto Mono, ui-monospace, monospace"
    fontSize: "0.92em"
rounded:
  radius: "6px"
components:
  button-primary:
    backgroundColor: "{colors.hema}"
    textColor: "{colors.sheet}"
    padding: "9px 18px"
  button-primary-hover:
    backgroundColor: "{colors.hema-2}"
  button-secondary:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    padding: "9px 18px"
  stain:
    backgroundColor: "{colors.eosin-wash}"
    textColor: "{colors.eosin-ink}"
    rounded: "{rounded.radius}"
    padding: "12px 16px 14px"
  tier-mark-critical:
    textColor: "{colors.critical}"
---

# Design System: Countersign

## Overview

**Creative North Star: "The Signed-Out Case"**

The dashboard reads like a pathology case report. A reviewer opens a case, reads what came in, reads exactly what will go out, and signs it out at the bottom. The look draws on lab case reports and histology staining as a visual idea: a hematoxylin violet rail for the system's structure, a cool glass-white ground, one dark ink for everything the system says, and an eosin pink stain for text that came from outside the company.

It is not an admin template: no KPI tiles, no floating cards, no console styling. Information sits in hairline-ruled modules with small headers.

**Key Characteristics:**
- One stylesheet (`src/countersign/web/static/countersign.css`), server-rendered templates, no JavaScript.
- Colour carries meaning (structure, outside text, tier state), never decoration.
- Dense, ruled and flat.

## Colors

A violet shell, a near-white ground, one ink, and two reserved stains of meaning.

### Primary
- **Hematoxylin** (`--hema`, #3b2a5c): the rail, primary buttons, links, focus rings, the current tab and the rule above the decision controls. `--hema-2` is its hover; `--hema-wash` is the text selection; the synthetic-data stamp is hematoxylin text in a `--hema-ring` edge; `--hema-ring` is the inset ring on the current rail link.

### Neutral
- **Glass** (`--glass`) is the page ground; **Sheet** (`--sheet`) is every module, with **Sheet 2** (`--sheet-2`) for table heads, row hover and the outgoing payload's head. **Ramp track** (`--ramp-track`) is the unfilled part of a signal ramp. **Ink** (`--ink`) is system text; **Ink 2** (`--ink-2`) is secondary text. **Rule** (`--rule`) draws hairlines; **Control edge** (`--control-edge`) outlines inputs and secondary buttons.

### Stain and state
- **Eosin** (`--eosin`, `--eosin-ink`, `--eosin-from`, `--eosin-wash`, `--eosin-line`): text from outside the company.
- **Tiers** (`--low`, `--medium`, `--high`, `--critical`), drawn on the sheet or the glass with no fill of their own, and **Refused** (`--refused`, same values as critical) for refusals.

### Named Rules
**The Outside Text Rule.** Eosin pink marks text from outside the company (email sender, subject, body, and outside values inside audit details) and nothing else.

**The State Not Decoration Rule.** Tier colours appear only where they report a tier. They are never used for emphasis, charts or ornament.

**The Contrast Floor Rule.** `tests/test_web_app.py::test_the_palette_meets_wcag_aa` checks text pairs at 4.5:1 and the control edge against white at 3:1. A new colour pair joins that test.

## Typography

**Body Font:** Source Sans 3, for everything. **Data Font:** Roboto Mono, only for reference numbers (VR-0001, A-0001) and audit action codes. Both are self-hosted woff2 files under `static/fonts/` with their OFL licences beside them. Numbers use tabular figures throughout.

### Hierarchy
- **Headline** (700, 25px, 1.2, -0.015em): page and case titles.
- **Title** (700, 16px): section and half titles; sub-titles at 15px.
- **Body** (400, 15px, 1.5): running text; ledgers and facts at 14.5px.
- **Label** (13 to 14px, `--ink-2`): metadata, table heads, notes.

**The Data Face Rule.** Roboto Mono is for data a person might copy or match. Never for headings, labels or prose.

## Layout

A 224px violet rail and a fluid page. At 860px and below the rail becomes a wrapping band across the top and page padding drops from 32px to 18px. The decision screen splits into two equal halves ("What came in", "What will go out"); at 1100px and below they stack. Wide ledgers scroll inside their own box on narrow screens.

**The Sign-Last Rule.** The decision controls always come after everything they sign for: the stain, the facts, the signals and the exact outgoing payload. Nothing places Approve above or beside unread content.

## Elevation & Depth

Flat. The only shadow is a 1px inset ring (`--hema-ring`) marking the current rail link. Depth comes from the glass ground against white sheets and from hairline rules.

## Shapes

One radius (`--radius`, 6px) for modules; controls use 5px, the synthetic-data stamp 2px. Tier marks and counts have no box at all. Borders are 1px; the decision block is topped by a 2px hematoxylin rule. Notices are full tinted boxes, never a stripe down one side.

## Components

- **Rail** (`.rail`, `.rail-links`, `.rail-count`, `.who`): navigation, queue count, signed-in principal and sign-out.
- **Case head** (`.case-head`, `.accession`, `.case-meta`, `.tier-block`): accession line, title, proposer, status, policy, tier.
- **Stain** (`.stain`, `.stain-from`, `.stain-body`): the email as received. In tables it shrinks to `.outside-inline`.
- **Facts** (`.facts`, `.fact`, `.fact-missing`): hairline modules. A missing fact reads "Not stated" with "Scored as risky" beneath it, in ink, never in eosin.
- **Signals** (`.signals`, `.signal`, `.ramp`): one row per signal with an inline SVG magnitude ramp.
- **Outgoing** (`.outgoing`, `.outgoing-head`, `.outgoing-body`): the email or ticket exactly as it will be sent.
- **Countersign** (`.countersign`, `.settle`): note, Reject (secondary), Approve (primary), terms.
- **Tier mark** (`.tier`, `.grade`, `.tier-word`, `.tier-none` for "Not assessed"): four ticks filled to the tier's grade, then the tier word, both in the tier's ink.
- **Census** (`.census`, `.census-list`, `.census-total`): open requests by tier as a ruled results table, counts set right in tabular figures, the total under an ink rule.
- **Ledger** (`.ledger`), **tabs** (`.tabs`: links on a rule, the current one underlined in hematoxylin, each with its count), **history** (`.history`), **notices** (`.notice`, `.notice-refused`), **door** (`.door-form`) and **problem** pages.

**The Grade Rule.** A tier is graded, not badged: one tick for LOW up to four for CRITICAL, beside its word. The order reads from the ticks alone, without colour, and a column of tiers reads as a scale. Never put a tier, a status or a count in a filled pill or a tile.

**The One Ramp Rule.** Every signal is drawn on one fixed scale, set to the largest single signal (`RAMP_MAX` in `views.py`), so a bar's length means the same points on every screen.

**The One Label Rule.** When every row on a page is synthetic, the page carries one "Synthetic sample data" label (`.synthetic-note`). Per-row `.tag-synthetic` stamps appear only when real and synthetic rows are mixed.

## Do's and Don'ts

### Do:
- **Do** draw new charts as inline SVG styled from the stylesheet. The Content Security Policy has no script source and allows styles only from `'self'`.
- **Do** mark every missing fact "Not stated" and "Scored as risky". Unknown is risky.
- **Do** pair every tier colour with its tier word, so state never rests on colour alone.

### Don't:
- **Don't** add JavaScript or inline `style` attributes. The CSP blocks both.
- **Don't** use eosin for warnings, missing facts or emphasis.
- **Don't** load fonts from a third party.
- **Don't** add drop shadows, KPI tiles, filled status pills or a second accent colour.
