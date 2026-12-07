---
name: em-toolkit
description: Track and Trigger. Team health, planning and VP comparison pages read as one observation sheet inside an aubergine shell.
colors:
  shell: "#3b2340"
  shell-ink: "#f7f1f6"
  shell-muted: "#d6c6d3"
  shell-line: "#57395d"
  bg: "#f5f2ea"
  surface: "#fffefb"
  line: "#e3ded2"
  line-strong: "#cfc8b8"
  muted: "#535b58"
  text: "#1c2422"
  red: "#a8231b"
  red-soft: "#f6dbd3"
  amber: "#7d4b00"
  amber-soft: "#f7ebcc"
  green: "#2e6b42"
  green-soft: "#e3efe6"
  grey: "#535b58"
  range-1: "#eeeae0"
  range-2: "#ddd7ca"
  range-3: "#c9c1b1"
  range-4: "#ada493"
  range-edge: "#847b6b"
  score-red-ink: "#8a1c15"
  score-amber-ink: "#5e3800"
  shell-dark: "#2a1830"
  bg-dark: "#121412"
  surface-dark: "#1a1d1b"
  line-dark: "#2b302d"
  line-strong-dark: "#3c423e"
  muted-dark: "#a7aeaa"
  text-dark: "#e9ebe7"
  red-dark: "#ff8a80"
  red-soft-dark: "#4a1d19"
  amber-dark: "#e8b04a"
  amber-soft-dark: "#4a3d14"
  green-dark: "#7cc49a"
  rail-mark-red: "#ff9b8f"
  rail-mark-amber: "#f2c25c"
  rail-mark-green: "#8fd3a9"
typography:
  display:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "3rem"
    fontWeight: 800
    lineHeight: 1.08
    letterSpacing: "-0.025em"
  headline:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "2.25rem"
    fontWeight: 800
    lineHeight: 1.1
    letterSpacing: "-0.02em"
  title:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.01em"
  figure-hero:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "3.5rem"
    fontWeight: 800
    lineHeight: 1
    letterSpacing: "-0.02em"
    fontFeature: "tnum"
  figure-row:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.75rem"
    fontWeight: 800
    lineHeight: 1.1
    fontFeature: "tnum"
  body:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.5
  meta:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.4
  label:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 700
    lineHeight: 1.5
  figure-plan:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "4.5rem"
    fontWeight: 800
    lineHeight: 1
  rank:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "2.5rem"
    fontWeight: 800
    lineHeight: 1
  display-phone:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "2rem"
    fontWeight: 800
    lineHeight: 1.1
  headline-phone:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.625rem"
    fontWeight: 800
    lineHeight: 1.15
  lead:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.3
  title-phone:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.1875rem"
    fontWeight: 700
    lineHeight: 1.3
  subhead:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 700
    lineHeight: 1.3
  row-name:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 700
    lineHeight: 1.4
  body-small:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.45
  caption:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.4
rounded:
  swatch: "2px"
  tag: "3px"
  control: "4px"
  sheet: "6px"
spacing:
  s1: "4px"
  s2: "8px"
  s3: "12px"
  s4: "16px"
  s5: "24px"
  s6: "32px"
  s7: "48px"
  s8: "64px"
components:
  rail:
    backgroundColor: "{colors.shell}"
    textColor: "{colors.shell-ink}"
    width: "300px"
    padding: "40px 24px 32px"
  rail-entry:
    textColor: "{colors.shell-ink}"
    rounded: "{rounded.sheet}"
    padding: "8px"
    height: "48px"
  score-box-red:
    backgroundColor: "{colors.red-soft}"
    textColor: "{colors.score-red-ink}"
    rounded: "{rounded.control}"
    height: "36px"
    width: "52px"
    padding: "0 8px"
  score-box-yellow:
    backgroundColor: "{colors.amber-soft}"
    textColor: "{colors.score-amber-ink}"
    rounded: "{rounded.control}"
    height: "36px"
    width: "52px"
    padding: "0 8px"
  score-box-calm:
    textColor: "{colors.shell-muted}"
    rounded: "{rounded.control}"
    height: "36px"
    width: "52px"
    padding: "0 8px"
  sheet:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.sheet}"
  sheet-colhead:
    backgroundColor: "{colors.bg}"
    textColor: "{colors.muted}"
    typography: "{typography.label}"
    padding: "10px 16px"
  button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "8px 16px"
    height: "40px"
  control:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "0 8px"
    height: "36px"
