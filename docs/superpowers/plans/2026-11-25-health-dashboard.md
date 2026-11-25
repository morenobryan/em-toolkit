# Health Dashboard (Project 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a private team-health page with a fixed grid of area tiles, an "Address first" ribbon and an overall light. Every colour and rank is decided in tested code. The page is fed by Project 1 metrics, a new after-hours metric, Project 2 follow-through data, and team health-check ratings recorded in retros.

**Architecture:** A new `em.health` package does four things:
- loads `config/health.yaml`;
- turns stored metric rows into metric colours, area colours, an overall light and a ranking;
- detects staleness from the run log;
- renders one self-contained HTML page plus a JSON model.

Two small `em dashboard` commands ingest follow-through counts and health-check ratings as snapshot rows. The cloud sync run builds the page and republishes it as a private artifact.

**Tech Stack:** Python ≥3.12 via uv (existing), pydantic v2, typer, pytest. No new runtime dependencies. The HTML uses inline CSS and SVG only.

**Spec:** `docs/superpowers/specs/2026-11-25-health-dashboard-design.md`

## Global Constraints

- The layout is B1: fixed tile order from `health.yaml`, a ribbon with at most 3 entries, ①②③ badges, and the overall light.
- Overall is never an average: red if any area is red, else yellow if any is yellow, else green. Show counts of red and yellow areas.
- Metric colours (spec §7.2):
  - Red: XmR `beyond_limit` on the wrong side, DORA band `low`, a threshold red range, or a health-check `red` rating.
  - Yellow: `run_of_8` or `3_of_4_near_limit` on the wrong side, DORA band `medium`, a threshold yellow range, a health-check `yellow` rating, or a health-check `green` rating with a `down` trend.
  - Green: status `ok` and none of the above.
  - Grey: status `insufficient_data`, `not_configured` or `low_n`; no data; or a health-check topic not rated within the last 45 days.
- Only the latest closed period is ever coloured. Rows with `extras.open_period` are skipped.
- Ranking keys in order: colour (red before yellow), area weight (higher first), recency (first seen in the latest closed period comes first), then fixed area order.
- Follow-through thresholds: red above 5, yellow 1–5.
- After-hours means outside 08:00–19:00 on working days, plus all of weekends and holidays, in the team timezone. Events are PR created, PR merged and review submitted, by identity-map people only. `min_n: 10`.
- Stale banner: shown when the last successful `em run` missed 2 or more scheduled slots (weekdays at 08:07, 10:07, 12:07, 14:07, 16:07 and 18:07, team timezone), or when the last run was partial or failed.
- Health-check topics, verbatim: Easy to release, Health of codebase, Suitable process, Fun, Sustainable pace, Teamwork, Support, Mission, Pawns or players.
  - Wellbeing: Fun, Sustainable pace.
  - Developer experience: Easy to release, Health of codebase, Suitable process.
  - Culture: Teamwork, Support, Mission, Pawns or players.
- Health-check ratings: green, yellow or red, plus a trend of up, flat or down. Each needs an evidence quote of at most 200 characters, and is allowed for retros only. Topics come from config only, with no duplicates.
- Nothing per person on the page: no names, no per-person values, no Action Item text (counts only). Health-check entries say "team's own rating, not a measured score".
- Determinism: the same input gives byte-identical HTML and JSON apart from the build timestamp. No number is computed by the model.
- `dashboard.yaml` lives in the data repo, and all writes go through `writable_*`, following the Project 2 P3 pattern. `health.yaml` lives in the code repo and is not personal.
- Skills follow Project 1 and 2 rules: `uv run em ...` only, no agent-specific tool names, and data pushes with `-m`.
- No live network in tests. Synthetic data only. Synthetic additions are opt-in.

## Review Focus

