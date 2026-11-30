# Dashboard Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the dashboard, planning and VP pages one design system: serif headings, sans body, neutral tokens with colour kept for signals, status marks instead of emoji, and inline-SVG charts (trend chart, range strip, forecast bar, burn-up). Numbers, wording, privacy and JSON stay the same.

**Architecture:** `em.render` holds the tokens, the font link and the shared CSS. A new core module `em.charts` turns plain Python values into deterministic inline SVG (no script, no library). Each page keeps its model and its builder. A page adds a field only where a chart needs data it does not carry yet, and that field is never serialised. Goldens are regenerated on purpose by a small script, and a screenshot script renders the demo sandbox in headless Chrome.

**Tech Stack:** Python 3.13, uv, pytest. No new dependencies. Google Fonts (one stylesheet `<link>`). Headless Chrome for verification only.

**Spec:** `docs/superpowers/specs/2026-11-30-dashboard-design-design.md` (binding; read it before any task).

## Findings this plan rests on

- **Trend charts (dashboard).** `MetricColour.sparkline` already carries the last 12 closed values. The latest closed `MetricRow` carries the XmR limits (`lower`, `upper`), and `MetricRef` carries thresholds (`yellow_above`, `red_above`). Neither reaches `MetricColour` today. Task 3 adds `limits` and `threshold` to `MetricColour` with defaults. `_metric_dict` picks its fields by name, so the JSON does not change.
- **Range strips (learning view).** Each `learning["areas"][*]["metrics"][*]` is `asdict(MetricComparison)`: `ours`, `p25`, `median`, `p75`, `direction`, `position` and `n_teams`. The top quarter is `p25` for `lower_better` and `p75` otherwise, the same rule as `report.gaps`, so no new data is needed.
- **DORA band strips (dashboard).** The dashboard does not load band thresholds today; rows carry only the band word. The smallest addition (Task 4) is to read `config/dora_bands_2024.yaml` (config, not data) in `em dashboard build` and pass it to `build_model(bands=...)`. A strip is drawn only where a metric's cluster edges are strictly monotone. In the 2024 file that is `deploy_frequency` and `lead_time`. CFR (medium 10% < high 20%) and recovery (high = medium) overlap, so a strip would misstate them, and those rows keep only their band word. Of the banded metrics, only `dora.deploy_frequency` is in `config/health.yaml` today (lead time there is `flow.lead_time`).
- **Range strips (VP page).** `VpMetric` has `range=(p25, p75)`, `ours` and `position`, but no direction and no top-quarter value. The spec says the VP page adds no new data, so the VP strip shows the company range and ours, with **no top-quarter tick**. (Interpretation, reported to Bryan.)
- **Forecast bar (planning).** Each `model.projects[i]` already has `today`, `target`, `finish.p50` and `finish.p85` (None means "beyond 2 years"), plus `tracked_chance`.
- **Burn-up (planning).** `build_planning_model` already computes `series = tracked_series(...)`, a `ProjectSeries` of closed weeks with `done` and `added`, plus `fc.remaining`. It does not keep them. Task 5 adds `PlanningModel.burnups` (never serialised, and not in the `plan-data` block). Scope is rebuilt backwards from today's remaining work: `total = sum(done) + remaining`, `base = total - sum(added)`, `scope[k] = base + cumsum(added)[k]` and `done_cum[k] = cumsum(done)[k]`. Done in the open week is in neither series nor remaining, so the last scope point can be low by that amount. The aria-label says "closed weeks".
- **4-week trend (planning).** `p["trend"]` holds 28 daily tracked chances (None gaps). It is plotted on a fixed 0–1 domain.
- **whatif.js DOM contract** (must survive restyling unchanged): `details[data-project]` with `data-view`, which listens to the `toggle` event, so it must stay a `<details>`; `#wi-sprint .wi`; `[data-out]`; `[data-o=out|range|status|chance|target|p50|p85|p95|cut|hist]`; `input[type=date]`, `select` and `input[type=number]`; `ol.ranked`, `li.item` (`.pc`, `.band`, `data-mvp`) and `li.cut` (`.cut-label`, `data-mode`, `aria-valuenow`); `.wi-cut`, `.wi-scope` and `button[data-reset]`; `a[data-open]` targeting `wi-{i}`. The JS-drawn histogram uses `svg.hist .bar/.beyond/.target` and `.axis`. `tests/test_plan_whatif_js.py` tests only the pure functions through node. `whatif.js` is not edited.
- **Existing tests that forbid any external URL** (they must now allow exactly `FONT_LINK`): `test_health_page.py::test_self_contained_no_external`, `test_plan_page.py::test_page_self_contained` and `test_compare_vp_page.py::test_vp_self_contained_and_escaped` (`"<link" not in ok`).
- **Headless Chrome dark mode.** On this machine `--force-dark-mode`, `--blink-settings=preferredColorScheme=0` and `=1` all leave `prefers-color-scheme` light, in both `--headless=new` and `old` (checked with a red/blue probe page). Dark shots therefore render a temp copy with `(prefers-color-scheme:dark)` replaced by `all` and `color-scheme:light dark` replaced by `color-scheme:dark`. `--window-size=390,…` does give a 390 px viewport.
- **Architecture tiers.** `em.health` is private and `em.plan`/`em.compare` are features. `em.charts` must be added to `CORE` in `tests/test_architecture.py` and may import only the stdlib and `em.render`. `em.render` must not import `em.charts`, to avoid a cycle.

## Global Constraints

- Headings: Source Serif 4, weights 600 and 700. Body and figures: Inter, weights 400, 500 and 600, with tabular figures for numbers. One Google Fonts `<link>` stylesheet. Fallbacks are `Georgia, serif` and `system-ui, sans-serif`. No other external resource.
- Spacing scale: 4, 8, 12, 16, 24, 32, 48, 64 (px). Maximum content width is about 1200 px. At 390 px nothing scrolls sideways, with a 16 px gutter.
- Colour is a signal: chrome and healthy data stay neutral; red means risk and amber means watch; green stays quiet; no large coloured blocks and no coloured backgrounds on areas.
- Never colour alone: every status carries a mark and a word. The marks are a red filled diamond with "!", an amber triangle, a small muted green circle and a grey dashed circle. These replace the emoji circles.
- Muted text keeps at least 4.5:1 contrast in light and dark mode.
- Every chart is inline SVG generated in Python, with no chart library and no new script. Each SVG has an `aria-label` that states what it shows.
- Content and privacy are unchanged: same numbers, same wording, same order of information within each section. The public-model, leak and architecture tests stay green, and the JSON outputs are byte-identical.
- The stale-banner script and `whatif.js` remain the only scripts.
- Golden files `tests/fixtures/health/expected.html`, `tests/fixtures/plan/expected.html` and `tests/fixtures/compare/expected_vp.html` are regenerated on purpose, and their diffs are presentation-only.
- Pages stay deterministic for the same data and build time, and follow `prefers-color-scheme`.
- No per-person data on any page. The VP page changes presentation only: `VpModel`, `VpArea` and `VpMetric` fields are unchanged.
- Tests: `uv run pytest -q` (1381 collected at baseline). Commits are signed with Bryan's hardware key. If the executor cannot sign, stage the files and leave the commit message for Bryan.
- Existing CSS class names `red`, `yellow`, `green` and `grey` stay, because they are the model's colour values. The CSS token for yellow is `--amber`.

## Review Focus