---

# Design System: em-toolkit

## Overview

**Creative North Star: "Track and Trigger"**

Every metric is a vital sign on one shared observation sheet. The pages borrow the grammar of a ward observation chart: chart-paper white sheets laid on a warm ground, the same week columns under every row, graded zone tints behind each line, and a trigger score per area. The aubergine shell rail holds the team, the verdict and the jump list, and stays put while the sheet scrolls past it.

The type is large and plain. Atkinson Hyperlegible Next carries everything, from the 3rem verdict to the 12px column labels, with tabular figures wherever a number appears. Space between groups is generous (64px between areas, 72px side padding on desktop); density lives inside the sheet rows, not between them. Colour is reserved for status and for the shell. Everything else is warm neutral.

The system refuses the card-grid analytics dashboard and the stacked-tile page. One sheet per area, one rail per page, one boxed element (the score box).

**Key Characteristics:**
- Aubergine shell rail (300px) on every page; a sticky top strip on phones.
- Chart-paper sheets (surface on warm bg, 1px strong line, 6px corners) with fixed week columns.
- Zone tints behind observation lines follow the rule that judged the metric, on the worse side only: amber-soft near a limit, red-soft past it (XmR limits per period, set limits, DORA medium and low bands, health-check ratings).
- Status is always a shape plus a word: diamond, triangle, dot, dashed ring.
- One typeface, three weights (400, 700, 800), tabular figures throughout.
- Flat: no drop shadows; depth is the shell against the ground and the sheet against the ground.

## Colors

A warm paper neutral ground, an aubergine shell, and four status hues that appear only as marks, tints and status words.

### Primary
- **Aubergine Shell** (shell): the rail background on every page and the what-if controls' `accent-color`. In dark mode it deepens (shell-dark) but stays the one saturated surface on the page.
- **Shell Ink / Shell Muted / Shell Line** (shell-ink, shell-muted, shell-line): rail text, rail secondary text and icons, and the hairline ring on calm score boxes. Hover and current rail entries use white overlays (8% and 14%) rather than new tokens.

### Secondary (status)
- **Trigger Red** (red / red-soft): red status marks, the threshold line on observation charts, error text. red-soft is the trigger zone tint and the background of worse-than-range rows on the VP table.
- **Watch Amber** (amber / amber-soft): yellow status marks and the stale-data banner rule. amber-soft is the watch zone tint (near a limit, a yellow limit band, a medium DORA band, a yellow rating).
- **Steady Green** (green / green-soft): the green mark only. Green status words render in muted text; the dot alone carries the hue.
- **Not-enough-data Grey** (grey): the dashed-ring mark. Same value as muted.

### Neutral
- **Warm Ground** (bg): page background, sheet column-header band, table header band.
- **Chart Paper** (surface): sheets, buttons, controls, details panels.
- **Rule** (line) and **Strong Rule** (line-strong): row separators inside sheets; sheet borders, column-header underline and control borders.
- **Ink** (text) and **Muted Ink** (muted): body and figures; meta lines, ledes, column labels, secondary values.
- **Range ramp** (range-1 to range-4, range-edge): neutral fills for comparison strips, forecast bars, histograms and finish-date markers. range-edge outlines strips and colours the non-final observation points.

### Named Rules
**The Status-Only Hue Rule.** Red, amber and green appear only to state status: marks, zone tints, status words, threshold lines. Charts, bars and decoration use the neutral range ramp.