1. **A metric whose latest row is the open week** is coloured from the previous closed week, never from the partial one. (Task 3)
2. **A team with no deploys yet, or a not-configured section**: those metrics are grey with a reason. An area whose metrics are all grey is grey, never green. (Task 3)
3. **Monday 07:30 after a quiet weekend**: no stale banner, because the last expected slot was Friday 18:07. A run that missed Friday 16:07 and 18:07 does show the banner. (Task 4)
4. **A health-check topic rated green ↓ at the last retro**, or not rated for 50 days: it shows yellow or grey with the date in its reason. (Task 3)
5. **An HTML injection attempt in a team name or metric reason** (e.g. `<script>`): the output is escaped. (Task 5)

---

## File Structure

```
config/health.yaml                     areas, metrics, roles, thresholds, topics, slots
src/em/health/__init__.py
src/em/health/config.py                HealthConfig model + load; dashboard.yaml model + writable path
src/em/health/rows.py                  load latest snapshot rows per metric (store → MetricRow)
src/em/health/colour.py                metric colour + reason, area colour, overall, ranking
src/em/health/stale.py                 slot schedule + staleness from run log
src/em/health/page.py                  model → HTML (escaped, self-contained) and JSON
src/em/metrics/wellbeing.py            wellbeing.after_hours_share
src/em/health/followthrough.py         follow-through counts → MetricRows
src/em/health/healthcheck.py           health-check ratings → MetricRows
src/em/ceremonies/capture.py           (modify) optional health_check section + validation
src/em/compute.py                      (modify) include compute_wellbeing
config/metrics.yaml                    (modify) catalogue entries for the new metric ids
src/em/cli.py                          (modify) `dashboard` sub-app
skills/em-health-setup/SKILL.md, skills/em-health/SKILL.md, skills/em-capture/SKILL.md (modify)
schedules/sync.md (modify), docs/health-check.md, docs/setup.md (modify)
tests/test_health_*.py, tests/test_wellbeing.py, tests/test_capture.py (extend), tests/test_skills.py (extend)
```

---

### Task 1: Health config and dashboard settings

**Files:**
- Create: `config/health.yaml`, `src/em/health/__init__.py`, `src/em/health/config.py`
- Modify: `src/em/cli.py` (new `dashboard` sub-app with `set-url`, `show-config`)
- Test: `tests/test_health_config.py`

**Interfaces:**
- Consumes: `em.config.ConfigModel`, `em.config.load_catalogue`, and `em.store.jsonl.atomic_write`.
- Produces (`em.health.config`):
  - `Role = Literal["signal","band","threshold","health_check"]`
  - `Direction = Literal["higher_better","lower_better"]`
  - `MetricRef(id: str, direction: Direction, role: Role, red_above: float | None = None, yellow_above: float | None = None)`: thresholds are used only by role `threshold`, where red means `value > red_above` and yellow means `value > yellow_above` (or `value >= 1`).
  - `Area(id: str, name: str, order: int, weight: float = 1.0, metrics: list[MetricRef])`
  - `HealthConfig`:
    - `areas: list[Area]`
    - `health_check_topics: list[str]`
    - `health_check_max_age_days: int = 45`
    - `slots: list[str]` (default `["08:07","10:07","12:07","14:07","16:07","18:07"]`)
    - `stale_missed_slots: int = 2`
    - `after_hours: AfterHours`, where `AfterHours(start: str = "08:00", end: str = "19:00")`
  - `load_health(path) -> HealthConfig` validates:
    - area orders are unique;
    - every health_check metric id is `health_check.<slug>`, where the slug is a configured topic (lowercased, spaces to `_`);
    - every metric of another role exists in the catalogue.

    Signature: `load_health(path: Path, catalogue: Catalogue) -> HealthConfig`.
  - `DashboardConfig(artifact_url: str | None = None)` plus `dashboard_path(config_dir, data_dir) -> Path` (returns `<data>/config/dashboard.yaml` if it exists, else None) and `writable_dashboard_path(data_dir) -> Path`.
  - `topic_slug(topic: str) -> str`.
- CLI:
  - `uv run em dashboard set-url URL` writes only to the data repo.
  - `uv run em dashboard show-config [--json]`.