1. **Series that are all `None`, or hold NaN or inf** (a metric with only insufficient-data rows; a plan trend of 27 `None` and one value) must render a valid SVG with no exception and no `nan`/`inf` text. Test: Task 2 `test_trend_non_finite_values_are_gaps`, `test_trend_all_none_is_no_data`.
2. **Fonts unreachable (offline, or a blocked CDN):** text must render at once in the fallback fonts, with no invisible text while loading. Test: Task 1 `test_font_link_and_fallbacks` (`display=swap`, fallback stacks present).
3. **A 390 px phone:** a 240 px chart, a wide table or a long project name must not cause sideways page scroll. Test: Task 1 `test_css_keeps_charts_and_tables_inside_the_page` (`.tw{overflow-x:auto}`), Task 2 `test_chart_css_keeps_svgs_inside` (`svg.chart{display:block;max-width:100%`); Task 7 measures `scrollWidth` at 390 px on every demo page.
4. **Names with markup inside aria-labels** (project "Beta & <Co>", a team name with `"`): they are escaped in every chart label, and no raw `<` leaks outside the plan-data block. Test: Task 2 `test_labels_are_escaped`; Task 5 `test_chart_labels_escape_project_names`.
5. **A planning project with no target, no forecast or a P85 beyond 2 years** renders a bar ending in "beyond", or no bar, without crashing. Test: Task 2 `test_forecast_bar_beyond_and_no_target`; Task 5 `test_project_without_forecast_has_no_bar`.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/em/render.py` | Tokens (`TOKENS_LIGHT`, `TOKENS_DARK`), `FONT_LINK`, shared `CSS` (layout, type, status, chart classes), `escape`, `stamp`, `format_value`, `STALE_SCRIPT`. `sparkline` is removed in Task 5. |
| `src/em/charts.py` (new, core) | `status_mark`, `trend_chart`, `range_strip`, `forecast_bar`, `burnup_chart`: pure functions that return SVG strings. |
| `src/em/health/colour.py` | `MetricColour.limits` and `.threshold` (new, defaulted). |
| `src/em/health/page.py` | Dashboard layout, learning strips, DORA band strips (`dora_strip_bands`). |
| `src/em/health/cli.py` | Loads DORA bands for `build_model`. |
| `src/em/plan/page.py` | `burnup()`, `PlanningModel.burnups`, project sections, restyled CSS. |
| `src/em/compare/vp_page.py` | VP header, strips in the company-range cell, position marks, restyled `VP_CSS`. |
| `scripts/regen_goldens.py` (new) | Rewrites the three golden HTML files from the tests' own builders. |
| `scripts/page_shots.py` (new) | Demo sandbox, then page builds, then PNGs (1440/390, light/dark), plus 390 px overflow check and `--json` dumps. |
| `tests/test_render.py` (new) | Tokens, contrast, font link, CSS invariants. |
| `tests/test_charts.py` (new) | Chart helper unit tests. |
| `tests/test_architecture.py` | `"charts"` added to `CORE`. |
| `tests/test_health_page.py`, `tests/test_health_colour.py`, `tests/test_compare_report.py`, `tests/test_plan_page.py`, `tests/test_compare_vp_page.py` | Assertions updated to the new markup; new tests per task. |

---

### Task 1: Tokens, fonts, base CSS and golden regeneration

**Files:**
- Modify: `src/em/render.py` (replace `CSS`; add `TOKENS_LIGHT`, `TOKENS_DARK`, `FONT_LINK`)
- Modify: `src/em/health/page.py`, `src/em/plan/page.py`, `src/em/compare/vp_page.py` (insert `FONT_LINK` in `<head>` after the viewport meta; move their local CSS onto the new token names)
- Create: `scripts/regen_goldens.py`, `tests/test_render.py`
- Modify: `tests/test_health_page.py::test_self_contained_no_external`, `tests/test_plan_page.py::test_page_self_contained`, `tests/test_compare_vp_page.py::test_vp_self_contained_and_escaped`
- Regenerate: the three golden files

**Interfaces:**
- Produces: `TOKENS_LIGHT: dict[str, str]` and `TOKENS_DARK: dict[str, str]` (same keys). `FONT_LINK: str`. `CSS: str`, built from the token dicts as `:root{--key:value;…}` plus `@media (prefers-color-scheme:dark){:root{…}}`. CSS custom properties: `--bg --surface --line --line-strong --muted --text --red --red-soft --amber --amber-soft --green --green-soft --grey --range-1 --range-2 --range-3 --range-4`, `--s1`…`--s8` = 4, 8, 12, 16, 24, 32, 48, 64 px, `--max:1200px`, `--font-serif:"Source Serif 4",Georgia,serif` and `--font-sans:Inter,system-ui,-apple-system,"Segoe UI",sans-serif`.
- Produces: `scripts/regen_goldens.py [health|plan|vp …]` (no argument means all three).

Token values (contrast checked: muted, text, red, amber and green are each ≥ 5.4:1 against bg, surface, red-soft and amber-soft in both modes):

| token | light | dark |
|---|---|---|
| bg | `#f7f7f5` | `#121416` |
| surface | `#ffffff` | `#1a1d20` |
| line | `#e4e4e0` | `#2c3034` |
| line-strong | `#c8c8c2` | `#41464c` |
| muted | `#5c6066` | `#a3a8ae` |
| text | `#1d1f22` | `#e8e9ea` |
| red / red-soft | `#b3261e` / `#fbe9e7` | `#ff8a80` / `#3a1f1d` |
| amber / amber-soft | `#8a5300` / `#fbf0d9` | `#e8b04a` / `#3a2f17` |
| green / green-soft | `#2e6b42` / `#e3efe6` | `#7cc49a` / `#1c3326` |
| grey | `#5c6066` | `#a3a8ae` |
| range-1…4 | `#eceef1` `#d9dde3` `#c2c8d1` `#a9b1bd` | `#23272c` `#2f353c` `#3d444d` `#4d5661` |

`FONT_LINK` is exactly `<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&amp;family=Source+Serif+4:wght@600;700&amp;display=swap">`.

Base CSS decisions (the implementer writes the rules):
- `body`: background `var(--bg)`, colour `var(--text)`, `font:400 16px/1.5 var(--font-sans)`, padding `var(--s7) var(--s6)`. Under `@media (max-width:600px)` the padding is `var(--s6) var(--s4)` (the 16 px gutter); keep the literal `max-width:600px`.
- `main`: `max-width:var(--max);margin:0 auto`.
- `h1`: `var(--font-serif)`, 700, 2rem/1.2. `h2`: serif 600, 1.375rem, margin-top `var(--s7)`. `h3`: serif 600, 1.125rem.
- `.meta`: `var(--muted)`, .875rem. `.val,.big,.chance,td,.num`: `font-variant-numeric:tabular-nums`.
- `.banner`: background `var(--amber-soft)`, `border-left:3px solid var(--amber)`, text `var(--text)`, no other border.
- `.red{color:var(--red)} .yellow{color:var(--amber)} .green{color:var(--green)} .grey{color:var(--grey)}`.
- `svg.mark{width:12px;height:12px;vertical-align:-1px}`.
- `.tw{overflow-x:auto}`.
- Borders use `var(--line)`; no `border-radius` boxes around groups.
- Page-local CSS (`LEARNING_CSS`, plan `CSS`, `VP_CSS`) stops using `--fg`, `--card`, `--yellow` and `--banner`. Use `--text`, `--surface`, `--amber` and `--amber-soft` instead.