**The Shell Exception Rule.** Score boxes sit on the shell in both modes, so their trigger and watch fills keep the light tints (red-soft, amber-soft light values) with dedicated dark inks (score-red-ink, score-amber-ink) even in dark mode. The rail verdict marks likewise use lightened fixed hues (#ff9b8f, #f2c25c, #8fd3a9) for contrast on aubergine.

## Typography

**Display Font:** Atkinson Hyperlegible Next (with Atkinson Hyperlegible, system-ui, -apple-system, Segoe UI, sans-serif)
**Body Font:** the same family
**Label/Mono Font:** the same family; one monospace exception for issue keys in the what-if ranked list.

**Character:** a single legibility-first grotesque used at very different sizes. Weight 800 with tight negative tracking gives the verdict and area titles their poster weight; 400 at 16px keeps prose plain.

### Hierarchy
- **Display** (800, 3rem, 1.08, -0.025em): the page verdict (h1), max 26ch, balanced wrap. 2rem on phones.
- **Headline** (800, 2.25rem, 1.1, -0.02em): area, project and section titles (h2), with a 30px line icon. The rail's team name uses the same size at line-height 1. 1.625rem on phones.
- **Title** (700, 1.375rem, 1.25): sub-sections (h3) and Address-first area names.
- **Figures** (800, tabular): hero forecast dates (3.5rem; chance figures 4.5rem; sprint 2.25rem), Address-first values and sheet row values (1.75rem), score boxes (1.125rem), VP values (1.125rem). The Address-first rank numerals are 2.5rem 800 in muted ink.
- **Body** (400, 16px, 1.5): prose; ledes capped at 72ch.
- **Meta** (400, 0.875rem): timestamps, reasons, sub-lines, the zone key. 0.8125rem for notes and captions.
- **Label** (700, 0.75rem, sentence case): sheet and table column headers (Metric, Latest, W37 to W48, Status). Never uppercase, never tracked out.

### Named Rules
**The Tabular Figures Rule.** Every number, in cells, values, scores and week headers, uses `font-variant-numeric: tabular-nums` so week columns and values align down the sheet.

**The ramp has phone steps.** The frontmatter lists every size the pages ship, including the steps used at 900px and below (display-phone, headline-phone, title-phone) and a few in-between roles (lead, subhead, row-name, body-small, caption). It is wider than it needs to be; folding the in-between roles together is open work, not a licence for new sizes.

**The Three Weights Rule.** The font loads 400, 700 and 800 only. Hierarchy comes from size and those three weights.

## Layout

A two-column page grid: the rail at 300px and a work column (`minmax(0,1fr)`) whose `main` caps at 1240px with 56px top, 72px side and 120px bottom padding. Spacing runs on an eight-step scale (4, 8, 12, 16, 24, 32, 48, 64px as --s1 to --s8). Area sections are separated by 64px; h2 sits 64px above its content group; sheet cells pad 16px horizontally and 18px vertically.

The observation sheet is a four-column grid: name and reason (up to 300px), latest value (150px), the chart (fills; twelve equal week columns), status (150px). The column header repeats the same grid on the warm ground band. The planning sheet is a 32px-padded grid that splits 4:7 into text and charts at 1100px and above.

Breakpoints: 1100px (planning sheet splits), 900px (the rail becomes a top strip, the page goes single-column, main pads 32px 16px 80px, headings step down, sheet rows restack as name and value over a full-width chart over status, the column header hides), 600px (comparison tables stack into one labelled block per metric, controls grow to 44px targets, the planning sheet pads 16px).

**The Shared Columns Rule.** Every observation row on a page uses the same twelve period columns, so a week reads straight down the sheet. Per-retro health checks currently sit one point per retro in the last columns rather than under their exact weeks.

## Elevation & Depth

Flat. There are no drop shadows. Depth comes from three tonal planes: the aubergine shell, the warm ground, and the chart-paper sheet edged with a 1px strong rule. The only `box-shadow` values are 1px inset rings that act as borders (calm score boxes, the normal-range key swatch).

**The Paper-Not-Cards Rule.** A sheet is a bordered page of chart paper, never a floating card. No shadow, no hover lift.

## Shapes

Small, quiet corners: 6px on sheets and rail entries, 4px on score boxes, buttons, controls and small tags, 3px on the rail's "new" tag, 2px on zone-key swatches. Lists that rank or enumerate (Address first, Learning metrics) are ruled, not boxed: a 2px ink rule on top, 1px strong rules between rows. Icons are 16-unit line drawings at 1.4 stroke with round caps and joins, drawn at 18px in the rail, 22px in Address first and 30px beside area titles.

## Components

### Rail (navigation)
The shell every page shares. Team name (2.25rem 800), then the page name, or, when any sibling page has a published URL (`set-url`), a short page list: the current page as a highlighted label and links only to pages whose URL is set (never an invented link). Then the verdict (status mark plus word, then a one-line summary), the jump list and a footer with data timestamps pinned to the bottom. Sticky, full height, scrolls internally. Each jump entry is a 48px-high grid row: score box, line icon, label with optional sub-line, optional "new" tag. Hover adds an 8% white overlay; the current entry 14%. Focus outlines switch to shell-ink.
- **Phone (≤900px):** the rail becomes a sticky top strip (12px 16px padding): team name at 1.375rem with the page links beside it, then the jump list as one horizontally scrolling row of compact entries (score box and label only; icons, sub-lines, tags, page name, verdict and footer hidden). Score boxes shrink to 44px by 30px at 1rem.

### Score box (signature)
The one boxed element. A 52px by 36px tile with 4px corners holding a status mark and a count in 800 tabular figures. Red uses the red-soft fill with score-red-ink; yellow the amber-soft fill with score-amber-ink; green and grey are transparent with a 1px shell-line ring and shell-muted text, so calm areas recede on the shell.

### Status mark and word
A 12px SVG shape paired with a word in 700: diamond with a cut-out exclamation for red, triangle for yellow, dot for green, dashed ring for grey. The words differ by page (Red/Yellow/Green/Grey; off track/at risk/on track; Needs attention/Within range/Better than most) while the shapes stay fixed. Green words render in muted ink; only the dot is green.

### Observation sheet (signature)
A surface sheet with a warm column-header band and one row per metric, at least 96px tall. The chart cell is bordered left and right and draws, in order: zone tints by the judging rule on the worse side only (XmR: per column from that period's own limits, amber-soft from half-way to the limit, red-soft past it, with a dotted range-edge centre line for the usual level; set limits: amber-soft above the yellow limit and red-soft above the red one, each with a dashed line in its own colour; DORA bands: medium amber-soft, low red-soft; ratings: 1 amber-soft, 0 red-soft), faint period column rules, a 1.75px ink line, 3px range-edge points, and a 5px final point in its status colour. Every point sits under its own period's column; a row of another cadence (a weekly count in a cycle sheet) keeps its own last 12 points and says so. On phones each chart carries first, middle and last week labels. Calm metrics fold into a "N more metrics within normal range" details row at the foot of the sheet; an area with nothing to show is just a ruled details line. A zone key (within the normal range, near the limit or rated yellow, past the limit or rated red, usual level) precedes the first sheet, and each sheet header repeats a two-swatch key.

### Address first
A ruled ordered list: 2px ink top rule, rows of 24px padding split by strong rules. Each row is a grid of a large muted rank numeral, the area with its icon, the metric and its reason, and the value (1.75rem 800) with a short status note. On phones the rank column narrows to 36px and the value moves beside the area.

### Buttons and controls
Surface fill, 1px strong border, 4px corners, ink text in 700. "Show all metrics" is 40px high with 8px by 16px padding. What-if steppers, selects and date inputs are 36px (44px on phones); hover darkens the border to ink. The what-if disclosure uses a CSS chevron that rotates 90 degrees over 150ms ease-out, and does not animate under reduced motion.

### Comparison tables
VP and Learning tables sit in a 6px sheet with fixed layout, a warm header band of 0.75rem labels, 16px cell padding, and a comparison strip per row (company middle half as a neutral bar, ours as a dot). Rows worse than range take a red-soft background. Under 600px each row stacks into labelled lines.

## Do's and Don'ts

### Do:
- **Do** pair every status colour with its shape and its word; the shape set is diamond, triangle, dot, dashed ring.
- **Do** keep red, amber and green for status; draw ranges, bars and histograms with the range-1 to range-4 ramp.
- **Do** put every metric over time on the shared twelve-column sheet with zone tints behind the line.
- **Do** use tabular figures for every number and 800 weight for headline values.
- **Do** separate groups with the large steps (48px and 64px) and keep density inside the sheet.
- **Do** keep the rail on every page, and keep it sticky (the full-height left rail on desktop, the top strip at 900px and below).
- **Do** keep column labels in sentence case at 0.75rem 700, muted.

### Don't:
- **Don't** build card grids or stacked metric tiles; an area is one sheet.
- **Don't** add drop shadows or hover lifts to sheets.
- **Don't** box anything but the score box; lists are ruled, not carded.
- **Don't** convey status by colour alone, or colour a status word green.
- **Don't** introduce a second typeface or weights beyond 400, 700 and 800.
- **Don't** name or rank individuals anywhere in the visual system; every figure is team-level.

### Changes from the final critique rounds
- Comparison pages say "Behind most" (worse than most teams); "needs attention" is reserved for the team's own judgement. "Within range" carries a muted dash, never the green dot; rows with no company comparison say "Not compared".
- Rail entries speak their status and count to screen readers, sit under a one-line caption saying what the count is, and the dashboard rail links to "Learning from other teams". The rail summary is a short count line, never a copy of the h1.
- Metric rows carry stable anchors (`m-<metric id>`); Address-first metric names link to them.
- DORA-judged rows whose band edges can't be drawn as value zones (DORA 2024 change failure rate) shade each week by the band it was judged in; the dashboard uses the built-in DORA 2024 table when a team has none.
- Observation lines break at missing periods; only a point in the latest period takes the status colour; grey rows show their last value muted with its week.
- Forecast bars: the target is a dashed, capped line labelled "target {date}", drawn under the ranges and haloed labels; fixed-date projects draw the MVP range as the main mark and full scope in its own lighter lane. Burn-up end labels carry the unit.
- Week columns come from the ISO calendar (a 53-week year keeps W53; January continues from it). A latest value newer than the sheet's last column is pinned at the right edge in its status colour and the row says so. Far outliers are clipped to the edge as hollow points so the zones stay readable.
- Address first ranks red before yellow, then by weight, red metrics, flagged metrics, recency and config order, and says so in one line; the rail follows the same order.
- The score box counts problems on every page: on the VP page it is the behind-most count (calm areas show 0), with "better" and "within" in the sub-line.
- "What changed" is said precisely: "new this period" only when a metric comes from calm; "eased from red", "turned red", "red again (also C20, C21)" otherwise; years appear in "since" across New Year. Earlier episodes show as rings in their colour; the current run is unringed. Under the verdict, "Back in range this period" lists metrics that recovered; under Address first, "Also red / Also yellow" names the areas it could not list.
- The dashboard lede is one sentence; the full method sits in "How to read this page". Measured metrics carry a "What is this?" fold from the catalogue definition. Unconfigured metrics collapse into one "Not configured" line per area. Durations under an hour read in minutes.
- Forecast bars: two-line range labels centred on their bars, the target line starting below them, "→ no finish within 2 years" as a right-edge arrow; 20-unit labels on phones.