- `config/health.yaml` holds the seven areas with exactly the metric lists from spec §2.2:
  - Follow-through: `followthrough.overdue_items` and `followthrough.stale_retro_tickets` (threshold role, `red_above: 5`, `yellow_above: 0`).
  - Wellbeing adds `wellbeing.after_hours_share` (signal, lower_better).

  Directions:
  - `flow.cycle_time`, `flow.lead_time`, `dora.change_failure_rate`, `dora.recovery_time`, `dora.rework_rate`, `velocity.cv`, `pr.time_to_first_review`, `pr.time_to_merge`: lower_better.
  - `flow.throughput`, `dora.deploy_frequency`, `commitment.say_do`, `forecast.backtest_calibration`: higher_better.

  DORA metrics with bands use role `band`, with a `signal` fallback (see Task 3). The four DORA keys are role `band`, and `dora.rework_rate` is role `signal`.

- [ ] **Step 1: Write the failing tests**

```python
def test_health_yaml_loads_and_areas_fixed():
    h = load_health(Path("config/health.yaml"), load_catalogue(Path("config/metrics.yaml")))
    assert [a.name for a in sorted(h.areas, key=lambda a: a.order)] == ["Delivery","Reliability","Planning","Follow-through","Wellbeing","Developer experience","Culture"]
    assert h.health_check_topics == ["Easy to release","Health of codebase","Suitable process","Fun","Sustainable pace","Teamwork","Support","Mission","Pawns or players"]

def test_culture_topics_mapping():
    h = load_health(...); culture = next(a for a in h.areas if a.id == "culture")
    assert [m.id for m in culture.metrics] == ["health_check.teamwork","health_check.support","health_check.mission","health_check.pawns_or_players"]

def test_unknown_metric_rejected(tmp_path):
    with pytest.raises(ValueError): load_health(write_health(tmp_path, extra_metric="flow.nope"), catalogue())

def test_duplicate_area_order_rejected(tmp_path): ...

def test_set_url_writes_data_repo_only(tmp_path):
    run_cli(["dashboard","set-url","https://claude.ai/artifact/x","--config","config","--data",str(tmp_path/"data")])
    assert (tmp_path/"data/config/dashboard.yaml").read_text().count("claude.ai/artifact/x") == 1
```

- [ ] **Step 2: Run** `uv run pytest tests/test_health_config.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** The catalogue check must wait until Task 2 and Task 3b add their metric ids, so in this task `load_health` accepts `followthrough.*` and `wellbeing.*` ids that are missing from the catalogue only if they are listed in a module constant `PENDING_IDS`. Task 2 and Task 6 remove that constant.
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit** `feat: health config and dashboard settings`.

---

### Task 2: After-hours metric

**Files:**
- Create: `src/em/metrics/wellbeing.py`
- Modify: `src/em/compute.py` (add `compute_wellbeing` to `compute_team`), `config/metrics.yaml`, and `src/em/health/config.py` (drop `wellbeing.after_hours_share` from `PENDING_IDS`)
- Test: `tests/test_wellbeing.py`

**Interfaces:**
- Consumes:
  - `ComputeContext` (`prs`, `reviews`, `team`, `weeks`, `now`);
  - `em.metrics.attribution.team_prs`, `same_login`, `is_bot`;
  - `make_row`;
  - `em.ceremonies.config` holidays, when a ceremonies config is present (`ctx` has no ceremonies config, so add an optional `holidays: list[date] = []` field to `ComputeContext`, filled by `build_context` from `ceremonies_path` if that file loads; otherwise empty);
  - `em.ceremonies.workdays.is_working_day`.
- Produces: `compute_wellbeing(ctx) -> list[MetricRow]`, which emits `wellbeing.after_hours_share` per week over `ctx.area_weeks("pr")`:
  - value = after-hours events ÷ all events;
  - n = all events;
  - coverage 1.0;
  - extras `after_hours`.
  
  Events are team PRs' `created_at` and `merged_at` where the PR author is an identity-map person, plus `submitted_at` of non-bot reviews on team PRs where the reviewer is an identity-map person. Local time uses `ctx.team.timezone`.
- Catalogue entry: area `wellbeing`, sources `[github]`, unit `fraction`, `period_kind: week`, `min_n: 10`, `method_version: 1`, `requires: [repos, people]`, `cross_team_safe: false`.

- [ ] **Step 1: Write the failing tests**

```python
def test_after_hours_boundaries_local_time():
    # Berlin: 07:59 local counts as after-hours, 08:00 does not, 19:00 does
    rows = compute_wellbeing(ctx_with_events(["2026-11-03T06:59:00Z", "2026-11-03T07:00:00Z", "2026-11-03T18:00:00Z"]))
    assert row(rows, "2026-W45").extras["after_hours"] == 2