- [ ] **Step 1: Write the failing tests** in `tests/test_render.py`

```python
def _contrast(a: str, b: str) -> float: ...  # WCAG relative-luminance ratio, written in the test

def test_tokens_have_the_same_keys_and_are_in_css():
    assert set(TOKENS_LIGHT) == set(TOKENS_DARK) >= {"bg", "surface", "line", "muted", "text", "red", "red-soft",
        "amber", "amber-soft", "green", "green-soft", "grey", "range-1", "range-2", "range-3", "range-4"}
    for k, v in TOKENS_LIGHT.items():
        assert f"--{k}:{v}" in CSS
    dark = CSS[CSS.index("prefers-color-scheme:dark"):]
    for k, v in TOKENS_DARK.items():
        assert f"--{k}:{v}" in dark

def test_text_tokens_keep_4_5_contrast_in_both_modes():
    for t in (TOKENS_LIGHT, TOKENS_DARK):
        for fg in ("muted", "text", "red", "amber", "green", "grey"):
            for bg in ("bg", "surface", "red-soft", "amber-soft"):
                assert _contrast(t[fg], t[bg]) >= 4.5, (fg, bg)

def test_spacing_scale_and_width():
    for i, px in enumerate((4, 8, 12, 16, 24, 32, 48, 64), start=1):
        assert f"--s{i}:{px}px" in CSS
    assert "--max:1200px" in CSS

def test_font_link_and_fallbacks():
    assert FONT_LINK.startswith('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?')
    assert "Inter:wght@400;500;600" in FONT_LINK and "Source+Serif+4:wght@600;700" in FONT_LINK
    assert "display=swap" in FONT_LINK
    assert '"Source Serif 4",Georgia,serif' in CSS and "Inter,system-ui" in CSS and "tabular-nums" in CSS

def test_css_keeps_charts_and_tables_inside_the_page():
    assert ".tw{overflow-x:auto}" in CSS and "max-width:600px" in CSS

def test_pages_use_no_legacy_tokens():
    from em.compare.vp_page import VP_CSS
    from em.health.page import LEARNING_CSS
    from em.plan.page import CSS as PLAN_CSS
    for css in (CSS, LEARNING_CSS, PLAN_CSS, VP_CSS):
        for old in ("var(--fg)", "var(--card)", "var(--yellow)", "var(--banner)"):
            assert old not in css
```

Update the three self-contained tests. Strip `FONT_LINK` first, then keep the old assertions unchanged:
`rest = html.replace(FONT_LINK, ""); assert html.count(FONT_LINK) == 1` and the existing `"https://" not in rest` / `"<link" not in rest` checks run on `rest`. `test_page_self_contained` and `test_self_contained_no_external` must still assert the exact script counts.

- [ ] **Step 2: Run** `uv run pytest tests/test_render.py -q`. Expected: FAIL (ImportError on `TOKENS_LIGHT`).

- [ ] **Step 3: Implement** the tokens, `FONT_LINK` and the new `CSS` in `src/em/render.py`. Insert `FONT_LINK` in the three pages' `<head>` and rename the tokens in the page-local CSS. Leave `sparkline` and `SPARKLINE_LEN` in place (they are removed later).

- [ ] **Step 4: Write `scripts/regen_goldens.py`.** It puts `tests/` on `sys.path` and calls the tests' own builders. Health: `render_html(build_model(synth_dashboard_store(tmp), team(), cfg(), cat(), FIXED_NOW, []))` from `test_health_page`. Plan: `data, _ = _data(tmp)`, then `CliRunner().invoke(app, ["plan", "build", "--out", str(EXPECTED), *_base(data)])` from `test_plan_page` (assert `exit_code == 0`). VP: `render_html(sample_model(focus=["Cut PR review time", "Stabilise releases"]))` from `test_compare_vp_page`. Each writes UTF-8 to that module's `EXPECTED` and prints the path. Use a `tempfile.TemporaryDirectory()` for `tmp`.

- [ ] **Step 5: Regenerate and check.** Run `uv run python scripts/regen_goldens.py`, then `git diff --stat tests/fixtures`: only the three goldens change, and only in `<head>`/`<style>`. Then `uv run pytest -q`. Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/em/render.py src/em/health/page.py src/em/plan/page.py src/em/compare/vp_page.py scripts/regen_goldens.py tests/test_render.py tests/test_health_page.py tests/test_plan_page.py tests/test_compare_vp_page.py tests/fixtures/health/expected.html tests/fixtures/plan/expected.html tests/fixtures/compare/expected_vp.html
git commit -m "feat(render): design tokens, fonts and base CSS for all pages"
```

---

### Task 2: Chart helpers (`em.charts`) and status marks

**Files:**
- Create: `src/em/charts.py`, `tests/test_charts.py`
- Modify: `tests/test_architecture.py` (add `"charts"` to `CORE`)
- Modify: `src/em/render.py` (append the chart CSS rules below to `CSS`)

**Interfaces:**
- Consumes: `em.render.escape`.
- Produces (every function returns one `<svg …>…</svg>` string; never raises on data):
  - `status_mark(colour: str) -> str`: `colour` in `{"red", "yellow", "green", "grey"}`, else `ValueError`. Returns `<svg class="mark" viewBox="0 0 12 12" aria-hidden="true" focusable="false">…</svg>` drawn in `currentColor`. Red is the diamond `M6 .5 11.5 6 6 11.5 .5 6Z` with a "!" knocked out in `var(--surface)`. Yellow is the triangle `M6 1 11.5 11H.5Z`. Green is a circle at r=3.5. Grey is a circle at r=4.5 with no fill, stroke-width 1.25 and `stroke-dasharray="2 1.6"`. The word next to the mark is the caller's job.
  - `trend_chart(values: Sequence[float | None], *, label: str, status: str = "grey", band: tuple[float | None, float | None] | None = None, threshold: float | None = None, domain: tuple[float, float] | None = None, slots: int | None = None, width: int = 240, height: int = 56) -> str`
  - `range_strip(*, label: str, ours: float | None, bands: Sequence[tuple[float | None, float | None, int]], tick: float | None = None, ours_status: str | None = None, width: int = 240, height: int = 20) -> str`: in each band, `None` means "to the domain edge" and the int is the intensity level 1–4.
  - `forecast_bar(*, label: str, today: date, target: date | None, p50: date | None, p85: date | None, width: int = 480, height: int = 56) -> str`: `None` for p50 or p85 means beyond 2 years.
  - `burnup_chart(*, label: str, weeks: Sequence[str], done: Sequence[float], scope: Sequence[float], width: int = 480, height: int = 140) -> str`

Shared rules:
- Root is `<svg class="chart {kind}" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(label)}">`, with kind `trend`, `strip`, `fbar` or `burnup`.
- When there is nothing to draw (no finite value), the aria-label is `escape(label) + ": no data"` and the body is one `<line class="empty">` baseline.
- NaN and ±inf are treated as `None`.
- Coordinates are formatted `f"{x:.1f}"` and always lie within `[0, w] × [0, h]`.
- An all-equal series (zero span) pads the domain by ±1 when the value is 0, else by ±10% of |v|.
- Output is a pure function of the arguments.

Geometry starting points:
- **Trend:** padding 4 px left and right, 6 px top and bottom. x has `slots or len(values)` slots, right-aligned as the old sparkline was. The domain is `domain` or min/max over the finite values, finite band edges and threshold, padded by 8% of the span. Draw order:
  1. `<rect class="band">` from y(upper, or the domain max) to y(lower, or the domain min), when `band` has at least one finite edge;
  2. `<line class="threshold">` across the full width;
  3. one `<polyline class="line">` per run of consecutive values (a lone interior point is `<circle class="pt" r="1.5">`);
  4. the last finite point as `<circle class="last {status}" r="3">`.
