# Dashboard redesign: design note

Bryan asked for a real dashboard: charts, visual signals that read at a glance, generous whitespace, serif headings and sans-serif body text. He asked us to research what a well-designed dashboard looks like and apply those principles, then opted out of further questions ("dive right in"). Every call below is ours unless marked as his.

## Scope

All three published pages share one design system (`src/em/render.py` today):

1. the team health dashboard (`src/em/health/page.py`, built by `em dashboard build`);
2. the planning page (`src/em/plan/page.py` plus `whatif.js`, built by `em plan build`);
3. the VP comparison page (`src/em/compare/vp_page.py`, built by `em compare build-vp`).

Out of scope: terminal output, JSON output, the numbers themselves, and any new page. No per-person data on any page. It must never reach a claude.ai page, and the dashboard is published as a private artifact.

## Research: principles we apply

From Stephen Few's *Information Dashboard Design* and current practitioner guides (DataCamp, Elastic UI, The Data School, Nightingale):

- **A single screen, built like an inverted pyramid.** "Are we OK?" comes first, then the few things to address, then detail. Detail increases down the page, so a reader can stop early.
- **Colour is a signal, not decoration.** Chrome and healthy data stay neutral (greys). Colour is reserved for what needs attention: red for risk, amber for watch. Green stays quiet. There are no large coloured blocks.
- **Never colour alone.** Every status also carries a shape and a word, for colour-blind readers.
- **Data pixels over chrome.** Borders are light or absent, and whitespace separates groups instead of boxes. Space works at three levels: outer margins, gaps between sections, and line spacing.
- **Charts that pack context into little space:**
  - sparklines and trend charts shaded with the metric's normal range (we already compute XmR limits);
  - bullet-graph-style range strips for "ours against a range or target" (company range, DORA bands, plan target);
  - ranges as one hue at different intensities.
- **Consistent placement.** Value, trend and status sit in the same place on every row.
- **Numbers that line up.** Use tabular figures, with the value prominent and the label muted.
- **Contrast.** Muted text keeps at least 4.5:1 contrast, in light and dark mode.

## Design decisions

**Type**
- Headings: Source Serif 4, weights 600 and 700.
- Body and figures: Inter, weights 400, 500 and 600, with tabular figures for numbers.
- Both load from Google Fonts with one `<link>` stylesheet (claude.ai artifacts allow Google Fonts) and fall back to `Georgia, serif` and `system-ui, sans-serif`. No other external resource. The page must still render and read well offline with the fallbacks.

**Tokens** (CSS custom properties on `:root`, redefined for dark mode)
- Spacing scale: 4, 8, 12, 16, 24, 32, 48, 64.
- Neutral ramp: background, surface, line, muted text, text.
- Signals: red, amber, green, each with a strong (text or mark) and a soft (range fill) variant, checked for 4.5:1 contrast for text.
- Maximum content width: about 1200 px.
- Narrow screens: at 390 px nothing scrolls sideways and there is a 16 px gutter.

**Status marks**
- One small inline SVG mark per status, always next to its word:
  - red: a filled diamond with "!";
  - amber: a triangle;
  - green: a small circle, muted;
  - grey (no data): a dashed circle.
- These replace the emoji circles.

**Charts**
- Every chart is inline SVG generated in Python, with no chart library and no new script.
- Each SVG has an `aria-label` that states what it shows.
- Kinds:
  - **Trend chart** (about 240×56 on desktop): a line of recent periods. The normal range (XmR limits) is a soft band, and the target or threshold, if any, is a thin line. The last point is a dot coloured by status. This replaces the 120 px sparkline in metric rows.
  - **Range strip** (bullet-graph style): a horizontal scale showing the company middle-half or band ranges as soft fills, a marker for ours, and a tick for the target or top-quarter value. Used for "Learning from other teams", the VP page and DORA bands.
  - **Forecast bar** (planning): a date axis from today to beyond the target, with the P50 to P85 finish range as a band, the target date as a line, and the chance of hitting the target as a large number beside it.
  - **Burn-up chart** (planning): done and scope lines over the project's weeks. The gap between them shows scope growth.

**Dashboard layout** (top to bottom)
1. **Header:** the team name (serif, large), data as of and built time (muted), and the overall status as one sentence with its mark ("Red: 5 areas need attention, 2 to watch").
2. **Address first:** today's top items, as wide rows. Each has a status mark, the area, a plain-language reason and the trend chart of the metric behind it.
3. **Areas:** the seven areas in a responsive grid, all open (no click to expand). Each area shows its status and its metrics as rows of name, value, trend chart and status.
   - Healthy areas are visually quiet.
   - Red and amber areas carry a thin coloured rule and coloured marks. There are no coloured backgrounds.
   - The existing notes, reasons and stale banner stay, restyled.
4. **Learning from other teams:**
   - each metric is a row with a range strip;
   - "biggest gaps" and "diverging trends" sit below as compact rows.

**Planning page**
- One section per tracked project: name and status mark, the large chance number, the forecast bar, the burn-up chart and the existing flags, restyled.
- The what-if controls keep their behaviour and JS, restyled to match.
- The 4-week trend becomes a small trend chart.

**VP page**
- Same header style.
- Each metric is a range strip: the company range, ours, and the top quarter.
- The existing text stays, restyled.
- It stays a `PublicModel` page: the redesign adds no new data, only presentation of the same fields.

## Constraints

- **Content and privacy are unchanged:**
  - same numbers, same wording, same order of information within each section;
  - the public-model, leak and architecture tests stay green;
  - JSON outputs are byte-identical.
- **Scripts:** no external scripts. The stale-banner script and `whatif.js` remain the only scripts.
- **Golden files:** `tests/fixtures/health/expected.html`, `tests/fixtures/plan/expected.html` and `tests/fixtures/compare/expected_vp.html` are regenerated on purpose. Their diffs are presentation-only, which a reviewer checks.
- **Determinism:** pages stay deterministic for the same data and build time.
- **Dark mode:** pages follow `prefers-color-scheme`, as today.

## Verification

- Unit tests for each chart helper:
  - empty and one-point series;
  - all-equal values;
  - `None` gaps;
  - negative and very large values;
  - correct `aria-label` text.
- Screenshots from the demo sandbox (`uv run em demo generate`, then build each page), taken with headless Chrome at 1440 px and 390 px, in light and dark mode:
  - all four demo teams' dashboards;
  - Borealis's and Atlas's plan pages;
  - the VP page.

  The controller reviews them. Bryan gets before-and-after shots.

## Left to the builder

- Exact chart dimensions and colour values within the rules above.
- The module layout for chart helpers (we suggest a new core module, `em.charts`, beside `em.render`).
- How metric history reaches each chart: reuse what the pages already load; add no new data reads unless one is needed for a chart named here.