def test_weekend_and_holiday_count_as_after_hours():
    rows = compute_wellbeing(ctx_with_events(SAT_NOON + HOLIDAY_NOON, holidays=[HOLIDAY]))
    assert row(rows, WEEK).value == 1.0

def test_dst_boundary(): ...  # event at 07:30Z on 2026-03-30 is 09:30 CEST → working hours

def test_non_member_and_bot_excluded():
    rows = compute_wellbeing(ctx_with_events(..., authors=["outsider", "ci-bot[bot]", "ada-synth"]))
    assert row(rows, WEEK).n == 1

def test_low_n_below_10(): assert row(compute_wellbeing(ctx_with_n_events(9)), WEEK).status == "low_n"

def test_in_compute_team_and_catalogued(tmp_path):
    assert any(r.metric_id == "wellbeing.after_hours_share" for r in compute_team(build_context(synth_store(tmp_path), ...)))
```

- [ ] **Step 2: Run** `uv run pytest tests/test_wellbeing.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite. Existing compute idempotence tests must still pass.
- [ ] **Step 5: Commit** `feat: after-hours activity metric`.

---

### Task 3: Colour engine

**Files:**
- Create: `src/em/health/rows.py`, `src/em/health/colour.py`
- Test: `tests/test_health_colour.py`

**Interfaces:**
- Consumes: `MetricRow`, `JsonlStore`, `HealthConfig` (Task 1), and `Status`.
- Produces (`em.health.rows`): `latest_rows(store: JsonlStore, team: str, metric_ids: Iterable[str]) -> dict[str, list[MetricRow]]`.
  - It returns each metric's stored team-scope rows, sorted by `period_start`, from `snapshots/metrics/*.jsonl`.
  - It excludes window rows, except `forecast.backtest_calibration` with segment `items`, which is allowed as a window row with no XmR.
  - Health-check and follow-through rows are included.
- Produces (`em.health.colour`):
  - `Colour = Literal["red","yellow","green","grey"]`
  - `MetricColour(metric_id: str, colour: Colour, reason: str, value: float | None, unit: str, n: int, period: str | None, first_seen: str | None, sparkline: list[float | None])`
  - `metric_colour(ref: MetricRef, rows: list[MetricRow], today: date, cfg: HealthConfig, unit: str) -> MetricColour`, following the spec §7.2 rules:
    - Use the last row without `extras.open_period`.
    - Role `band`: `low` is red, `medium` is yellow. If the row has no band, fall back to signal rules.
    - Role `signal`: wrong side means `value > centre` for lower_better and `value < centre` for higher_better.
    - Role `threshold`: the thresholds from the MetricRef.
    - Role `health_check`: value encodes the rating (2 green, 1 yellow, 0 red), and `extras.trend` is `up`, `flat` or `down`. Grey when `today − rated_on > health_check_max_age_days`, where `extras.rated_on` holds an ISO date.
    - `first_seen` is the period id where the current non-green colour first began (the run of identical colours ending at the latest row).
    - `sparkline` holds the last 12 closed values.
  - The reason templates are exact strings, and the tests pin them:
    - `"Beyond the {upper|lower} limit ({period})"`
    - `"{k} weeks on the wrong side of normal ({period})"` for run_of_8
    - `"Close to the limit 3 of the last 4 weeks ({period})"`
    - `"Low DORA band"` / `"Medium DORA band"`
    - `"{value:g} {unit}, above the limit of {limit:g}"`
    - `"Team rated {rating} at the {rated_on} retro, trend {arrow}"`
    - `"Within normal range"`
    - Grey: `"Not enough data yet"`, `"Not configured"`, `"Too few observations"`, `"No data"`, `"Not rated in the last {days} days"`
  - `AreaColour(area_id: str, name: str, order: int, colour: Colour, metrics: list[MetricColour])`: the worst of red, yellow and green. Grey only if every metric is grey.
  - `area_colour(area: Area, metric_colours: list[MetricColour]) -> AreaColour`
  - `overall(areas: list[AreaColour]) -> tuple[Colour, int, int]` returns (colour, red count, yellow count).
  - `address_first(areas: list[AreaColour], cfg: HealthConfig, latest_period: str) -> list[tuple[int, AreaColour, MetricColour]]`: at most 3 entries, with the ranking keys from Global Constraints. The entry's metric is the area's worst metric, and ties go to the order in health.yaml.