- **Strip:** the bar runs from y=6 to 14. The domain covers the finite band edges, ours and tick, padded by 10% each side, with the lower bound clamped at 0 when every number is ≥ 0. Draw order:
  1. bands as `<rect class="r{level}">`;
  2. the tick as `<line class="tick">` from y=2 to 18;
  3. ours as `<rect class="ours {ours_status or ''}">`, 3 px wide, from y=1 to 19.
- **Forecast bar:** the axis is at y=36, with 8 px padding left and right. The domain starts at `today` and ends at `max(today + 14 days, target, p85 or p50)`, plus 10% of the span. Draw order:
  1. `<rect class="finish">` from p50 to p85, y=14 to 30; when p85 is `None` it runs to the right edge and gets class `finish beyond`, with a `<text class="axis-label">beyond</text>` at the right end; when p50 is also `None` there is no rect, only the "beyond" text;
  2. `<line class="target">` from y=6 to 38 at the target;
  3. `<text class="axis-label">` at y=52: today's ISO date (anchor start) and the target's ISO date (anchor middle, clamped inside).
- **Burn-up:** padding 32 left, 8 right, 8 top and 20 bottom. The y domain is 0 to max(scope, done) × 1.05. Draw order:
  1. `<polygon class="gap">` between the scope and done lines;
  2. `<polyline class="scope">`;
  3. `<polyline class="done">`;
  4. `<text class="axis-label">` for the first and last week ids (bottom) and the y max (left, `:g`).
  A single week draws two circles instead of the lines.

Chart CSS to append to `render.CSS`:
- `svg.chart{display:block;max-width:100%;height:auto;overflow:visible}`
- `.chart .band{fill:var(--range-1)}`
- `.chart .line{fill:none;stroke:var(--muted);stroke-width:1.5}`
- `.chart .threshold{stroke:var(--line-strong);stroke-dasharray:3 3}`
- `.chart .last.red{fill:var(--red)}`, `.last.yellow{fill:var(--amber)}`, `.last.green{fill:var(--green)}`, `.last.grey{fill:var(--grey)}`
- `.chart .r1{fill:var(--range-1)}` … `.r4{fill:var(--range-4)}`
- `.chart .ours{fill:var(--text)}`, `.ours.red{fill:var(--red)}`, `.ours.yellow{fill:var(--amber)}`
- `.chart .tick{stroke:var(--text);stroke-width:1.5}`
- `.chart .finish{fill:var(--range-2)}`
- `.chart .target{stroke:var(--text);stroke-width:2}`
- `.chart .scope{fill:none;stroke:var(--muted);stroke-dasharray:4 3}`
- `.chart .done{fill:none;stroke:var(--text);stroke-width:2}`
- `.chart .gap{fill:var(--range-1)}`
- `.chart .empty{stroke:var(--line)}`
- `.axis-label{font:11px var(--font-sans);fill:var(--muted)}`

- [ ] **Step 1: Write the failing tests** in `tests/test_charts.py`

```python
VB = re.compile(r'viewBox="0 0 ([\d.]+) ([\d.]+)"')
def _coords_inside(svg): ...  # every x/y/x1/x2/y1/y2/cx/cy/points number is within the viewBox

def test_status_marks_are_distinct_hidden_svgs():
    marks = {c: status_mark(c) for c in ("red", "yellow", "green", "grey")}
    assert len(set(marks.values())) == 4
    assert all('aria-hidden="true"' in m and m.startswith('<svg class="mark"') for m in marks.values())
    assert "stroke-dasharray" in marks["grey"]
    with pytest.raises(ValueError): status_mark("blue")

def test_trend_all_none_is_no_data():
    for vals in ([], [None, None]):
        svg = trend_chart(vals, label="x")
        assert 'aria-label="x: no data"' in svg and "<polyline" not in svg and "<circle" not in svg

def test_trend_one_point_is_one_dot():
    svg = trend_chart([3.0], label="x", status="red")
    assert svg.count("<circle") == 1 and 'class="last red"' in svg and "<polyline" not in svg

def test_trend_all_equal_is_flat_and_centred():
    svg = trend_chart([5.0] * 6, label="x")
    ys = {float(y) for y in re.findall(r",([\d.]+)", svg.split('points="')[1].split('"')[0])}
    assert len(ys) == 1 and _coords_inside(svg)

def test_trend_none_breaks_the_line():
    assert trend_chart([1.0, 2.0, None, 3.0, 4.0], label="x").count("<polyline") == 2

def test_trend_non_finite_values_are_gaps():
    svg = trend_chart([1.0, math.nan, 2.0, math.inf, 3.0], label="x")
    assert "nan" not in svg.lower() and "inf" not in svg.lower() and _coords_inside(svg)

def test_trend_negative_and_huge_values_stay_inside():
    for vals in ([-5.0, -1.0, -3.0], [1e12, 2e12, 5e11]):
        svg = trend_chart(vals, label="x", band=(None, vals[0]), threshold=vals[1])
        assert _coords_inside(svg) and "e+" not in svg

def test_trend_band_threshold_and_slots():
    svg = trend_chart([2.0, 3.0], label="x", band=(1.0, 4.0), threshold=3.5, slots=12)
    assert '<rect class="band"' in svg and '<line class="threshold"' in svg

def test_trend_fixed_domain():
    a = trend_chart([0.5], label="x", domain=(0.0, 1.0), height=56)
    assert 'cy="28.0"' in a  # 0.5 on a 0–1 domain, 6px padding top/bottom, sits mid-height

def test_strip_bands_ours_and_tick():
    svg = range_strip(label="Cycle time", ours=7.5, bands=[(3.1, 5.6, 1)], tick=3.1, ours_status="red")
    assert '<rect class="r1"' in svg and '<line class="tick"' in svg and 'class="ours red"' in svg
    assert _coords_inside(svg)

def test_strip_open_ended_bands_reach_the_edges():
    svg = range_strip(label="x", ours=3.0, bands=[(None, 0.23, 1), (0.23, 1, 2), (1, 5, 3), (5, None, 4)])
    assert svg.count('<rect class="r') == 4 and _coords_inside(svg)

def test_strip_without_ours_or_values():
    assert '<rect class="ours' not in range_strip(label="x", ours=None, bands=[(1, 2, 1)])
    assert 'aria-label="x: no data"' in range_strip(label="x", ours=None, bands=[])

def test_forecast_bar_band_and_target():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 15),
                       p50=date(2027, 1, 8), p85=date(2027, 2, 1))
    assert '<rect class="finish"' in svg and '<line class="target"' in svg and "2026-11-30" in svg and "2027-01-15" in svg

def test_forecast_bar_beyond_and_no_target():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=None, p50=date(2027, 3, 1), p85=None)
    assert 'class="finish beyond"' in svg and ">beyond<" in svg and '<line class="target"' not in svg
    assert ">beyond<" in forecast_bar(label="f", today=date(2026, 11, 30), target=None, p50=None, p85=None)

def test_burnup_lines_and_gap():
    svg = burnup_chart(label="b", weeks=["2026-W40", "2026-W41", "2026-W42"], done=[1, 3, 3], scope=[4, 5, 7])
    assert all(s in svg for s in ('class="gap"', 'class="scope"', 'class="done"', ">2026-W40<", ">2026-W42<"))

def test_burnup_empty_and_single_week():
    assert 'aria-label="b: no data"' in burnup_chart(label="b", weeks=[], done=[], scope=[])
    one = burnup_chart(label="b", weeks=["2026-W40"], done=[1], scope=[4])
    assert one.count("<circle") == 2 and "<polyline" not in one

def test_labels_are_escaped():
    for svg in (trend_chart([1.0], label='A & <B> "c"'),
                range_strip(label='A & <B> "c"', ours=1.0, bands=[(0, 2, 1)])):
        assert 'aria-label="A &amp; &lt;B&gt; &quot;c&quot;"' in svg and "<B>" not in svg

def test_chart_css_keeps_svgs_inside():
    from em.render import CSS
    assert "svg.chart{display:block;max-width:100%" in CSS

def test_charts_are_deterministic():
    args = dict(label="x", band=(1.0, 4.0))
    assert trend_chart([1.0, 2.0, None, 3.0], **args) == trend_chart([1.0, 2.0, None, 3.0], **args)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_charts.py -q`. Expected: FAIL (ModuleNotFoundError `em.charts`).