- [ ] **Step 1: Write the failing tests**

```python
def test_open_week_never_coloured():
    mc = metric_colour(ref_lower("flow.cycle_time"), [row("W46", 3, centre=2, upper=4), row("W47", 9, open_period=True, signals=["beyond_limit"])], TODAY, cfg(), "days")
    assert mc.colour == "green" and mc.period == "W46"

def test_beyond_limit_wrong_side_red_right_side_green():
    assert metric_colour(ref_lower("flow.cycle_time"), [row("W46", 9, centre=2, upper=4, signals=["beyond_limit"])], TODAY, cfg(), "days").colour == "red"
    assert metric_colour(ref_higher("flow.throughput"), [row("W46", 30, centre=6, upper=10, signals=["beyond_limit"])], TODAY, cfg(), "items").colour == "green"

def test_run_of_8_yellow_with_reason(): ...
def test_band_low_red_medium_yellow(): ...
def test_threshold_followthrough(): assert colours([0, 3, 6]) == ["green", "yellow", "red"]

def test_health_check_green_down_is_yellow_and_old_is_grey():
    assert metric_colour(ref_hc("health_check.fun"), [hc_row(2, "down", rated_on="2026-11-20")], date(2026,11,25), cfg(), "").colour == "yellow"
    assert metric_colour(ref_hc("health_check.fun"), [hc_row(2, "up", rated_on="2026-10-01")], date(2026,11,25), cfg(), "").reason == "Not rated in the last 45 days"

def test_all_grey_area_is_grey_not_green(): ...
def test_overall_worst_of_with_counts(): assert overall([a("red"), a("yellow"), a("green")]) == ("red", 1, 1)

def test_address_first_ranking():
    ranked = address_first([a("yellow", weight=3), a("red", weight=1), a("red", weight=2, first_seen_latest=True), a("red", weight=2)], cfg(), "W47")
    assert [x[1].area_id for x in ranked] == ["red_w2_new", "red_w2", "red_w1"] and len(ranked) == 3
```

- [ ] **Step 2: Run** `uv run pytest tests/test_health_colour.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: dashboard colour engine`.

---

### Task 4: Staleness

**Files:**
- Create: `src/em/health/stale.py`
- Test: `tests/test_health_stale.py`

**Interfaces:**
- Consumes: `em.runlog.read_runs`, `HealthConfig.slots`, `stale_missed_slots`, team timezone, and `em.ceremonies.workdays.is_working_day` (holidays optional).
- Produces: `Staleness(stale: bool, reason: str | None, last_success: datetime | None, missed_slots: int)` and `staleness(runs: list[dict], now: datetime, tz: str, cfg: HealthConfig, holidays: list[date]) -> Staleness`.
  - `missed_slots` = the number of scheduled slots (working days only, local time) strictly after the last successful run's `finished_at` and at or before `now`.
  - Stale when `missed_slots >= stale_missed_slots`, or when the latest run's status is not `ok`. The reason is then `"Last run was {status}"`.
  - With no runs at all, the result is stale with reason `"No successful run yet"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_quiet_weekend_not_stale():
    s = staleness([run("2026-11-27T17:07:00Z", "ok")], dt("2026-11-30T06:30:00Z"), "Europe/Berlin", cfg(), [])
    assert not s.stale and s.missed_slots == 0   # Fri 18:07 local → Mon 07:30 local

def test_two_missed_slots_stale():
    s = staleness([run("2026-11-27T11:07:00Z", "ok")], dt("2026-11-27T17:30:00Z"), "Europe/Berlin", cfg(), [])
    assert s.stale and s.missed_slots == 3   # missed 14:07, 16:07, 18:07 local

def test_partial_last_run_is_stale_with_reason():
    assert staleness([run(T, "ok"), run(T2, "partial")], T3, TZ, cfg(), []).reason == "Last run was partial"

def test_holiday_slots_not_counted(): ...
def test_no_runs(): assert staleness([], NOW, TZ, cfg(), []).reason == "No successful run yet"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_health_stale.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: dashboard staleness from the run schedule`.

---

### Task 5: Page and JSON model; `em dashboard build`

**Files:**
- Create: `src/em/health/page.py`
- Modify: `src/em/cli.py` (`dashboard build`)
- Test: `tests/test_health_page.py`, `tests/fixtures/health/expected.html` (generated once from synthetic input, then pinned)

**Interfaces:**
- Consumes: Tasks 1, 3 and 4. Also `load_catalogue` (for units), `JsonlStore`, `read_runs`, and the team config (name, timezone).
- Produces:
  - `DashboardModel(team: str, built_at: datetime, data_as_of: datetime | None, stale: Staleness, overall: tuple[Colour,int,int], address_first: list[...], areas: list[AreaColour])`
  - `build_model(store, team: TeamConfig, cfg: HealthConfig, catalogue, now: datetime, holidays: list[date]) -> DashboardModel`, where `data_as_of` is the minimum of `last_success` for `github` and `linear`.
  - `render_html(model: DashboardModel) -> str` renders one self-contained document:
    - `<!doctype html>`, a `<title>` of `Team health`, inline `<style>` only, no `<script src>`, and no external URLs;
    - light and dark themes via `prefers-color-scheme`;
    - a grid that collapses to 1–2 columns under 600px;
    - each tile as a `<details>` element (expands in place, no JavaScript);
    - each tile's metric list with an inline SVG sparkline (a polyline across 12 points; None values break the line);
    - health-check entries carry the note "team's own rating, not a measured score";
    - the stale banner, when shown, says "Data may be out of date: {reason}";
    - all text passed through `html.escape`.
  - `render_json(model) -> str` uses sorted keys.
- CLI: `uv run em dashboard build --out FILE [--team T] [--now ISO] [--json]`. With `--json`, it prints the model JSON to stdout and writes no file.

- [ ] **Step 1: Write the failing tests**

```python
def test_snapshot_byte_identical(tmp_path):
    html = render_html(build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, []))
    assert html == Path("tests/fixtures/health/expected.html").read_text()

def test_self_contained_no_external():
    html = render_html(model())
    assert "<script src" not in html and "http://" not in html and "https://" not in html

def test_escaping():
    assert "&lt;script&gt;" in render_html(model(team_name="<script>x</script>"))

def test_ribbon_badges_match_ranking(): ...   # ①② appear on the right tiles
def test_health_check_note_and_no_person_names(): ...  # synth people names absent from html
def test_json_sorted_and_stable(): assert render_json(model()) == render_json(model())
def test_cli_build_writes_file(tmp_path): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/test_health_page.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Generate `expected.html` from the implementation once, inspect it by hand for layout, escaping and the absence of names, then commit it as the pinned snapshot.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: dashboard page and JSON model`.

---

### Task 6: Follow-through and health-check ingestion

**Files:**
- Create: `src/em/health/followthrough.py`, `src/em/health/healthcheck.py`
- Modify: `src/em/ceremonies/capture.py` (optional `health_check` section), `src/em/cli.py` (`dashboard followthrough`, `dashboard health-check`), `config/metrics.yaml` (catalogue entries `followthrough.overdue_items`, `followthrough.stale_retro_tickets`, and `health_check.<slug>` for the 9 topics), and `src/em/health/config.py` (remove `PENDING_IDS`)
- Test: `tests/test_health_ingest.py`, `tests/test_capture.py` (extend)