- [ ] **Step 3: Implement** `src/em/charts.py` to the signatures and geometry above. Add `"charts"` to `CORE` in `tests/test_architecture.py` and append the chart CSS to `render.CSS`.
- [ ] **Step 4: Run** `uv run pytest tests/test_charts.py tests/test_architecture.py tests/test_render.py -q`. Expected: PASS. Then run `uv run python scripts/regen_goldens.py` (CSS only changes) and `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add src/em/charts.py src/em/render.py tests/test_charts.py tests/test_architecture.py tests/fixtures
git commit -m "feat(charts): inline-SVG trend, range strip, forecast bar, burn-up and status marks"
```

---

### Task 3: Dashboard layout (header, Address first, areas)

**Files:**
- Modify: `src/em/health/colour.py` (`MetricColour`, `metric_colour`)
- Modify: `src/em/health/page.py` (`_tag`, `_metric_li`, `_tile`, `render_html`; drop `SYMBOLS` and the `sparkline` import)
- Modify: `tests/test_health_page.py`, `tests/test_health_colour.py`
- Regenerate: `tests/fixtures/health/expected.html`

**Interfaces:**
- Consumes: `status_mark`, `trend_chart` (Task 2).
- Produces: `MetricColour.limits: tuple[float | None, float | None] = (None, None)` (the latest closed row's `(lower, upper)`) and `MetricColour.threshold: float | None = None` (for `role == "threshold"`: `ref.yellow_above` if set, else `ref.red_above`). Both are fields with defaults, appended after `sparkline`. Every `MetricColour(...)` in `metric_colour` passes them (the no-closed-rows case keeps the defaults). `_metric_dict` is unchanged.
- Produces: `_tag(colour) -> str` = `<span class="{colour}">{status_mark(colour)} {LABELS[colour]}</span>`. `_trend(m: MetricColour) -> str` = `trend_chart(m.sparkline, label=…, status=m.colour, band=m.limits if any(m.limits) else None, threshold=m.threshold, slots=SPARKLINE_LEN)`, with label `f"{m.metric_id}: last {len(m.sparkline)} periods"` + `f"; normal range {lo:g} to {hi:g}"` when both limits are present + `f"; limit {t:g}"` when there is a threshold.

Markup (exact; CSS is the implementer's, within the Global Constraints):
- Header, unchanged text: `<h1>`, `.meta`, the banner, then `<p class="overall">Overall: {_tag(colour)} · {reds} red, {yellows} yellow areas</p>`. The sentence keeps today's wording; the spec's sample sentence is not adopted (see the note at the end).
- Address first, only when there are entries: `<section class="address" aria-label="Address first"><h2>Address first</h2><ol class="af">` with each entry `<li class="{a.colour}"><span class="badge">{BADGES[i]}</span> <span class="area">{a.name}</span> {_tag(a.colour)}: <span class="reason">{m.reason}</span>{_trend(m)}</li>`, then `</ol></section>`. CSS: a grid with columns `auto minmax(0,1fr) 240px`; under 600 px the chart drops to its own row at 100% width.
- Areas: `<div class="grid">`, with each area as `<section class="area {a.colour}" aria-labelledby="area-{a.area_id}"><h3 id="area-{a.area_id}">{_tag(a.colour)} {a.name}{badge}</h3><ul class="metrics">…</ul></section>`. There is no `<details>` and no click to open. Grid: 2 columns at ≥ 900 px, 1 below, gap `var(--s6)`. `.area` has `border-top:1px solid var(--line)`; `.area.red`/`.area.yellow` get `border-top:2px solid var(--red|--amber)`. No backgrounds.
- Metric row: `<li class="metric {m.colour}"><span class="id">{id}</span><span class="val">{value}{period}</span>{_tag(m.colour)}{_trend(m)}<span class="reason">{reason}</span>{note}</li>`. Here `value` = `format_value(...)` (empty for health checks) and `period` = ` <span class="period">({period})</span>` (empty for health checks); `.val` is always emitted. CSS grid areas: `"id status" "val chart" "reason reason" "note note"`, columns `minmax(0,1fr) auto`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_health_colour.py`:
```python
def test_metric_colour_carries_latest_limits_and_threshold():
    # signal metric: rows with lower/upper; the last closed row's limits are kept
    assert mc.limits == (2.0, 8.0) and mc.threshold is None
    # threshold metric (yellow_above=0, red_above=5) → threshold 0; only red_above=5 → 5
```
In `tests/test_health_page.py`, update these tests:
- `test_self_contained_no_external`: replace `"<details>" in html` with `"<details" not in html and 'class="grid"' in html`.
- `test_ribbon_badges_match_ranking`: on the tile, `re.search(rf"</span> {re.escape(a.name)} {badge}</h3>", html)`; in Address first, `re.search(rf'<li class="(?:red|yellow)"><span class="badge">{badge}</span> <span class="area">{re.escape(a.name)}</span>', html)`.
- `test_fraction_shown_as_percentage`: expect `'<span class="id">commitment.say_do</span><span class="val">90% <span class="period">(W47)</span></span>'`.
- Delete `test_sparkline_breaks_on_none` and the `sparkline` import (Task 2 covers it).

Add these tests:
```python
def test_no_emoji_and_every_status_has_mark_and_word(tmp_path):
    html = render_html(model(tmp_path))
    assert not any(e in html for e in "🔴🟡🟢⚪")
    for word in ("Red", "Yellow", "Green", "Grey"):
        assert re.search(rf'<svg class="mark"[^>]*>.*?</svg> {word}</span>', html)

def test_metric_rows_have_trend_charts_with_ranges(tmp_path):
    m = model(tmp_path)
    html = render_html(m)
    assert 'aria-label="flow.cycle_time: last 12 periods; normal range 2 to 8"' in html
    assert 'aria-label="followthrough.overdue_items: last 1 periods; limit 0"' in html
    assert html.count('<svg class="chart trend"') == sum(len(a.metrics) for a in m.areas) + len(m.address_first)

def test_json_has_no_chart_fields(tmp_path):
    obj = json.loads(render_json(model(tmp_path)))
    for a in obj["areas"]:
        for m in a["metrics"]:
            assert "limits" not in m and "threshold" not in m
```
(If the fixture's say-do or follow-through period counts differ, take the exact label from the built page and pin it. The point is that the label states the range and the limit.)

- [ ] **Step 2: Run** `uv run pytest tests/test_health_page.py tests/test_health_colour.py -q`. Expected: the new and updated tests FAIL.
- [ ] **Step 3: Implement** the `MetricColour` fields and the new markup and CSS above.
- [ ] **Step 4: Run** `uv run python scripts/regen_goldens.py health`, read `git diff tests/fixtures/health/expected.html` (the same metric ids, values, reasons and badges, in the same order), then `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add src/em/health/colour.py src/em/health/page.py tests/test_health_page.py tests/test_health_colour.py tests/fixtures/health/expected.html
git commit -m "feat(dashboard): open area grid, Address first rows, trend charts and status marks"
```

---

### Task 4: Learning from other teams and DORA band strips

**Files:**
- Modify: `src/em/health/page.py` (`_learning_section`, `LEARNING_CSS`, `DashboardModel`, `build_model`, new `dora_strip_bands`)
- Modify: `src/em/health/cli.py` (`build` command: load the bands)
- Modify: `tests/test_health_page.py`, `tests/test_compare_report.py::test_learning_view_shows_spec_content` (should still pass unchanged; adjust only if markup inside `sec` moved)

**Interfaces:**
- Consumes: `range_strip`, `status_mark` (Task 2); `em.stats.bands.Bands`, `load_bands`; `em.compute.BANDED`, `BANDS_FILE`.
- Produces:
  - `dora_strip_bands(bands: Bands, metric_id: str) -> tuple[tuple[float | None, float | None, int], ...] | None`. It returns `None` when `metric_id` is not in `BANDED`, has no table, or has edges that are not strictly monotone. Otherwise it returns four bands in ascending value order. For a `min`/`min_exclusive` table (higher is better) these are low (1), medium (2), high (3) and elite (4); for a `max`/`max_exclusive` table (lower is better), elite (4), high (3), medium (2) and low (1).
  - `build_model(..., learning=None, bands: Bands | None = None)`.
  - `DashboardModel.band_strips: dict[str, tuple[tuple[float | None, float | None, int], ...]] | None = None` holds only the area metrics whose `dora_strip_bands` is not None, and is never serialised.
- CLI: in `em dashboard build`, `bands = load_bands(Path(config) / BANDS_FILE)` inside `try … except (OSError, ValueError, yaml.YAMLError): bands = None`, passed to `build_model`.

Markup:
- Learning table: the columns and their order stay the same. The **Company range** cell becomes `<td class="rng">{strip}<span>{fmt_range(...)}</span></td>`, where `strip = range_strip(label=…, ours=m["ours"], bands=[(m["p25"], m["p75"], 2)], tick=m["p25"] if m["direction"] == "lower_better" else m["p75"], ours_status={"worse": "red"}.get(m["position"]))`. The strip's label is the plain text `f"{label}: ours {ours}; company middle half {range}; top quarter {tq}"`, built from `html.unescape` of the same `d.fmt_value`/`d.fmt_range` strings shown in the cells. The Position cell gets `status_mark("red")` before "Needs attention" and `status_mark("green")` before "Better than most"; "Within range" gets no mark.
- Biggest gaps: each `<li>` keeps its text and gains a strip: bands `[(r["p25"], r["p75"], 2)]`, ours `g["ours"]`, tick `g["top_quarter"]`, `ours_status="red"`, and a label in the same form.
- Diverging trends: unchanged text, compact rows.
- DORA strip in a metric row: when `model.band_strips` has `m.metric_id` and `m.value is not None`, insert `range_strip(label=f"{m.metric_id}: {value} against the DORA 2024 bands, low to elite", ours=m.value, bands=…, ours_status=m.colour if m.colour in ("red", "yellow") else None)` right after the trend chart, where `value` is the unescaped `format_value` output.

- [ ] **Step 1: Write the failing tests** in `tests/test_health_page.py`

```python
from em.compute import BANDS_FILE
from em.stats.bands import load_bands
BANDS = load_bands(ROOT / "config" / BANDS_FILE)

def test_dora_strip_bands_only_for_monotone_clusters():
    assert dora_strip_bands(BANDS, "dora.deploy_frequency") == ((None, 0.23, 1), (0.23, 1, 2), (1, 5, 3), (5, None, 4))
    assert dora_strip_bands(BANDS, "dora.lead_time") == ((None, 24, 4), (24, 168, 3), (168, 720, 2), (720, None, 1))
    assert dora_strip_bands(BANDS, "dora.change_failure_rate") is None
    assert dora_strip_bands(BANDS, "dora.recovery_time") is None
    assert dora_strip_bands(BANDS, "flow.cycle_time") is None

def test_dashboard_draws_a_dora_strip_when_bands_are_given(tmp_path):
    m = build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [], bands=BANDS)
    html = render_html(m)
    # value text is format_value(3.0, cat() unit), unescaped; pin it from the built page if the unit adds a word
    assert 'aria-label="dora.deploy_frequency: 3' in html and 'against the DORA 2024 bands, low to elite"' in html
    assert html.count('<svg class="chart strip"') == 1
    assert "band_strips" not in render_json(m) and render_json(m) == render_json(model(tmp_path))

def test_learning_rows_have_range_strips(tmp_path):
    html = _html(tmp_path, LEARNING)
    sec = html[html.index('<section class="learning">'):]
    assert sec.count('<svg class="chart strip"') == 2  # one table row, one gap
    assert 'aria-label="Cycle time: ours 7.5 days; company middle half 3.1–5.6 days; top quarter 3.1 days"' in sec
    assert 'class="ours red"' in sec and "<th>Teams</th>" in sec
```
(Pin the exact `ours`/range text from `d.fmt_value`/`d.fmt_range` if the unit words render differently. The label must carry the same strings as the cells.)

- [ ] **Step 2: Run** `uv run pytest tests/test_health_page.py tests/test_compare_report.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `dora_strip_bands`, the `bands` parameter, the model field, the CLI load and the learning markup.
- [ ] **Step 4: Run** `uv run python scripts/regen_goldens.py health`. The health golden is built without bands or learning, so it should not change; confirm with `git diff --exit-code tests/fixtures/health/expected.html` (any change must be CSS only). Then run `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add src/em/health/page.py src/em/health/cli.py tests/test_health_page.py tests/test_compare_report.py tests/fixtures/health/expected.html
git commit -m "feat(dashboard): range strips for learning from other teams and DORA bands"
```

---

### Task 5: Planning page (project sections, forecast bar, burn-up, trend, what-if restyle)

**Files:**
- Modify: `src/em/plan/page.py` (`PlanningModel`, `build_planning_model`, new `burnup`, replace `_table`/`_chance_cell` with `_project_section`, `_whatif` trend, `_sprint_card` restyle, `CSS`)
- Modify: `src/em/render.py` (delete `sparkline`; keep `SPARKLINE_LEN`, which `em.health.colour` imports)
- Modify: `tests/test_plan_page.py`
- Regenerate: `tests/fixtures/plan/expected.html`
- Do not modify: `src/em/plan/whatif.js`

**Interfaces:**
- Consumes: `trend_chart`, `forecast_bar`, `burnup_chart`, `status_mark` (Task 2); `em.plan.history.ProjectSeries`.
- Produces:
  - `burnup(series: ProjectSeries, remaining: float) -> dict` returns `{"weeks": list[str], "done": list[float], "scope": list[float]}`, using the formula in Findings. An empty series gives empty lists.
  - `PlanningModel.burnups: tuple[dict, ...] = ()` is aligned with `projects` by index and filled in the existing loop from `series` and `fc.remaining`. It appears in neither `model_dict` nor `_data_block`.
  - `_project_section(i: int, p: dict, b: dict) -> str`.

Markup:
- `<h2>Projects</h2>` is followed by one `<section class="project {colour}" aria-labelledby="pj-{i}">` per project, where colour = `STATUS_COLOUR.get(p["status"], "grey")`. Contents, in the old column order:
  1. `<h3 id="pj-{i}"><a href="#wi-{i}" data-open="wi-{i}">{name}</a></h3>`;
  2. `<p class="meta">{kind text} · Target {target or "—"}</p>`;
  3. `<p class="chance"><span class="big">{_pct(tracked_chance)}</span> <span class="{colour}">{status_mark(colour)} {STATUS_TEXT[status]}</span></p>`;
  4. when `p["inputs"]`, `forecast_bar(label=f"{name}: finish 50% by {p50 or BEYOND}, 85% by {p85 or BEYOND}; target {target or 'none'}", today=…, target=…, p50=…, p85=…)`;
  5. when `b["weeks"]`, `burnup_chart(label=f"{name}: burn-up over {n} closed weeks, {done[-1]:g} of {scope[-1]:g} {unit} done; scope {scope[0]:g} to {scope[-1]:g}", …)`;
  6. `<p class="meta">4-week trend</p>` and `trend_chart(p["trend"], label=f"{name}: tracked chance over the last 28 days", status=colour, domain=(0.0, 1.0), slots=28)`;
  7. flags as `<ul class="flags">` with one `<li>` per flag text, or `<p class="meta">—</p>` when there are none.
  The no-projects message stays the same.
- CSS: `.big`/`.chance .big` is 2.5rem, weight 600, tabular. Projects stack with gap `var(--s7)` and `border-top:1px solid var(--line)` (2 px red/amber for off/at risk). The charts are full-width up to 480 px.
- The scope what-if's `Trend (4 weeks): {sparkline}` becomes `Trend (4 weeks):` followed by the same `trend_chart` call.
- What-if `<details>`, the sprint card and every JS hook listed in Findings keep their exact element, class, id and data attributes. Only the CSS changes:
  - cards lose their background and radius in favour of `border-top`;
  - `.wi` uses `--amber`;
  - `ol.ranked li.will/.coin/.wont` keep their `border-left` in `--green`/`--amber`/`--red`;
  - `svg.hist .bar{fill:var(--range-3)}`, `.beyond{fill:var(--range-1)}`, `.target{stroke:var(--text)}`;
  - controls get `gap:var(--s2) var(--s4)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_plan_page.py`

```python
def test_burnup_scope_reconstructs_from_remaining():
    s = ProjectSeries(weeks=["2026-W40", "2026-W41", "2026-W42"], done=[1.0, 2.0, 0.0], added=[0.0, 1.0, 2.0])
    assert burnup(s, 4.0) == {"weeks": s.weeks, "done": [1.0, 3.0, 3.0], "scope": [4.0, 5.0, 7.0]}
    assert burnup(ProjectSeries(weeks=[], done=[], added=[]), 3.0) == {"weeks": [], "done": [], "scope": []}

def test_project_sections_have_charts(tmp_path):
    model, page = _build(tmp_path)
    assert page.count('<section class="project') == len(model.projects) == 2
    assert page.count('<svg class="chart fbar"') == 2 and page.count('<svg class="chart burnup"') == 2
    assert 'aria-label="Alpha: tracked chance over the last 28 days"' in page
    assert '<a href="#wi-0" data-open="wi-0">Alpha</a>' in page and "●" not in page

def test_burnups_never_reach_json_or_the_data_block(tmp_path):
    model, page = _build(tmp_path)
    assert len(model.burnups) == 2 and "burnups" not in render_planning_json(model)
    assert set(json.loads(_data_block(page))) == {"sprint", "projects"}

def test_chart_labels_escape_project_names(tmp_path):
    _, page = _build(tmp_path)
    assert 'aria-label="Beta &amp; &lt;Co&gt;: burn-up over' in page
    assert "<Co>" not in page.replace(_data_block(page), "")

def test_project_without_forecast_has_no_bar(tmp_path):
    model, _ = _build(tmp_path)
    p = {**model.projects[1], "inputs": {}, "notes": ["No forecast"]}
    html = render_planning_html(replace(model, projects=[p], burnups=(model.burnups[1],)))
    assert '<svg class="chart fbar"' not in html and '<section class="project' in html

def test_whatif_hooks_survive(tmp_path):
    _, page = _build(tmp_path)
    for hook in ('<details class="whatif card" id="wi-0" data-project="0"', 'id="wi-sprint"', 'data-out="-1"',
                 'data-o="out"', 'data-o="range"', 'data-o="status"', 'data-o="chance"', 'data-o="target"',
                 'data-o="p50"', 'data-o="p85"', 'data-o="p95"', 'data-o="cut"', 'data-o="hist"',
                 'class="wi" hidden', 'class="wi wi-scope" hidden', 'class="wi wi-cut" hidden', "data-reset",
                 '<input type="date"', "<select>", '<input type="number"', '<ol class="ranked">',
                 '<li class="cut" role="slider"', 'class="cut-label"', 'class="pc"', 'class="band"'):
        assert hook in page, hook
```
In `test_model_contents`, update `'aria-label="Last 28 days"'` to `'aria-label="Alpha: tracked chance over the last 28 days"'`.

- [ ] **Step 2: Run** `uv run pytest tests/test_plan_page.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `burnup`, `burnups`, `_project_section`, the trend swap and the CSS. Delete `render.sparkline`. Check with `grep -rn "sparkline(" src tests`: the only remaining hits are `MetricColour.sparkline` field uses.
- [ ] **Step 4: Run** `git diff --exit-code main -- src/em/plan/whatif.js` (no output), `uv run pytest tests/test_plan_whatif_js.py tests/test_plan_page.py -q`, `uv run python scripts/regen_goldens.py plan`, read the golden diff, then `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add src/em/plan/page.py src/em/render.py tests/test_plan_page.py tests/fixtures/plan/expected.html
git commit -m "feat(plan): project sections with forecast bar, burn-up and trend chart"
```

---

### Task 6: VP page

**Files:**
- Modify: `src/em/compare/vp_page.py` (`_row`, `render_html`, `VP_CSS`)
- Modify: `tests/test_compare_vp_page.py`
- Regenerate: `tests/fixtures/compare/expected_vp.html`

**Interfaces:**
- Consumes: `range_strip`, `status_mark` (Task 2). The VP page reads only the `VpModel.model_dump()` keys it reads today.
- Produces: no new model fields. `VpModel`, `VpArea` and `VpMetric` are untouched.

Markup:
- Header: same structure (`h1`, `.subtitle`, `.meta`), with the Task 1 styles.
- Ranged row: the Company range cell becomes `<td class="rng">{range_strip(label=f"{label}: ours {ours}; company middle half {range}", ours=m["ours"], bands=[(lo, hi, 2)], ours_status={"Needs attention": "red"}.get(m["position"]))}<span>{fmt_range(...)}</span></td>`, using `html.unescape` of the displayed strings for the label. There is **no tick**, because there is no top-quarter field. The Position cell becomes `<td{cls}>{mark}{position}</td>`, with `mark = status_mark("red") + " "` for "Needs attention", `status_mark("green") + " "` for "Better than most", and `""` otherwise.
- Rows without a range, and ours-only rows, keep their exact markup (`colspan="3" class="why"`, and `<tr><th scope="row">Cycle time</th><td>4.2 days</td></tr>`).
- Focus: drop the box. Use `border-top:1px solid var(--line)`, padding `var(--s4) 0` and an `h2` in serif.
- `VP_CSS`: tables `border-collapse`, rows `border-top:1px solid var(--line)`, `td.rng svg{width:160px}` (max-width 100%). Keep `.tw{overflow-x:auto}` and the `max-width:600px` rule.

- [ ] **Step 1: Write the failing tests** in `tests/test_compare_vp_page.py`

```python
def test_vp_strip_for_every_ranged_metric():
    m = sample_model()
    out = render_html(m)
    ranged = [x for a in m["areas"] for x in a["metrics"] if x["range"] is not None]
    assert out.count('<svg class="chart strip"') == len(ranged) > 0
    assert '<line class="tick"' not in out  # no top-quarter field on the VP model
    first = ranged[0]
    assert f'aria-label="{first["label"]}: ours ' in out

def test_vp_position_marks_carry_words():
    out = render_html(sample_model())
    assert re.search(r'<svg class="mark"[^>]*>.*?</svg> Needs attention', out)

def test_vp_model_fields_unchanged():
    assert list(VpMetric.model_fields) == ["metric", "label", "unit", "ours", "status", "range", "n_teams",
                                           "position", "text", "trend", "company_trend"]
    assert list(VpModel.model_fields) == ["team", "timezone", "built_at", "data_as_of", "stale", "stale_reason",
        "stale_after", "enabled", "window_weeks", "areas", "focus", "footer_n", "company_data_as_of", "excluded_teams"]
```
(Use the sample model's metrics: if no row there is "Needs attention", pin the mark test to whichever marked position it has.) `test_vp_disabled_ours_only`, `test_vp_disabled_rows_have_no_empty_cell` and `test_vp_reason_cells_are_not_display_block` must pass unchanged.

- [ ] **Step 2: Run** `uv run pytest tests/test_compare_vp_page.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the markup and CSS above.
- [ ] **Step 4: Run** `uv run python scripts/regen_goldens.py vp`, read the diff (the same labels, values, ranges, words and order), then `uv run pytest tests/test_public_outputs.py tests/test_architecture.py tests/test_compare_vp_page.py -q` and `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add src/em/compare/vp_page.py tests/test_compare_vp_page.py tests/fixtures/compare/expected_vp.html
git commit -m "feat(vp): range strips, position marks and the shared header style"
```

---

### Task 7: Screenshot script, JSON parity and final verification

**Files:**
- Create: `scripts/page_shots.py`

**Interfaces:**
- Produces: `uv run python scripts/page_shots.py --out DIR [--repo PATH] [--now 2026-11-30T09:00:00+00:00] [--seed 1] [--chrome PATH] [--skip-generate] [--no-overflow-check]`. `--repo` is the checkout whose `em` builds the pages (default: this repo) and runs as `uv run --project REPO em …`. `DIR` must be outside the repo; the script refuses a path inside `git rev-parse --show-toplevel`.

Behaviour:
1. `em demo generate --out DIR/demo --seed SEED --now NOW --force`.
2. Build the 7 pages into `DIR/pages/`, each with `--config DIR/demo/config --data DIR/demo/data --now NOW`:
   - `dashboard build --team {ATL,BOR,COB,DUN}` → `{team}-dashboard.html`;
   - `plan build --team {BOR,ATL}` → `{team}-plan.html`;
   - `compare build-vp --team ATL` → `vp.html`.
   Run the same 7 commands with `--json` (no `--out`) and write the output to `DIR/json/{name}.json`.
3. For each page, at widths 1440 (height 2600) and 390 (height 6000), take a light shot and a dark shot.
   - The dark shot renders a temp copy with `(prefers-color-scheme:dark)` → `all` and `color-scheme:light dark` → `color-scheme:dark`. It asserts that both replacements happened.
   - Chrome is run as `CHROME --headless=new --hide-scrollbars --virtual-time-budget=5000 --window-size=W,H --screenshot=DIR/shots/{name}-{W}-{mode}.png file://…`. The default `CHROME` is `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`.
   - That gives 28 PNGs.
4. Overflow check at 390: render a temp copy with `<script>document.body.setAttribute("data-sw",document.documentElement.scrollWidth)</script>` injected before `</body>`, using `--dump-dom --window-size=390,2000`. Parse `data-sw`, print `name: scrollWidth`, and exit 1 if any value is over 390. The check is verification-only; the published pages are never changed.

- [ ] **Step 1: Write `scripts/page_shots.py`** as above (stdlib only: `argparse`, `subprocess`, `pathlib`, `re`, `tempfile`).
- [ ] **Step 2: Before shots.** `git worktree add --detach "$SCRATCH/before" main`, then `uv run python scripts/page_shots.py --repo "$SCRATCH/before" --out "$SCRATCH/shots-before"`. The overflow check may fail on `main`; that is a finding, not a blocker (pass `--no-overflow-check`, a flag the script provides). Expected: 28 PNGs plus `json/`.
- [ ] **Step 3: After shots.** `uv run python scripts/page_shots.py --out "$SCRATCH/shots-after"`. Expected: 28 PNGs, `json/`, and every 390 px `scrollWidth` ≤ 390 (exit 0).
- [ ] **Step 4: JSON parity.** `diff -r "$SCRATCH/shots-before/json" "$SCRATCH/shots-after/json"`. Expected: no output.
- [ ] **Step 5: Goldens and suite.** `uv run python scripts/regen_goldens.py && git diff --exit-code tests/fixtures` (no output), `git diff --exit-code main -- src/em/plan/whatif.js` (no output), and `uv run pytest -q` (all pass, 1381 + new).
- [ ] **Step 6: Scripts check.** For each of the 7 pages, `grep -o "<script" DIR/pages/*.html | sort | uniq -c`: the dashboard and VP pages have 1 each; plan pages have 2 (the data block and the inline script). `grep -c "fonts.googleapis.com" DIR/pages/*.html` gives 1 per page, and no other `https://` appears.
- [ ] **Step 7: Hand over.** List the 28 after-PNG paths and their before counterparts for the controller's review (all four dashboards, both plan pages and the VP page, at 1440/390, light/dark). Remove the `before` worktree with `git worktree remove "$SCRATCH/before"`.
- [ ] **Step 8: Commit**

```bash
git add scripts/page_shots.py
git commit -m "chore(scripts): demo page screenshots, JSON dumps and 390px overflow check"
```

---

## Notes for Bryan (interpretations)

- **Overall sentence.** The spec's example "Red: 5 areas need attention, 2 to watch" conflicts with "same wording". The plan keeps today's sentence ("Overall: Red · 1 red, 2 yellow areas") with the new mark in place of the emoji.
- **VP top quarter.** `VpMetric` has no direction or top-quarter value, and the spec forbids new VP data, so VP strips show the company range and ours only. Adding the tick would need one `top_quarter: Number | None` field on `VpMetric` (it is public: the rounded p25 or p75).
- **DORA strips.** These are drawn only for clusters with strictly ordered edges (deploy frequency, lead time). CFR and recovery clusters overlap in the 2024 report, so those rows keep their band word without a strip.
- **Address first heading.** It gains a visible "Address first" heading (the text was already its aria-label).