**Interfaces:**
- Consumes:
  - `ActionItem`, `select_nudges` or `working_days_overdue` (Project 2), `CeremoniesConfig.holidays`;
  - `em.compute.write_snapshots`;
  - `MetricRow`, `week_id`, `week_period`;
  - `HealthConfig.health_check_topics` and `topic_slug`.
- Produces:
  - `LinearTicket(id: str, title: str, status: Literal["open","done","canceled"], created: date, label: str, retros_since_created: int)`, a ConfigModel. `retros_since_created` is supplied by the skill from Retro Summaries; the skill counts summary rows (a listing count) dated after `created`.
  - `followthrough_rows(items: list[ActionItem], tickets: list[LinearTicket], today: date, team: TeamConfig, holidays) -> list[MetricRow]` returns two rows for the week of `today`:
    - `overdue_items` = open items with `working_days_overdue(due, today) > 0`;
    - `stale_retro_tickets` = open tickets with `retros_since_created >= 2`.
    
    Status `ok`, n = count, coverage 1.0, `data_as_of` = now, `method_version` 1, `period_kind` week.
  - `HealthCheckEntry(topic: str, rating: Literal["green","yellow","red"], trend: Literal["up","flat","down"], evidence: str)`, a ConfigModel. `CaptureResult` gains `health_check: list[HealthCheckEntry] = []`.
  - `validate_capture` additionally rejects:
    - `health_check` on non-retro meetings;
    - a topic not in the configured list (pass the topics in via a new optional parameter `health_topics: list[str] | None`; when it is None, any health_check entry is rejected);
    - duplicate topics;
    - empty evidence, or evidence over `evidence_max_chars`.
  - `health_check_rows(result: CaptureResult, rated_on: date, team: TeamConfig, cfg: HealthConfig) -> list[MetricRow]` returns one row per entry:
    - `metric_id` `health_check.<slug>`;
    - value 2, 1 or 0;
    - `extras` `{trend, rated_on, event_id}`;
    - the week of `rated_on`;
    - n 1, status `ok`.
- CLI:
  - `uv run em dashboard followthrough --items FILE --tickets FILE --today DATE [--team T]` writes the snapshots.
  - `uv run em dashboard health-check --file RESULT.json --rated-on DATE [--team T]` validates with health topics, then writes the snapshots.
  - Both use `write_snapshots`, so re-running is idempotent.

- [ ] **Step 1: Write the failing tests**

```python
def test_followthrough_counts_and_week():
    rows = followthrough_rows([item("A1", due=date(2026,11,20)), item("A2", due=date(2026,12,10))], [ticket("L1", retros=2), ticket("L2", retros=1)], date(2026,11,25), team(), [])
    assert {r.metric_id: r.value for r in rows} == {"followthrough.overdue_items": 1, "followthrough.stale_retro_tickets": 1}

def test_health_check_rows_encoding():
    rows = health_check_rows(result_with([hc("Fun","green","down"), hc("Teamwork","red","flat")]), date(2026,11,20), team(), cfg())
    assert {r.metric_id: (r.value, r.extras["trend"]) for r in rows} == {"health_check.fun": (2, "down"), "health_check.teamwork": (0, "flat")}

def test_capture_rejects_health_check_outside_retro(): ...
def test_capture_rejects_unknown_and_duplicate_topics(): ...
def test_capture_rejects_long_evidence(): ...
def test_ingest_idempotent(tmp_path): ...  # running twice → 0 rows changed
def test_health_yaml_loads_without_pending_ids(): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/test_health_ingest.py tests/test_capture.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit** `feat: follow-through and health-check ingestion`.

---

### Task 7: Skills, schedule and docs

**Files:**
- Create: `skills/em-health-setup/SKILL.md`, `skills/em-health/SKILL.md`, `docs/health-check.md`
- Modify: `skills/em-capture/SKILL.md` (retro health check), `schedules/sync.md`, `docs/setup.md` (Project 3 section), `tests/test_skills.py`

**Interfaces:**
- Consumes: the CLI from Tasks 1–6. Check flags with `uv run em dashboard <cmd> --help`.
- **`em-health-setup`:**
  1. Run `uv run em dashboard build --out /tmp/team-health.html`.
  2. Publish it once as a private artifact, with no runtime capabilities.
  3. Run `uv run em dashboard set-url URL`.
  4. Push the change with `uv run em data push -m "..."`.
  5. Explain the health-check format and point to `docs/health-check.md`.
  6. Ask Bryan to run the sync schedule once and confirm the page refreshed. If the republish was refused, record that in `dashboard.yaml` as `republish: manual` (add the field) and tell him the fallback.
- **`em-health`:**
  - Answer "how is the team doing?" using only `uv run em dashboard build --json`.
  - Quote colours, reasons, n and dates exactly.
  - Name the "Address first" entries in order.
  - Offer the page link.
  - Never compute, rank or recolour anything.
  - Never show per-person data.
  - Health-check results are "the team's own rating".
  - If `republish: manual`, offer to rebuild and republish now.
- **`em-capture` change for retros:**
  - When the retro notes or board contain a health check, extract the `health_check` entries (topic, rating, trend, quoted evidence) using only the configured topics: `uv run em dashboard show-config --json`.
  - Validate with the rest of the capture, then run `uv run em dashboard health-check --file ... --rated-on <retro local date from em ceremonies local-date>`.
  - Never infer a rating from tone. A topic the team didn't rate is not recorded.
- **`schedules/sync.md`:** after `uv run em run --json`, and whatever its exit code:
  1. fetch the open Action Items (Notion) and `retro`-labelled tickets (Linear), read-only;
  2. count the retro summaries since each ticket's creation (a listing count);
  3. run `uv run em ceremonies today --json` and `uv run em dashboard followthrough ...`;
  4. run `uv run em dashboard build --out <tmp> `;
  5. republish to the URL from `uv run em dashboard show-config --json`, unless it's `republish: manual`;
  6. run `uv run em data push -m "..."`.
  
  Its connectors are Notion and Linear, read-only, plus the Artifact publish. It never sends messages, and never writes to Notion or Linear.
- **`docs/health-check.md`:** the 9 topics, each with a one-line "awesome" and "crappy" description adapted from the Spotify squad health check, plus how to run it (once a month, every second retro, as a team consensus with a trend arrow) and the note that it is not a validated survey.
- **`docs/setup.md` Project 3 section:** run em-health-setup, the schedule change, and the health-check cadence.

- [ ] **Step 1: Write the failing tests** (extend `tests/test_skills.py`)

```python
@pytest.mark.parametrize("name", ["em-health-setup", "em-health"])
def test_health_skill_rules(name):
    t = (ROOT / f"skills/{name}/SKILL.md").read_text()
    fm = yaml.safe_load(t.split("---")[1]); assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", t)

def test_health_skill_never_computes():
    t = (ROOT / "skills/em-health/SKILL.md").read_text().lower()
    assert "uv run em dashboard build --json" in t and "never compute" in t and "team's own rating" in t

def test_capture_health_check_rules():
    t = (ROOT / "skills/em-capture/SKILL.md").read_text().lower()
    assert "em dashboard health-check" in t and "never infer a rating" in t

def test_sync_schedule_builds_and_never_sends():
    t = (ROOT / "schedules/sync.md").read_text().lower()
    assert "em dashboard build" in t and "em dashboard followthrough" in t and "never send" in t

def test_health_check_doc_lists_all_topics():
    t = (ROOT / "docs/health-check.md").read_text()
    assert all(topic in t for topic in TOPICS) and "not a validated" in t.lower()
```

- [ ] **Step 2: Run** `uv run pytest tests/test_skills.py -v`. Expected: FAIL.
- [ ] **Step 3: Write** the skills, the schedule changes and the docs.
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite and `claude plugin validate .`.
- [ ] **Step 5: Commit** `feat: health skills, schedule and docs`.
