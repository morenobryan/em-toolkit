# EM Toolkit Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `em` Python CLI and agent skills that sync GitHub + Linear into a git-backed history, detect a team's conventions, and compute a versioned, statistically annotated metric catalogue (DORA, Flow, PR flow, estimation, velocity, forecasts).

**Architecture:** A Python package (`src/em`) holds all computation: source clients write normalized records to monthly JSONL partitions in a separate data repo; a SQLite query cache is rebuilt from JSONL; pure metric functions turn records into `MetricRow`s, which are annotated with XmR limits and DORA bands and upserted to snapshot JSONL. Thin `SKILL.md` skills (shared by Claude Code and Codex) only call the CLI. Cloud scheduled tasks run `em run` every 2 hours.

**Tech Stack:** Python ≥3.12, uv, typer, httpx, pydantic v2, PyYAML, numpy, pytest, respx.

**Spec:** `docs/superpowers/specs/2026-11-24-foundation-design.md`

## Global Constraints

- Every number is computed by `em` code; skills never compute or round numbers themselves.
- Every `MetricRow` carries `n`, `coverage`, `method_version`, `data_as_of`; a metric without a catalogue entry is an error.
- Times are summarized as median and P85 using `numpy.percentile(..., method="linear")`; never means.
- JSONL serialization is deterministic: `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, records sorted by `id` within a partition, one record per line, trailing newline.
- Same input → byte-identical output. All randomness uses `numpy.random.default_rng(seed)` with `seed = 20261124` from `config/metrics.yaml`.
- Defaults (all in `config/metrics.yaml` `params`): `mc_trials: 10000`, `mc_window_weeks: 12`, `velocity_window: 6`, `xmr_baseline_max: 20`, `xmr_min_points: 8`, `estimation_window_weeks: 26`, `bootstrap_resamples: 2000`, `backtest_horizon_weeks: 2`, `composition_threshold: 0.20`, `backfill_months: 12`.
- Ramp defaults: `start_weight: 0.25`, `days: 90`, `transfer_days: 30`, fitted curve needs ≥4 joiners with ≥6 months of data.
- A config section with status `needs_review` makes every metric that `requires` it emit `status: not_configured` with `value: null`, never a guessed value.
- Change failures are attributed causally only (revert → reverted commit's deploy; hotfix/incident → explicit link). No time-window attribution anywhere.
- Raw points never appear in the cross-team-safe set.
- Data branch is `claude/data`; data repo location comes only from `config/storage.yaml`. The code repo contains only synthetic data; `data/` is git-ignored.
- Env vars: `GITHUB_TOKEN`, `LINEAR_API_KEY`. No live API calls in tests.
- Skills contain no agent-specific tool names (no "Bash tool", "Read tool"); they instruct running `em ...` shell commands.

## Review Focus

1. **Team without cycles** → velocity buckets are weeks; say/do, scope churn and carryover are `not_configured`, not zero (Task 10).
2. **`needs_review` config section** (e.g. workflow states not yet confirmed) → dependent metrics are `not_configured` and no flow numbers are produced from guessed state categories (Task 14).
3. **Source fails mid-pagination** (Linear 429 after retries, GitHub 5xx) → cursor not advanced, previously stored records untouched, run status `partial`, that source's rows for the open period not rewritten (Tasks 6 and 15).
4. **Week boundaries across a DST change** in the team's timezone → an event at local Monday 00:30 lands in the new week (Task 3).
5. **First deploy in the backfill window** (no previous deploy to diff against) → marked `baseline`, excluded from lead time and CFR, no crash (Task 12).

---

## File Structure

```
pyproject.toml                      package, deps, `em` entry point
.gitignore                          data/, .venv/, *.sqlite
config/storage.example.yaml         data-repo location template
config/metrics.yaml                 params + metric catalogue
config/dora_bands_2024.yaml         DORA 2024 thresholds
config/teams/example.yaml           synthetic example team
src/em/config.py                    pydantic config models + load/save
src/em/model.py                     normalized record models
src/em/store/jsonl.py               partitioned JSONL store + cursors
src/em/store/sqlite.py              SQLite cache rebuild
src/em/periods.py                   weeks, cycles, Period
src/em/team.py                      membership, ramp, effective engineers, composition, ramp fit
src/em/stats/summary.py             median, p85, iqr
src/em/stats/xmr.py                 XmR + Wheeler rules
src/em/stats/spearman.py            Spearman + bootstrap CI
src/em/stats/bands.py               DORA band lookup
src/em/stats/montecarlo.py          how_many, when_done, backtest
src/em/sources/linking.py           Linear-key and revert parsing
src/em/sources/linear.py            Linear GraphQL client + sync
src/em/sources/github.py            GitHub REST client + sync
src/em/metrics/rows.py              MetricRow, make_row, ComputeContext
src/em/metrics/timeline.py          per-issue timeline reconstruction
src/em/metrics/flow.py              Flow metrics
src/em/metrics/estimation.py        estimation & output metrics
src/em/metrics/velocity.py          velocity & commitment
src/em/metrics/attribution.py       PR/deploy → team attribution
src/em/metrics/pr.py                PR flow metrics
src/em/metrics/dora.py              DORA metrics
src/em/metrics/forecast.py          backtest rows + on-demand forecasts
src/em/metrics/engineers.py         effective engineers, per-engineer throughput
src/em/compute.py                   orchestration, XmR annotation, snapshots
src/em/runlog.py                    RunRecord + append
src/em/datarepo.py                  git pull/push of data repo
src/em/detect.py                    convention detection
src/em/query.py                     query helpers
src/em/pipeline.py                  sync + compute + runlog
src/em/cli.py                       typer app
skills/em-setup/SKILL.md, skills/em-sync/SKILL.md, skills/em-metrics/SKILL.md
.claude-plugin/plugin.json          Claude plugin manifest
.agents/skills -> ../skills          symlink for Codex
plugin.json                         portable Agent Plugins manifest (Codex)
.codex-plugin/plugin.json           Codex compatibility manifest
assets/icon.png                     plugin icon
schedules/sync.md                   cloud scheduled-task prompt
docs/setup.md                       setup guide
tests/fixtures/synth.py             deterministic synthetic team generator
tests/fixtures/linear/*.json, tests/fixtures/github/*.json   recorded-shape API payloads (synthetic)
tests/...                           one test module per src module
```

---

### Task 1: Project scaffold and config models

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/em/__init__.py`, `src/em/config.py`, `config/storage.example.yaml`, `config/metrics.yaml` (params only for now; catalogue entries are added by the tasks that compute them), `config/teams/example.yaml`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces (`em.config`):
  - `ReviewStatus = Literal["detected","confirmed","needs_review"]`; `class Review(BaseModel): status: ReviewStatus = "detected"; note: str = ""`
  - `Category = Literal["backlog","todo","active","waiting","done","canceled"]`; `WorkType = Literal["feature","defect","debt","risk"]`
  - `Person(id: str, name: str, github: str|None, linear_id: str|None, email: str|None, slack: str|None, company_start: date|None, team_start: date, team_end: date|None = None, allocation: float (0<x≤1, default 1.0), internal_transfer: bool = False, review: Review)`
  - `RepoConfig(name: str "owner/repo", deploy_source: Literal["deployments","workflow","releases"], environment: str|None = "production", workflow_file: str|None = None, attribution: Literal["whole_repo","linked_linear_team","author","paths"] = "linked_linear_team", paths: list[str] = [], review: Review)`
  - `Estimates(scale: Literal["exponential","fibonacci","linear","tshirt","none"], mapping: dict[str, float] = {}, review)`; `Cycles(enabled: bool, length_weeks: int|None, review)`; `Workflow(states: dict[str, Category], names: dict[str, str], review)` (keys are Linear state ids); `WorkTypes(labels: dict[str, WorkType], default: WorkType|None = "feature", review)`; `Incidents(linear_labels: list[str] = ["incident"], use_reverts: bool = True, hotfix_branch_prefixes: list[str] = ["hotfix/"], hotfix_labels: list[str] = ["hotfix"], review)`
  - `Ramp(start_weight: float = 0.25, days: int = 90, transfer_days: int = 30, curve: Literal["assumed","fitted"] = "assumed", fitted: list[float] = [])`
  - `ProcessChange(date: date, note: str, metrics: list[str] | Literal["all"] = "all", proposed: bool = False)`
  - `TeamConfig(key: str, name: str, linear_team_id: str, linear_team_key: str, timezone: str, backfill_months: int = 12, estimates, cycles, workflow, work_types, incidents, repos: list[RepoConfig], people: list[Person], process_changes: list[ProcessChange] = [], ramp: Ramp = Ramp())` with `section_status(section: str) -> ReviewStatus` (sections: `estimates, cycles, workflow, work_types, incidents, repos, people`; `repos`/`people` are `needs_review` if any entry is)
  - `StorageConfig(owner: str, repo: str, branch: str = "claude/data", local_path: Path = Path("data"))`
  - `MetricDef(id, area, definition, formula, sources: list[Literal["linear","github"]], unit, period_kind: Literal["week","cycle","window"], min_n: int, method_version: int, requires: list[str], cross_team_safe: bool = False)`
  - `CatalogueParams` with the defaults from Global Constraints plus `seed: int = 20261124`; `Catalogue(params, metrics: list[MetricDef])` with `get(id) -> MetricDef` (KeyError if missing)
  - `load_team(path) -> TeamConfig`, `load_teams(dir) -> list[TeamConfig]`, `save_team(cfg, path)`, `load_storage(path) -> StorageConfig`, `load_catalogue(path) -> Catalogue`

- [ ] **Step 1: Write the failing tests**

```python
def test_example_team_loads():
    t = load_team(Path("config/teams/example.yaml"))
    assert t.key == "example" and t.timezone == "Europe/Berlin"
    assert t.ramp.start_weight == 0.25 and t.ramp.days == 90

def test_section_status_needs_review_propagates_from_entries(tmp_path):
    t = load_team(Path("config/teams/example.yaml"))
    t.repos[0].review.status = "needs_review"
    assert t.section_status("repos") == "needs_review"

def test_allocation_out_of_range_rejected():
    with pytest.raises(ValidationError):
        Person(id="a", name="A", team_start=date(2026,1,1), allocation=1.5, ...)

def test_save_team_round_trip_is_stable(tmp_path):
    t = load_team(Path("config/teams/example.yaml"))
    save_team(t, tmp_path/"t.yaml"); first = (tmp_path/"t.yaml").read_bytes()
    save_team(load_team(tmp_path/"t.yaml"), tmp_path/"t.yaml")
    assert (tmp_path/"t.yaml").read_bytes() == first

def test_catalogue_params_defaults():
    c = load_catalogue(Path("config/metrics.yaml"))
    assert c.params.seed == 20261124 and c.params.mc_trials == 10000
```

- [ ] **Step 2: Run** `uv run pytest tests/test_config.py -v` — Expected: FAIL (module not found).
- [ ] **Step 3: Implement** `pyproject.toml` (package `em` under `src/`, script `em = "em.cli:app"`, deps from Tech Stack, dev deps pytest + respx), `.gitignore`, `src/em/config.py`, and the three YAML files. The example team is synthetic: 5 people (one `internal_transfer`, one joined 60 days before 2026-11-24), 1 repo `example-org/app` with `deploy_source: deployments`, 2-week cycles, a workflow with states `Backlog/Todo/In Progress/In Review/Done/Canceled`. `save_team` dumps with `sort_keys=False` in model field order and `allow_unicode=True`.
- [ ] **Step 4: Run** `uv run pytest tests/test_config.py -v` — Expected: PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: project scaffold and config models"`

---

### Task 2: Records, JSONL store, SQLite cache

**Files:**
- Create: `src/em/model.py`, `src/em/store/__init__.py`, `src/em/store/jsonl.py`, `src/em/store/sqlite.py`
- Test: `tests/test_store.py`

**Interfaces:**
- Produces (`em.model`), all pydantic, timestamps tz-aware UTC:
  - `Issue(id, key, team_id, title, project_id: str|None, cycle_id: str|None, estimate: float|None, priority: int|None, labels: list[str], assignee_id: str|None, creator_id: str|None, parent_id: str|None, state_id: str, created_at, started_at|None, completed_at|None, canceled_at|None, updated_at, relations: list[Relation], pr_urls: list[str])`; `Relation(type: str, issue_id: str)`
  - `IssueEvent(id, issue_id, at, kind: Literal["state","estimate","cycle","assignee"], from_value: str|float|None, to_value: str|float|None)`
  - `Cycle(id, team_id, number: int, starts_at, ends_at)`; `Project(id, name, status, target_date: date|None)`; `State(id, team_id, name, type: str)`; `Label(id, name, team_id: str|None)`; `TeamSettings(id (= team id), estimation_type: str, cycles_enabled: bool, cycle_duration_weeks: int|None)`; `LinearUser(id, name, email: str|None)`
  - `PullRequest(id "owner/repo#n", repo, number, author, title, body, head_ref, labels: list[str], created_at, merged_at|None, merge_commit_sha|None, first_commit_at|None, additions, deletions, linear_keys: list[str], reverts_shas: list[str], reverts_pr: int|None, updated_at)`
  - `PrReview(id, pr_id, author, state, submitted_at)`
  - `Deploy(id, repo, sha, at, environment, source, status, commit_shas: list[str], baseline: bool)`
  - Each model has class attrs `SOURCE: str`, `ENTITY: str` and method `partition() -> str` returning `"YYYY-MM"` of its creation-ish timestamp (`created_at`, `at`, `starts_at`, `submitted_at`; settings/states/labels/users/projects use `"static"`).
- Produces (`em.store.jsonl`): `class JsonlStore(root: Path)` with `upsert(records: Iterable[BaseModel]) -> int` (number of records added or changed), `load(model_cls) -> list[model_cls]`, `read_state(name: str) -> dict`, `write_state(name: str, data: dict)`. Paths: `root/raw/<SOURCE>/<ENTITY>/<partition>.jsonl`, `root/state/<name>.json`.
- Produces (`em.store.sqlite`): `rebuild(store: JsonlStore, db_path: Path) -> dict[str, int]` — drops and recreates one table per entity (columns = model fields; lists/dicts as JSON text) plus a `metric_rows` table loaded from snapshots (Task 14 writes them; empty is fine now). Returns row counts per table.

- [ ] **Step 1: Write the failing tests**

```python
def test_upsert_is_idempotent_and_byte_identical(tmp_path):
    s = JsonlStore(tmp_path); recs = [issue("a"), issue("b")]
    assert s.upsert(recs) == 2
    before = snapshot_bytes(tmp_path)
    assert s.upsert(recs) == 0
    assert snapshot_bytes(tmp_path) == before

def test_upsert_changed_record_replaces_in_place(tmp_path):
    s = JsonlStore(tmp_path); s.upsert([issue("a", title="x")])
    assert s.upsert([issue("a", title="y")]) == 1
    assert [i.title for i in s.load(Issue)] == ["y"]

def test_partition_by_month(tmp_path):
    s = JsonlStore(tmp_path); s.upsert([issue("a", created="2026-10-03"), issue("b", created="2026-11-01")])
    assert sorted(p.name for p in (tmp_path/"raw/linear/issues").iterdir()) == ["2026-10.jsonl", "2026-11.jsonl"]

def test_sqlite_rebuild_counts(tmp_path):
    s = JsonlStore(tmp_path); s.upsert([issue("a"), issue("b")])
    assert rebuild(s, tmp_path/"c.sqlite")["issues"] == 2
```

(`issue(...)` and `snapshot_bytes(...)` are small helpers in `tests/conftest.py`.)

- [ ] **Step 2: Run** `uv run pytest tests/test_store.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the models and store. `upsert` loads only the affected partitions, merges by `id`, compares serialized lines, rewrites a partition only if any line changed.
- [ ] **Step 4: Run** `uv run pytest tests/test_store.py -v` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: record models, JSONL store, SQLite cache"`

---

### Task 3: Periods and team membership

**Files:**
- Create: `src/em/periods.py`, `src/em/team.py`
- Test: `tests/test_periods.py`, `tests/test_team.py`

**Interfaces:**
- Produces (`em.periods`): `Period(kind: Literal["week","cycle","window"], id: str, start: datetime, end: datetime)` (end exclusive, tz-aware); `week_id(at: datetime, tz: str) -> str` (ISO week, e.g. `"2026-W48"`, computed in local time); `week_period(week_id: str, tz: str) -> Period`; `weeks_between(start: datetime, end: datetime, tz: str) -> list[Period]`; `cycle_periods(cycles: list[Cycle]) -> list[Period]` (id `"cycle-<number>"`); `team_periods(team: TeamConfig, cycles: list[Cycle], start, end) -> list[Period]` (cycles if `team.cycles.enabled` else weeks).
- Produces (`em.team`): `members_on(team, day: date) -> list[Person]` (`team_start ≤ day` and (`team_end` is None or `day < team_end`)); `ramp_weight(person, day, ramp: Ramp) -> float`; `effective_engineers(team, start: date, end: date) -> float` (mean over days in `[start, end)` of Σ `allocation × ramp_weight`); `composition_proposals(team, periods: list[Period], threshold: float) -> list[ProcessChange]`.

`ramp_weight`: 0.0 if not a member. Assumed curve: `days_in = (day - team_start).days`; `ramp_days = ramp.transfer_days if person.internal_transfer else ramp.days`; weight = `start_weight + (1 - start_weight) * min(days_in / ramp_days, 1)`. Fitted curve: `ramp.fitted[days_in // 30]` if in range else 1.0 (transfers still use the assumed transfer curve).

`composition_proposals`: for consecutive periods, compare `effective_engineers` over each; when `abs(curr - prev) / prev >= threshold`, emit `ProcessChange(date=curr.start.date(), note=f"effective engineers {prev:.2f} → {curr:.2f}", proposed=True)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_week_id_dst_boundary():
    # 2026-03-30 00:30 Europe/Berlin is Monday of W14 (after DST switch on 2026-03-29)
    at = datetime(2026, 3, 29, 22, 30, tzinfo=UTC)
    assert week_id(at, "Europe/Berlin") == "2026-W14"

def test_team_periods_falls_back_to_weeks_without_cycles():
    t = example_team(cycles_enabled=False)
    ps = team_periods(t, [], datetime(2026,11,2,tzinfo=UTC), datetime(2026,11,16,tzinfo=UTC))
    assert [p.kind for p in ps] == ["week", "week"]

def test_ramp_weight_linear_new_joiner():
    p = person(team_start=date(2026,1,1))
    assert ramp_weight(p, date(2026,1,1), Ramp()) == 0.25
    assert ramp_weight(p, date(2026,2,15), Ramp()) == pytest.approx(0.625)  # day 45
    assert ramp_weight(p, date(2026,6,1), Ramp()) == 1.0

def test_ramp_weight_internal_transfer_uses_30_days():
    p = person(team_start=date(2026,1,1), internal_transfer=True)
    assert ramp_weight(p, date(2026,1,31), Ramp()) == 1.0

def test_left_member_counts_only_while_present():
    p = person(team_start=date(2025,1,1), team_end=date(2026,1,1))
    assert ramp_weight(p, date(2025,12,31), Ramp()) == 1.0 and ramp_weight(p, date(2026,1,1), Ramp()) == 0.0

def test_effective_engineers_with_allocation():
    t = team_with([person(team_start=date(2025,1,1), allocation=0.5), person(team_start=date(2025,1,1))])
    assert effective_engineers(t, date(2026,1,5), date(2026,1,12)) == pytest.approx(1.5)

def test_composition_proposal_at_20_percent():
    # 5 → 4 effective engineers between two weeks
    assert len(composition_proposals(team_5_then_4(), two_weeks(), 0.20)) == 1
```

- [ ] **Step 2: Run** `uv run pytest tests/test_periods.py tests/test_team.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** with `zoneinfo.ZoneInfo`.
- [ ] **Step 4: Run** the same — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: periods, membership, ramp weighting"`

---

### Task 4: Statistics — summaries, XmR, Spearman, DORA bands

**Files:**
- Create: `src/em/stats/__init__.py`, `src/em/stats/summary.py`, `src/em/stats/xmr.py`, `src/em/stats/spearman.py`, `src/em/stats/bands.py`, `config/dora_bands_2024.yaml`
- Test: `tests/test_stats.py`

**Interfaces:**
- Produces: `median(xs) -> float|None`, `p85(xs) -> float|None`, `iqr(xs) -> float|None` (None on empty).
- Produces: `XmrResult(centre: float, upper: float, lower: float, provisional: bool, signals: dict[int, list[str]])`; `xmr(values: list[float], baseline_max: int = 20, min_points: int = 8, floor: float = 0.0) -> XmrResult|None` (None when `len(values) < min_points`). Baseline = first `min(baseline_max, len(values))` points; `provisional = len(values) < baseline_max`. `mR̄` = mean of |xᵢ−xᵢ₋₁| over the baseline; limits `centre ± 2.66·mR̄`, lower clipped at `floor`. Rule names: `"beyond_limit"` (point outside a limit), `"run_of_8"` (the 8th and later points of a run of ≥8 on one side of centre), `"3_of_4_near_limit"` (the 4th point of any window of 4 where ≥3 are on the same side beyond `centre ± 1.33·mR̄`). Signals indexed by position in `values`.
- Produces: `spearman(x, y) -> float|None` (average ranks for ties; None if either side constant or n<3); `spearman_ci(x, y, resamples: int, seed: int) -> tuple[float|None, float|None, float|None]` (rho, 2.5th, 97.5th percentile of bootstrap rhos, resampling pairs with `default_rng(seed)`; skip resamples where rho is None).
- Produces: `load_bands(path) -> Bands`; `band(bands: Bands, metric: Literal["deploy_frequency","lead_time","change_failure_rate","recovery_time"], value: float) -> str|None` — first band (elite → high → medium → low) whose threshold the value meets; `low` otherwise. Threshold keys: `min`/`min_exclusive` (higher is better) and `max`/`max_exclusive` (lower is better).

`config/dora_bands_2024.yaml` — values **verified** against the 2024 Accelerate State of DevOps Report, p. 13 ("Performance levels" table, v. 2024.3, https://services.google.com/fh/files/misc/2024_final_dora_report.pdf). Weekly conversions assume a 5-day working week:

```yaml
report: "Accelerate State of DevOps 2024, p.13 (v. 2024.3)"
source_url: "https://services.google.com/fh/files/misc/2024_final_dora_report.pdf"
published:   # verbatim cluster values, kept for display
  elite:  {lead_time: "Less than one day", deploy_frequency: "On demand (multiple deploys per day)", change_fail_rate: "5%", recovery: "Less than one hour", share: "19%"}
  high:   {lead_time: "Between one day and one week", deploy_frequency: "Between once per day and once per week", change_fail_rate: "20%", recovery: "Less than one day", share: "22%"}
  medium: {lead_time: "Between one week and one month", deploy_frequency: "Between once per week and once per month", change_fail_rate: "10%", recovery: "Less than one day", share: "35%"}
  low:    {lead_time: "Between one month and six months", deploy_frequency: "Between once per month and once every six months", change_fail_rate: "40%", recovery: "Between one week and one month", share: "25%"}
note: >-
  Clusters overlap in the report: medium CFR (10%) is below high (20%), and high and medium recovery
  are both "less than one day", so first-match classification never yields 'medium' for those two
  metrics. Recovery between one day and one week falls in no published cluster and classifies as 'low'.
  The report publishes no cluster thresholds for rework rate, so rework rate has no band.
deploy_frequency:     # deploys per week, higher is better
  elite: {min_exclusive: 5}     # more than once per working day
  high: {min: 1}
  medium: {min: 0.23}           # once per month ≈ 12/52 per week
lead_time:            # hours, lower is better
  elite: {max_exclusive: 24}
  high: {max: 168}
  medium: {max: 720}
change_failure_rate:  # fraction, lower is better
  elite: {max: 0.05}
  high: {max: 0.20}
  medium: {max: 0.10}
recovery_time:        # hours, lower is better
  elite: {max_exclusive: 1}
  high: {max_exclusive: 24}
  medium: {max_exclusive: 24}
```

- [ ] **Step 1: Write the failing tests**

```python
def test_p85_linear_method():
    assert p85([1,2,3,4,5,6,7,8,9,10]) == pytest.approx(8.65)

def test_xmr_limits_and_beyond_limit():
    vals = [10, 12, 11, 13, 10, 12, 11, 12, 30]
    r = xmr(vals)
    mr = mean(abs(a-b) for a, b in zip(vals[:-1], vals[1:]))   # baseline includes all 9 (< 20)
    assert r.centre == pytest.approx(mean(vals)) and r.upper == pytest.approx(mean(vals) + 2.66*mr)
    assert r.provisional is True and "beyond_limit" in r.signals[8]

def test_xmr_run_of_8():
    vals = [10]*10 + [11]*8   # baseline = first 18; last 8 above centre
    assert "run_of_8" in xmr(vals).signals[17]

def test_xmr_insufficient_data():
    assert xmr([1,2,3]) is None

def test_spearman_perfect_and_ties():
    assert spearman([1,2,3,4], [10,20,30,40]) == pytest.approx(1.0)
    assert spearman([1,1,1], [1,2,3]) is None

def test_spearman_ci_reproducible():
    a = spearman_ci(x, y, 2000, 20261124); b = spearman_ci(x, y, 2000, 20261124)
    assert a == b and a[1] <= a[0] <= a[2]

def test_bands_first_match():
    b = load_bands(Path("config/dora_bands_2024.yaml"))
    assert band(b, "change_failure_rate", 0.15) == "high"
    assert band(b, "deploy_frequency", 0.1) == "low"
    assert band(b, "deploy_frequency", 5) == "high" and band(b, "deploy_frequency", 6) == "elite"
    assert band(b, "recovery_time", 48) == "low"
    assert band(b, "lead_time", 12) == "elite"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_stats.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** (numpy only; no scipy).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: summary stats, XmR, Spearman, DORA bands"`

---

### Task 5: Monte Carlo forecasting and backtesting

**Files:**
- Create: `src/em/stats/montecarlo.py`
- Test: `tests/test_montecarlo.py`

**Interfaces:**
- Produces:
  - `Forecast(p50: float, p85: float, p95: float)`
  - `how_many(samples: list[float], weeks: int, trials: int, seed: int) -> Forecast` — per trial, sum `weeks` draws (with replacement) from `samples`. Confidence semantics: P85 is the amount reached in at least 85% of trials, i.e. `np.percentile(totals, 15)`; P50 → 50th; P95 → 5th.
  - `when_done(samples: list[float], target: float, trials: int, seed: int, max_weeks: int = 520) -> Forecast` — per trial, weeks until cumulative draws ≥ target; P85 = `np.percentile(weeks, 85)`. If all samples are 0, raise `ValueError("no throughput")`.
  - `BacktestResult(n_windows: int, calibration_p85: float|None, median_ape_p50: float|None)`
  - `backtest(weekly: list[float], window: int, horizon: int, trials: int, seed: int) -> BacktestResult` — for each start `t` with `t ≥ window` and `t + horizon ≤ len(weekly)`: forecast `how_many(weekly[t-window:t], horizon)`; actual = `sum(weekly[t:t+horizon])`; hit if `actual ≥ p85`. `calibration_p85` = hits / n_windows. APE = `|p50 − actual| / actual` over windows with `actual > 0`; report the median.

- [ ] **Step 1: Write the failing tests**

```python
def test_how_many_constant_throughput():
    f = how_many([5,5,5], weeks=4, trials=10000, seed=20261124)
    assert (f.p50, f.p85, f.p95) == (20, 20, 20)

def test_how_many_p85_below_p50():
    f = how_many([0, 10], weeks=4, trials=10000, seed=20261124)
    assert f.p95 <= f.p85 <= f.p50

def test_when_done_reproducible_and_ordered():
    a = when_done([2,3,5,8], 40, 10000, 20261124); b = when_done([2,3,5,8], 40, 10000, 20261124)
    assert a == b and a.p50 <= a.p85 <= a.p95

def test_when_done_zero_throughput_raises():
    with pytest.raises(ValueError):
        when_done([0,0], 5, 100, 1)

def test_backtest_stationary_series_is_calibrated():
    rng = np.random.default_rng(7); weekly = list(rng.poisson(6, 80))
    r = backtest(weekly, window=12, horizon=2, trials=2000, seed=20261124)
    assert r.n_windows == 67 and 0.75 <= r.calibration_p85 <= 0.95
```

- [ ] **Step 2: Run** `uv run pytest tests/test_montecarlo.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** vectorized with `rng.integers(0, len(samples), size=(trials, weeks))`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: Monte Carlo forecasts and backtests"`

---

### Task 6: Linear source

**Files:**
- Create: `src/em/sources/__init__.py`, `src/em/sources/linking.py`, `src/em/sources/linear.py`, `tests/fixtures/linear/*.json`
- Test: `tests/test_linking.py`, `tests/test_linear.py`

**Interfaces:**
- Produces (`em.sources.linking`): `extract_linear_keys(text: str, team_keys: list[str]) -> list[str]` (case-insensitive `\b(KEY)-(\d+)\b`, returned upper-case, de-duplicated, sorted); `parse_revert(title: str, body: str) -> tuple[list[str], int|None]` (shas from `This reverts commit <7–40 hex>`; PR number from `Reverts <owner>/<repo>#<n>`; title must start with `Revert "`, else `([], None)`).
- Produces (`em.sources`): `SyncResult(source: str, ok: bool, records: dict[str, int], cursor: str|None, error: str|None)`; `class SourceError(Exception)`.
- Produces (`em.sources.linear`):
  - `LinearClient(api_key: str, http: httpx.Client|None = None, url: str = "https://api.linear.app/graphql")` with `query(q: str, variables: dict) -> dict` — header `Authorization: <api_key>`; on HTTP 429 or GraphQL error code `RATELIMITED`, retry with backoff 1, 2, 4, 8, 16 s (sleep function injectable for tests) then raise `SourceError`.
  - `fetch_settings(client, team_id) -> tuple[TeamSettings, list[State], list[Label], list[LinearUser]]`
  - `sync_linear(client, store: JsonlStore, team: TeamConfig, cursors: dict, now: datetime) -> SyncResult` — issues where `updatedAt > cursor` (or `now − backfill_months` on first run), 100 per page, including `history`, `relations`, `attachments` (GitHub PR URLs); plus cycles, projects, settings/states/labels/users. Upserts everything only after all pages succeed; the new cursor is the max `updatedAt` seen. On any `SourceError`, store nothing and return `ok=False` with the old cursor.
- Linear history entries map to `IssueEvent` kinds: `fromStateId/toStateId → state`, `fromEstimate/toEstimate → estimate`, `fromCycleId/toCycleId → cycle`, `fromAssigneeId/toAssigneeId → assignee`; one history entry can yield several events, ids `"<historyId>:<kind>"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_extract_keys():
    assert extract_linear_keys("feat/eng-12 fixes ENG-7 and OPS-1", ["ENG"]) == ["ENG-12", "ENG-7"]

def test_parse_revert():
    assert parse_revert('Revert "Add x"', "This reverts commit abc1234.") == (["abc1234"], None)
    assert parse_revert("Add x", "This reverts commit abc1234.") == ([], None)

@respx.mock
def test_sync_linear_paginates_and_maps_history(tmp_path):
    mock_linear_pages(respx, "tests/fixtures/linear/issues_page1.json", "tests/fixtures/linear/issues_page2.json")
    r = sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    assert r.ok and r.records["issues"] == 150
    kinds = {e.kind for e in JsonlStore(tmp_path).load(IssueEvent)}
    assert kinds == {"state", "estimate", "cycle", "assignee"}

@respx.mock
def test_rate_limit_mid_pagination_stores_nothing(tmp_path):
    mock_linear_page_then_429(respx)
    r = sync_linear(client(sleep=lambda s: None), JsonlStore(tmp_path), example_team(), {"linear": "2026-11-01T00:00:00Z"}, NOW)
    assert not r.ok and r.cursor == "2026-11-01T00:00:00Z"
    assert not (tmp_path / "raw").exists()
```

- [ ] **Step 2: Run** `uv run pytest tests/test_linking.py tests/test_linear.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.** Fixtures are synthetic JSON in Linear's GraphQL response shape.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: Linear sync"`

---

### Task 7: GitHub source

**Files:**
- Create: `src/em/sources/github.py`, `tests/fixtures/github/*.json`
- Test: `tests/test_github.py`

**Interfaces:**
- Consumes: `SyncResult`, `SourceError`, `extract_linear_keys`, `parse_revert`.
- Produces:
  - `GitHubClient(token: str, http: httpx.Client|None = None, base_url: str = "https://api.github.com", sleep=time.sleep)` with `get(path, params) -> Any` and `paginate(path, params) -> Iterator[dict]` (follows `Link: rel="next"`; on 403/429 with rate-limit headers, waits until `X-RateLimit-Reset`, at most 3 times, then raises `SourceError`; 5xx retried 3× then `SourceError`).
  - `sync_github(client, store, team, cursors, now) -> SyncResult` — per repo in `team.repos`:
    - PRs: `GET /repos/{repo}/pulls?state=all&sort=updated&direction=desc&per_page=100`, stopping at `updated_at ≤ cursor`. For each new or changed PR: reviews (`/pulls/{n}/reviews`) and commits (`/pulls/{n}/commits`) → `first_commit_at` = min author date. `linear_keys` from head ref, title and body using `team.linear_team_key`; `reverts_*` from `parse_revert`.
    - Deploys by `deploy_source`: `deployments` → `/deployments?environment=<env>` plus the latest status per deployment (`status = state`); `workflow` → `/actions/workflows/{workflow_file}/runs?status=success&branch=<default>`; `releases` → `/releases` (published, not draft or prerelease). Only successful deploys are stored as `status="success"`.
    - `commit_shas` for each deploy = commits from `GET /compare/{prev_sha}...{sha}` against the previous successful deploy of the same repo and environment. The earliest deploy in the window has no previous deploy → `baseline=True`, `commit_shas=[]`.
    - Cursor per repo, key `"github:<repo>"`. All repos are written only if every repo succeeds; otherwise nothing is written and the result is `ok=False`.

- [ ] **Step 1: Write the failing tests**

```python
@respx.mock
def test_sync_prs_reviews_first_commit(tmp_path):
    mock_github(respx, "tests/fixtures/github/")
    r = sync_github(gh(), JsonlStore(tmp_path), example_team(), {}, NOW)
    pr = {p.number: p for p in JsonlStore(tmp_path).load(PullRequest)}[42]
    assert r.ok and pr.linear_keys == ["ENG-12"] and pr.first_commit_at == dt("2026-11-02T09:00:00Z")

@respx.mock
def test_first_deploy_is_baseline(tmp_path):
    mock_github(respx, "tests/fixtures/github/")
    sync_github(gh(), JsonlStore(tmp_path), example_team(), {}, NOW)
    deploys = sorted(JsonlStore(tmp_path).load(Deploy), key=lambda d: d.at)
    assert deploys[0].baseline and deploys[0].commit_shas == []
    assert not deploys[1].baseline and len(deploys[1].commit_shas) > 0

@respx.mock
def test_server_error_stores_nothing(tmp_path):
    mock_github_5xx(respx)
    r = sync_github(gh(sleep=lambda s: None), JsonlStore(tmp_path), example_team(), {}, NOW)
    assert not r.ok and not (tmp_path / "raw").exists()
```

- [ ] **Step 2: Run** `uv run pytest tests/test_github.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: GitHub sync"`

---

### Task 8: Metric rows, compute context, issue timelines

**Files:**
- Create: `src/em/metrics/__init__.py`, `src/em/metrics/rows.py`, `src/em/metrics/timeline.py`, `tests/fixtures/synth.py`
- Test: `tests/test_timeline.py`, `tests/test_rows.py`

**Interfaces:**
- Produces (`em.metrics.rows`):
  - `MetricRow(metric_id, team, scope: str = "team", segment: str|None = None, period_kind, period: str, period_start: datetime, value: float|None, n: int, coverage: float|None, method_version: int, data_as_of: datetime, computed_at: datetime, status: Literal["ok","low_n","not_configured","insufficient_data","source_stale"], extras: dict[str, float|str|None] = {}, centre/upper/lower: float|None = None, provisional: bool = False, signals: list[str] = [], band: str|None = None)`; `key() -> tuple` = (metric_id, team, scope, segment, period_kind, period, method_version); `content() -> dict` = dump without `computed_at`.
  - `ComputeContext(team, catalogue, issues, events, cycles, states, prs, reviews, deploys, timelines: dict[str, IssueTimeline], weeks: list[Period], cycle_periods: list[Period], now: datetime, data_as_of: dict[str, datetime])` with `source_as_of(defn) -> datetime` (min over `defn.sources`).
  - `make_row(ctx, metric_id, period: Period, value, n, coverage, segment=None, extras=None) -> MetricRow` — looks up the `MetricDef`; returns `status="not_configured"` with `value=None` if any `requires` section is `needs_review`; `status="low_n"` if `n < min_n` (value kept); otherwise `"ok"`.
- Produces (`em.metrics.timeline`):
  - `points(raw: float|None, estimates: Estimates) -> float|None` (None if `scale == "none"` or raw is None; `mapping[str(raw)]` when present, else raw).
  - `IssueTimeline(issue_id, created_at, first_active_at|None, done_at|None, canceled: bool, active_seconds: float, waiting_seconds: float, reestimated: bool, points: float|None, work_type: WorkType|None, assignee_id|None)` with `category_at(t) -> Category`, `cycle_at(t) -> str|None`, `points_at(t) -> float|None`.
  - `build_timelines(issues, events, team) -> dict[str, IssueTimeline]` — replays state/estimate/cycle events in time order starting from the issue's initial values (the first event's `from_value`, or the current value if there are no events). `first_active_at` = first entry into `active` or `waiting`. `done_at` = the last entry into `done` if the final category is `done`, else None (reopened-then-done uses the later completion). `active_seconds`/`waiting_seconds` are summed between `first_active_at` and `done_at` (or `now` for open items). `reestimated` = an estimate event after `first_active_at`. `work_type` = the first label matching `work_types.labels`, else `work_types.default`.
- Produces (`tests/fixtures/synth.py`): `synth_team(seed: int = 1) -> SynthData` — a deterministic 26-week synthetic team (config, issues, events, cycles, states, PRs, reviews, deploys) including one reopened issue, one canceled issue, one estimate changed mid-cycle, one issue moved between cycles, one PR without a linked ticket, one deploy shipping 3 PRs, one revert of a shipped PR, and one incident linked to an issue. Used by Tasks 9–15.

- [ ] **Step 1: Write the failing tests**

```python
def test_reopened_issue_uses_final_done():
    tl = build_timelines(*reopened_case(), example_team())["I1"]
    assert tl.done_at == dt("2026-11-10T12:00:00Z")

def test_canceled_not_done():
    assert build_timelines(*canceled_case(), example_team())["I2"].done_at is None

def test_active_waiting_split():
    tl = build_timelines(*active_waiting_case(), example_team())["I3"]   # 2 days In Progress, 1 day In Review
    assert tl.active_seconds == 2*86400 and tl.waiting_seconds == 86400

def test_cycle_membership_over_time():
    tl = build_timelines(*moved_cycle_case(), example_team())["I4"]
    assert tl.cycle_at(dt("2026-11-03T00:00:00Z")) == "C1" and tl.cycle_at(dt("2026-11-12T00:00:00Z")) == "C2"

def test_tshirt_mapping():
    assert points(3.0, Estimates(scale="tshirt", mapping={"3.0": 5})) == 5

def test_make_row_not_configured_when_section_needs_review():
    ctx = synth_ctx(); ctx.team.workflow.review.status = "needs_review"
    r = make_row(ctx, "flow.cycle_time", ctx.weeks[0], 3.0, 20, 1.0)
    assert r.status == "not_configured" and r.value is None
```

- [ ] **Step 2: Run** `uv run pytest tests/test_timeline.py tests/test_rows.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.** Add the `flow.cycle_time` catalogue entry to `config/metrics.yaml` (needed by the last test; Task 9 adds the rest of the Flow entries).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: metric rows and issue timelines"`

---

### Task 9: Flow and estimation metrics

**Files:**
- Create: `src/em/metrics/flow.py`, `src/em/metrics/estimation.py`
- Modify: `config/metrics.yaml` (catalogue entries for every id below, `method_version: 1`)
- Test: `tests/test_flow.py`, `tests/test_estimation.py`

**Interfaces:**
- Consumes: `ComputeContext`, `make_row`, `IssueTimeline`, `median`, `p85`, `iqr`, `spearman_ci`.
- Produces: `compute_flow(ctx) -> list[MetricRow]`, `compute_estimation(ctx) -> list[MetricRow]`.

Metric ids. Weekly unless noted; "done in week" = `done_at` falls in the week; times in days.
- Flow (`requires: [workflow]`):
  - `flow.cycle_time`: value median `done_at − first_active_at`; `extras.p85`; `n` = done items with a start; coverage = that n ÷ done items.
  - `flow.lead_time`: `done_at − created_at`.
  - `flow.throughput`: count of items done in the week.
  - `flow.wip`: items whose `category_at(week.end)` is active or waiting.
  - `flow.aging_wip`: of those, the count older than the P85 cycle time of the trailing 12 weeks; `extras.threshold_days`.
  - `flow.efficiency`: Σactive ÷ Σ(active+waiting) over done items.
  - `flow.distribution` (`requires` adds `work_types`): one row per segment `feature|defect|debt|risk`, value = share of done items.
- Estimation (`requires: [workflow, estimates]`):
  - `estimation.items_completed`, `estimation.points_completed`.
  - `estimation.points_per_item`: points ÷ estimated done items.
  - `estimation.coverage`: estimated done ÷ done.
  - `estimation.reestimation_rate`: share of done items with `reestimated`.
  - Window metrics (`period_kind: window`): one row per week end, covering the trailing `estimation_window_weeks`.
    - `estimation.cycle_time_by_size`: segment = points value as string; value median days; `extras.p85`, `extras.iqr`.
    - `estimation.signal_strength`: value rho; `extras.ci_low`, `extras.ci_high`; `min_n: 20`.

- [ ] **Step 1: Write the failing tests** (hand-computed on `synth_team()`; compute expected values in the test from the fixture's documented weekly table, never by calling the code under test)

```python
def test_throughput_and_cycle_time_week_45():
    rows = by_id(compute_flow(synth_ctx()), period="2026-W45")
    assert rows["flow.throughput"].value == 6
    assert rows["flow.cycle_time"].value == pytest.approx(2.5) and rows["flow.cycle_time"].extras["p85"] == pytest.approx(4.25)

def test_flow_efficiency_week_45():
    assert by_id(compute_flow(synth_ctx()), period="2026-W45")["flow.efficiency"].value == pytest.approx(0.6)

def test_distribution_segments_sum_to_one():
    rows = [r for r in compute_flow(synth_ctx()) if r.metric_id == "flow.distribution" and r.period == "2026-W45"]
    assert sum(r.value for r in rows) == pytest.approx(1.0)

def test_points_and_items_side_by_side():
    rows = by_id(compute_estimation(synth_ctx()), period="2026-W45")
    assert rows["estimation.items_completed"].value == 6 and rows["estimation.points_completed"].value == 17

def test_signal_strength_low_n_flagged():
    r = first(compute_estimation(synth_ctx(weeks=4)), "estimation.signal_strength")
    assert r.status == "low_n"

def test_estimation_not_configured_without_scale():
    ctx = synth_ctx(); ctx.team.estimates.review.status = "needs_review"
    assert all(r.status == "not_configured" for r in compute_estimation(ctx))
```

- [ ] **Step 2: Run** `uv run pytest tests/test_flow.py tests/test_estimation.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.** If the fixture's weekly table and the test values disagree, fix the fixture table (`tests/fixtures/synth.py` docstring), not the assertion logic.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: flow and estimation metrics"`

---

### Task 10: Velocity and commitment

**Files:**
- Create: `src/em/metrics/velocity.py`
- Modify: `config/metrics.yaml`
- Test: `tests/test_velocity.py`

**Interfaces:**
- Produces: `compute_velocity(ctx) -> list[MetricRow]`. Periods = `ctx.cycle_periods` if cycles are enabled, else `ctx.weeks`.
  - `velocity.points` (`requires: [workflow, estimates]`): points done within the period, counting items whose `cycle_at(done_at)` is this cycle (weeks: done in week).
  - `velocity.rolling_mean`: mean of the last `velocity_window` periods' points.
  - `velocity.cv`: stdev (ddof=1) ÷ mean over the same window; None if mean is 0.
  - Commitment metrics (`requires: [workflow, estimates, cycles]`; **cycles only**; without cycles emit one `not_configured` row per week):
    - `commitment.say_do`: committed = items with `cycle_at(start)` == cycle; value = their points done by cycle end ÷ committed points.
    - `commitment.scope_added`: points of items that entered the cycle after start.
    - `commitment.scope_removed`: points of items that left before end without being done.
    - `commitment.carryover_points`, `commitment.carryover_items`: in the cycle at end and not done.

- [ ] **Step 1: Write the failing tests**

```python
def test_say_do_cycle_3():
    r = by_id(compute_velocity(synth_ctx()), period="cycle-3")
    assert r["commitment.say_do"].value == pytest.approx(13/16)
    assert r["commitment.scope_added"].value == 3 and r["commitment.carryover_items"].value == 1

def test_estimate_changed_mid_cycle_uses_value_at_start_for_commitment():
    r = by_id(compute_velocity(synth_ctx()), period="cycle-2")
    assert r["commitment.say_do"].extras["committed_points"] == 11

def test_no_cycles_weekly_velocity_and_commitment_not_configured():
    rows = compute_velocity(synth_ctx(cycles_enabled=False))
    assert {r.period_kind for r in rows if r.metric_id == "velocity.points"} == {"week"}
    assert all(r.status == "not_configured" for r in rows if r.metric_id.startswith("commitment."))
```

- [ ] **Step 2: Run** `uv run pytest tests/test_velocity.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: velocity and commitment metrics"`

---

### Task 11: Team attribution and PR flow

**Files:**
- Create: `src/em/metrics/attribution.py`, `src/em/metrics/pr.py`
- Modify: `config/metrics.yaml`
- Test: `tests/test_attribution.py`, `tests/test_pr.py`

**Interfaces:**
- Produces (`attribution`): `team_prs(ctx) -> list[PullRequest]` — per repo `attribution`: `whole_repo` → all; `linked_linear_team` → PRs whose `linear_keys` contain `team.linear_team_key`; `author` → author ∈ people's github logins; `paths` → requires file paths, which are not synced in this project, so the repo is treated as `not_configured` and a warning goes into extras. `team_deploys(ctx) -> list[Deploy]` — `whole_repo` → all; otherwise deploys whose `commit_shas` include the `merge_commit_sha` of at least one team PR. `is_bot(login) -> bool` (`login.endswith("[bot]")`).
- Produces (`pr`): `compute_pr(ctx) -> list[MetricRow]` (`requires: [repos]`, weekly by merge week, times in hours). Ids:
  - `pr.time_to_first_review`: created → first non-author, non-bot review.
  - `pr.time_to_merge`: created → merged.
  - `pr.review_rounds`: number of non-author, non-bot review submissions before merge; median.
  - `pr.size`: additions + deletions; median, `extras.p85`.
  - `pr.unreviewed_share`: share of merged PRs with zero non-author, non-bot reviews.

- [ ] **Step 1: Write the failing tests**

```python
def test_linked_team_filters_other_team_prs():
    ctx = synth_ctx(extra_prs=[pr(linear_keys=["OPS-1"])])
    assert all("ENG" in k for p in team_prs(ctx) for k in p.linear_keys)

def test_bot_reviews_ignored():
    r = by_id(compute_pr(synth_ctx(bot_review_on=42)), period="2026-W45")
    assert r["pr.time_to_first_review"].value == pytest.approx(5.0)

def test_unreviewed_share():
    assert by_id(compute_pr(synth_ctx()), period="2026-W45")["pr.unreviewed_share"].value == pytest.approx(0.25)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_attribution.py tests/test_pr.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: team attribution and PR flow metrics"`

---

### Task 12: DORA metrics

**Files:**
- Create: `src/em/metrics/dora.py`
- Modify: `config/metrics.yaml`
- Test: `tests/test_dora.py`

**Interfaces:**
- Consumes: `team_prs`, `team_deploys`, `load_bands`, `band`.
- Produces: `shipped_in(ctx) -> dict[str, str]` (PR id → id of the first non-baseline deploy whose `commit_shas` contains its merge sha); `failures(ctx) -> list[Failure]` with `Failure(deploy_id: str|None, kind: Literal["revert","hotfix","incident"], detected_at, restored_at|None, source_id)`; `compute_dora(ctx) -> list[MetricRow]` (`requires: [repos, incidents]`, weekly by deploy week, times in hours).
- Failure attribution, causal only:
  - **revert**: a revert PR whose `reverts_shas` or `reverts_pr` resolves to a PR shipped in D → failure of D. `detected_at` = revert PR created; `restored_at` = deploy time of the revert PR.
  - **hotfix**: a PR whose head ref starts with a `hotfix_branch_prefixes` entry or that has a `hotfix_labels` label, and whose `linear_keys` include a key belonging to an issue whose PR shipped in D. Times as for reverts.
  - **incident**: a Linear issue with a label in `incidents.linear_labels` that has a relation to an issue (or a `pr_urls` entry to a PR) shipped in D. `detected_at` = incident created; `restored_at` = incident `completed_at`. Incidents with no such link become `Failure(deploy_id=None, ...)`.
- Ids:
  - `dora.deploy_frequency`: non-baseline team deploys in the week.
  - `dora.lead_time`: per shipped PR, first commit → deploy; median, `extras.p85`; n = PRs.
  - `dora.change_failure_rate`: failed deploys ÷ non-baseline deploys.
  - `dora.unattributed_failures`: count; `extras.attribution_coverage` = attributed incidents ÷ all incidents.
  - `dora.recovery_time`: median of `restored_at − detected_at`.
  - `dora.rework_rate`: deploys shipping ≥1 revert or hotfix PR ÷ deploys.
- Bands are attached in Task 14, not here.

- [ ] **Step 1: Write the failing tests**

```python
def test_deploy_with_three_prs_lead_times():
    r = by_id(compute_dora(synth_ctx()), period="2026-W46")["dora.lead_time"]
    assert r.n == 3 and r.value == pytest.approx(30.0)

def test_revert_marks_shipping_deploy_failed():
    f = [x for x in failures(synth_ctx()) if x.kind == "revert"]
    assert len(f) == 1 and f[0].deploy_id == "example-org/app:dep-7"

def test_unlinked_incident_is_unattributed_not_spread():
    ctx = synth_ctx(extra_incident_unlinked=True)
    r = by_id(compute_dora(ctx), period="2026-W46")
    assert r["dora.unattributed_failures"].value == 1
    assert r["dora.change_failure_rate"].value == pytest.approx(1/4)   # unchanged by the unlinked incident

def test_baseline_deploy_excluded():
    rows = compute_dora(synth_ctx())
    first_week = min(r.period for r in rows if r.metric_id == "dora.deploy_frequency")
    assert by_id(rows, period=first_week)["dora.deploy_frequency"].value == 1   # 2 deploys that week, one baseline
```

- [ ] **Step 2: Run** `uv run pytest tests/test_dora.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: DORA metrics with causal failure attribution"`

---

### Task 13: Per-engineer normalization, ramp fitting, forecast rows

**Files:**
- Create: `src/em/metrics/engineers.py`, `src/em/metrics/forecast.py`
- Modify: `src/em/team.py` (add `fit_ramp_curve`), `config/metrics.yaml`
- Test: `tests/test_engineers.py`, `tests/test_forecast.py`

**Interfaces:**
- Produces (`team`): `fit_ramp_curve(team, completions: list[tuple[str, date]], months: int = 6, min_joiners: int = 4) -> list[float]|None`.
  - Joiners: people with `team_start` ≥ 6 months before the last completion, `internal_transfer=False`, and a start date after the earliest data.
  - Established members in month X: members with tenure ≥ 6 months.
  - For joiner j and tenure month m (0–5): ratio = j's completions in that calendar month ÷ median completions of established members in the same month (skip if that median is 0).
  - `curve[m]` = median ratio across joiners, capped at 1.0.
  - Returns None if fewer than `min_joiners` joiners qualify.
- Produces (`engineers`): `compute_engineers(ctx) -> list[MetricRow]` (`requires: [people]`):
  - `team.effective_engineers` (weekly): value from `effective_engineers`; `extras.curve` = `"assumed"` or `"fitted"`.
  - `team.throughput_per_engineer` (`requires: [people, workflow]`, `cross_team_safe: true`): weekly throughput ÷ effective engineers.
- Produces (`forecast`):
  - `compute_forecast_rows(ctx) -> list[MetricRow]` (`requires: [workflow]`; points variants also require `estimates`): `forecast.backtest_calibration` and `forecast.backtest_error`, segment `items|points`, `period_kind: window`, one row per run at the latest complete week, `n` = n_windows.
  - `forecast_how_many(ctx, unit: Literal["items","points"], weeks: int) -> Forecast`, `forecast_when(ctx, unit, target: float) -> Forecast` — both use the last `mc_window_weeks` complete weeks of throughput (for the CLI).
- Set `cross_team_safe: true` in the catalogue for: `team.throughput_per_engineer`, `flow.cycle_time`, all `dora.*`, `commitment.say_do`, `velocity.cv`, `estimation.signal_strength`. Raw-points metrics must be `false`.

- [ ] **Step 1: Write the failing tests**

```python
def test_fit_ramp_curve_needs_four_joiners():
    assert fit_ramp_curve(team_with_joiners(3), completions_fixture()) is None

def test_fit_ramp_curve_values():
    curve = fit_ramp_curve(team_with_joiners(4), completions_fixture())
    assert curve == pytest.approx([0.2, 0.4, 0.6, 0.8, 1.0, 1.0])

def test_throughput_per_engineer_uses_effective_count():
    r = by_id(compute_engineers(synth_ctx()), period="2026-W45")["team.throughput_per_engineer"]
    assert r.value == pytest.approx(6 / 4.475)

def test_backtest_rows_for_both_units():
    segs = {r.segment for r in compute_forecast_rows(synth_ctx()) if r.metric_id == "forecast.backtest_calibration"}
    assert segs == {"items", "points"}

def test_raw_points_not_cross_team_safe():
    c = load_catalogue(Path("config/metrics.yaml"))
    assert not c.get("estimation.points_completed").cross_team_safe and not c.get("velocity.points").cross_team_safe
```

- [ ] **Step 2: Run** `uv run pytest tests/test_engineers.py tests/test_forecast.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: per-engineer normalization, ramp fit, forecast rows"`

---

### Task 14: Compute orchestration

**Files:**
- Create: `src/em/compute.py`
- Test: `tests/test_compute.py`

**Interfaces:**
- Consumes: everything in Tasks 8–13, `xmr`, `band`, `composition_proposals`, `JsonlStore`.
- Produces:
  - `build_context(store, team, catalogue, now, data_as_of) -> ComputeContext`
  - `compute_team(ctx) -> list[MetricRow]` — concatenates `compute_flow`, `compute_estimation`, `compute_velocity`, `compute_pr`, `compute_dora`, `compute_engineers`, `compute_forecast_rows`; raises `ValueError` if any row's `metric_id` is missing from the catalogue; then `annotate_xmr` and `attach_bands`.
  - `annotate_xmr(rows, process_changes, params) -> list[MetricRow]` — group by (metric_id, segment, period_kind), sort by `period_start`, and split into eras at each non-proposed `ProcessChange` whose `metrics` is `"all"` or contains the metric_id. Run `xmr` per era on rows with status `ok` and non-null value; set centre/upper/lower/provisional/signals. Eras with fewer than `xmr_min_points` points: rows keep their status if not `ok`, otherwise become `insufficient_data` with the value kept.
  - `attach_bands(rows, bands)` — maps `dora.deploy_frequency|lead_time|change_failure_rate|recovery_time` rows to a band.
  - `filter_stale(rows, failed_sources: set[str], catalogue, last_success: dict[str, datetime]) -> list[MetricRow]` — drops rows whose metric needs a failed source and whose period ends after that source's `last_success`.
  - `write_snapshots(store, rows) -> int` — upsert into `snapshots/metrics/<YYYY-MM of period_start>.jsonl` by `key()`; a row is replaced only if `content()` differs; returns the number changed.
  - `compute_all(store, teams, catalogue, now, data_as_of, failed_sources, last_success) -> ComputeResult(rows_changed: int, proposals: list[ProcessChange])`

- [ ] **Step 1: Write the failing tests**

```python
def test_compute_twice_writes_nothing_second_time(tmp_path):
    store = synth_store(tmp_path)
    assert compute_all(store, [synth_team().config], cat(), NOW, AS_OF, set(), AS_OF).rows_changed > 0
    before = snapshot_bytes(tmp_path)
    assert compute_all(store, [synth_team().config], cat(), NOW + timedelta(hours=2), AS_OF, set(), AS_OF).rows_changed == 0
    assert snapshot_bytes(tmp_path) == before

def test_needs_review_workflow_yields_no_flow_numbers(tmp_path):
    team = synth_team().config; team.workflow.review.status = "needs_review"
    rows = compute_team(build_context(synth_store(tmp_path), team, cat(), NOW, AS_OF))
    flow = [r for r in rows if r.metric_id.startswith("flow.")]
    assert flow and all(r.status == "not_configured" and r.value is None for r in flow)

def test_process_change_restarts_limits():
    rows = annotate_xmr(series_rows([10]*12 + [20]*12), [ProcessChange(date=d(12), note="x")], params())
    assert rows[0].centre == 10 and rows[-1].centre == 20

def test_uncatalogued_metric_raises():
    with pytest.raises(ValueError):
        compute_team(ctx_with_rogue_metric())

def test_stale_source_open_period_not_written():
    rows = filter_stale(synth_rows(), {"github"}, cat(), {"github": dt("2026-11-20T00:00:00Z")})
    assert not any(r.metric_id.startswith("pr.") and r.period == "2026-W48" for r in rows)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_compute.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -v` (full suite) — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: compute orchestration, XmR annotation, snapshots"`

---

### Task 15: Pipeline, run log, data repo, query, CLI

**Files:**
- Create: `src/em/runlog.py`, `src/em/datarepo.py`, `src/em/query.py`, `src/em/pipeline.py`, `src/em/cli.py`
- Test: `tests/test_pipeline.py`, `tests/test_datarepo.py`, `tests/test_cli.py`

**Interfaces:**
- Produces (`runlog`): `RunRecord(run_id: str, started_at, finished_at, status: Literal["ok","partial","failed"], sources: dict[str, SyncResult], rows_changed: int, proposals: list[ProcessChange])`; `append_run(store, rec)` → `runs/<YYYY-MM>.jsonl`; `last_success(store) -> dict[str, datetime]`.
- Produces (`datarepo`): `pull(storage: StorageConfig, remote_url: str|None = None) -> Path` — clones `git@github.com:<owner>/<repo>.git` (or `remote_url`) into `local_path`, checks out `branch`; if the branch doesn't exist, creates it as an orphan with an empty commit. `push(storage, message: str) -> bool` — `git add -A`, commit (no-op → False), push; on rejection `git pull --rebase` and push once more; a second failure raises `DataRepoError`. Uses `subprocess.run([...], check=True)`.
- Produces (`query`): `rows(db_path, metric_id: str|None, team: str|None, last: int) -> list[dict]`; `describe(catalogue, metric_id) -> dict` (definition, formula, unit, min_n, method_version, requires).
- Produces (`pipeline`): `run(config_dir: Path, data_dir: Path, now: datetime, linear: LinearClient|None, github: GitHubClient|None, sources: set[str] = {"linear","github"}) -> RunRecord` — loads teams, catalogue and cursors; syncs each source per team, isolating failures; saves cursors only for successful sources; calls `compute_all` with `failed_sources`; rebuilds SQLite at `data_dir/cache.sqlite`; appends the run record. Status: `ok` if all sources succeeded, `partial` if some failed, `failed` if all failed.
- Produces (`cli`, typer app `em`). Every command takes `--config config` and `--data data`; output is human-readable by default and `--json` for skills.
  - `em data pull` / `em data push -m MSG`
  - `em sync [--source linear|github]` (sync only)
  - `em compute`
  - `em run` (pipeline; exit code 0 for ok, 2 for partial, 1 for failed)
  - `em query [METRIC] [--team T] [--last N] [--describe] [--list]`
  - `em forecast how-many --weeks N --unit items|points [--team T]`
  - `em forecast when --target N --unit items|points [--team T]`
  - `em ramp fit [--team T] [--write]` (writes `ramp.fitted` and `curve: fitted` to the team YAML only with `--write`)
  - `em baseline reset --metric ID|all --from DATE --note TEXT [--team T]` (appends a `ProcessChange` to the team YAML)
  - `em config status [--team T]` (each section's review status)
  - `em config set-status SECTION STATUS [--team T] [--entry ID]`
  - `em detect` is added in Task 16.

- [ ] **Step 1: Write the failing tests**

```python
@respx.mock
def test_run_partial_when_github_fails(tmp_path):
    mock_linear_ok(respx); mock_github_5xx(respx)
    rec = run(synth_config_dir(tmp_path), tmp_path/"data", NOW, linear_client(), gh(sleep=lambda s: None))
    assert rec.status == "partial" and rec.sources["github"].ok is False
    assert read_cursors(tmp_path/"data").get("github:example-org/app") is None

def test_push_rebases_once_on_conflict(tmp_path):
    remote = bare_repo_with_branch(tmp_path, "claude/data"); a = clone(remote); b = clone(remote)
    commit_file(b, "x"); push_raw(b)
    commit_file(a, "y")
    assert push(storage_at(a), "m") is True and remote_has_files(remote, ["x", "y"])

def test_cli_query_json(tmp_path):
    out = CliRunner().invoke(app, ["query", "flow.throughput", "--last", "2", "--json", "--config", ..., "--data", ...])
    assert out.exit_code == 0 and len(json.loads(out.stdout)) == 2

def test_cli_baseline_reset_appends_process_change(tmp_path):
    CliRunner().invoke(app, ["baseline", "reset", "--metric", "all", "--from", "2027-02-01", "--note", "1-week cycles", ...])
    assert load_team(team_path(tmp_path)).process_changes[-1].date == date(2027, 2, 1)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_pipeline.py tests/test_datarepo.py tests/test_cli.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -v` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: pipeline, run log, data repo sync, CLI"`

---

### Task 16: Convention detection

**Files:**
- Create: `src/em/detect.py`
- Modify: `src/em/cli.py` (add `em detect`)
- Test: `tests/test_detect.py`

**Interfaces:**
- Consumes: `fetch_settings`, `LinearClient`, `GitHubClient`, `TeamConfig` models.
- Produces: `detect_team(linear, github, team_key: str, now: datetime) -> tuple[TeamConfig, list[str]]` (config draft + human-readable `needs_review` list); CLI `em detect --team-key ENG --write config/teams/<key>.yaml` (refuses to overwrite sections already `confirmed` and merges only `detected`/`needs_review` sections).
- Rules:
  - **estimates**: Linear `estimationType` `notUsed→none`, `exponential`, `fibonacci`, `linear`, `tShirt→tshirt`. The `tshirt` mapping defaults to identity over the values seen, with status `needs_review` and the note "check XS–XL weights"; other scales are `detected`.
  - **cycles**: from settings; `detected`.
  - **workflow**: Linear state type `triage|backlog → backlog`, `unstarted → todo`, `completed → done`, `canceled → canceled`. `started` → `waiting` if the name matches `review|qa|test|block|wait|hold|deploy` (case-insensitive), else `active`. Section status is `needs_review` whenever any `started` state exists.
  - **work_types**: label name regexes `bug|defect|fix → defect`, `debt|refactor|chore|tech → debt`, `security|risk|compliance|vuln → risk`, `feature|story|enhancement → feature`. `needs_review` if no label matched.
  - **incidents**: labels matching `incident|outage|sev` → `linear_labels`; `needs_review` if none.
  - **repos**: owner/repo parsed from issue `pr_urls` over the backfill window, any repo with ≥5 linked PRs.
    - `deploy_source`: `deployments` if the repo has production deployments (`detected`); else `workflow` if a workflow name or file contains `deploy` (`needs_review`); else `releases` (`needs_review`).
    - `attribution`: `linked_linear_team` if the repo's PRs link to other teams' keys, else `whole_repo` (`detected`).
  - **people**: Linear assignees active in the window, matched to GitHub PR authors by email, then by normalized name. `team_start` = first activity date. Unmatched people get `github: null` and `needs_review`.

- [ ] **Step 1: Write the failing tests**

```python
@respx.mock
def test_detect_workflow_needs_review_and_waiting_by_name():
    cfg, todo = detect_team(*mocked_clients(respx), "ENG", NOW)
    assert cfg.workflow.states[state_id("In Review")] == "waiting" and cfg.workflow.states[state_id("In Progress")] == "active"
    assert cfg.workflow.review.status == "needs_review" and any("workflow" in t for t in todo)

@respx.mock
def test_detect_tshirt_needs_review():
    cfg, _ = detect_team(*mocked_clients(respx, estimation="tShirt"), "ENG", NOW)
    assert cfg.estimates.scale == "tshirt" and cfg.estimates.review.status == "needs_review"

@respx.mock
def test_detect_does_not_overwrite_confirmed(tmp_path):
    write_team_with_confirmed_workflow(tmp_path)
    CliRunner().invoke(app, ["detect", "--team-key", "ENG", "--write", str(tmp_path/"eng.yaml"), ...])
    assert load_team(tmp_path/"eng.yaml").workflow.review.status == "confirmed"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_detect.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: convention detection"`

---

### Task 17: Skills, plugin manifests, schedule, setup docs

**Files:**
- Create: `skills/em-setup/SKILL.md`, `skills/em-sync/SKILL.md`, `skills/em-metrics/SKILL.md`, `.claude-plugin/plugin.json`, `plugin.json`, `.codex-plugin/plugin.json`, `assets/icon.png`, `.agents/skills` (symlink → `../skills`), `schedules/sync.md`, `docs/setup.md`
- Test: `tests/test_skills.py`

**Interfaces:**
- Consumes: CLI commands from Tasks 15–16.
- Skill frontmatter: `name` and `description` (the description says when to trigger, e.g. "Use when the user asks about team delivery metrics, cycle time, velocity, DORA, estimates or forecasts").
- Skill bodies:
  - **em-setup**:
    1. Check `GITHUB_TOKEN` and `LINEAR_API_KEY`.
    2. Run `em data pull`, then `em detect --team-key <KEY> --write ...`.
    3. Walk the user through each `needs_review` item one at a time, showing what was detected and why.
    4. Run `em config set-status ... confirmed` for each item the user accepts, editing the YAML if they change it.
    5. Confirm people matches and start dates.
    6. Run `em run`, then `em data push`.
    7. Remind the user to commit config changes to `main`.
  - **em-sync**: run `em data pull && em run --json && em data push -m "..."`. Summarize sources' status, rows changed, new signals (rows whose `signals` are non-empty in the latest period) and composition-change proposals; offer `em baseline reset` for proposals.
  - **em-metrics**:
    1. Answer only from `em query ... --json` and `em query METRIC --describe --json`.
    2. Always state the definition, n, coverage, method version, and status (`low_n`, `insufficient_data`, `not_configured`, `provisional`).
    3. Never compute, round differently or extrapolate numbers.
    4. For forecasts, use `em forecast` and quote P50/P85/P95 together with the backtest calibration.
    5. Never compare raw points across teams.
    6. Never rank people.
- `.claude-plugin/plugin.json`: `{"name": "em-toolkit", "version": "0.1.0", "description": "...", "author": {"name": "Bryan Moreno"}}` (Claude Code discovers `skills/` by convention); check the field names against the Claude Code plugin docs at `https://code.claude.com/docs/en/plugins-reference.md` before committing.
- `plugin.json` at the repo root (portable Agent Plugins manifest; verified at https://developers.openai.com/plugins/build/plugins): `{"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json", "name": "em-toolkit", "version": "0.1.0", "description": "...", "author": {"name": "Bryan Moreno"}, "license": "UNLICENSED"}`. Portable packages discover skills from the root `skills/` directory, so there is no `skills` field.
- `.codex-plugin/plugin.json` (Codex compatibility manifest, which the current Codex scaffold still uses; verified at https://developers.openai.com/plugins/deploy/submission). It omits `$schema` and requires `name`, `version`, `description`, `author.name`, `"skills": "./skills/"` and an `interface` object: `displayName` (≤30 chars, "EM Toolkit"), `shortDescription` (≤30, "Team health metrics"), `longDescription`, `developerName` ("Bryan Moreno"), `category` ("Productivity"), `capabilities: []`, `composerIcon` and `logo` (relative paths to `assets/icon.png`, a 512×512 plain monogram PNG created in this task). Before committing, re-check the `interface` field list on that page; it was read through a summary.
- `.agents/skills -> ../skills` symlink for Codex repository-level skill discovery (documented at https://developers.openai.com/codex/skills).
- Local Codex install (for `docs/setup.md`): Codex documents installing and testing local plugins through a local marketplace (`.agents/plugins/marketplace.json` with `{"source": "local", "path": "./"}`) and the ChatGPT desktop app, or by enabling the plugin in `.codex/config.toml` with `[plugins."em-toolkit@local-repo"] enabled = true`. Document both; don't invent a CLI install command.
- `schedules/sync.md`: the prompt for the cloud scheduled task:
  1. `uv sync`
  2. `em data pull`
  3. `em run --json`
  4. `em data push -m "sync <ISO time>: <rows_changed> rows, status <status>"`
  5. If status is not `ok`, end the session summary with the failing sources.
  6. Do nothing else and modify no other files.
- `docs/setup.md`:
  1. Create the data repo in the employer org (private, Bryan only).
  2. Write `config/storage.yaml`.
  3. Create a GitHub token (fine-grained, read-only: contents, pull requests, deployments, actions, metadata; plus write on the data repo).
  4. Create a Linear read-only personal API key (Settings > Account > Security & Access; an admin may need to allow member keys).
  5. Set up the cloud environment: env vars `GITHUB_TOKEN` and `LINEAR_API_KEY`, and add `api.linear.app` to the network allowlist.
  6. Create the scheduled task: both repos selected, cron `CRON_TZ=<Bryan's tz>` with `7 8,10,12,14,16,18 * * 1-5`.
  7. Install the plugin locally for Claude Code and for Codex.
  8. Connect claude.ai connectors (needed from Project 2 on).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("name", ["em-setup", "em-sync", "em-metrics"])
def test_skill_frontmatter_and_no_agent_specific_tools(name):
    text = Path(f"skills/{name}/SKILL.md").read_text()
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", text)

def test_codex_path_points_at_skills():
    assert Path(".agents/skills").resolve() == Path("skills").resolve()

def test_codex_manifests_have_required_fields():
    root = json.loads(Path("plugin.json").read_text()); compat = json.loads(Path(".codex-plugin/plugin.json").read_text())
    assert root["$schema"].startswith("https://agent-plugins.org/schemas/") and "skills" not in root
    assert compat["skills"] == "./skills/" and "$schema" not in compat
    for k in ["displayName", "shortDescription", "longDescription", "developerName", "category", "capabilities", "composerIcon", "logo"]:
        assert k in compat["interface"]
    assert len(compat["interface"]["displayName"]) <= 30 and len(compat["interface"]["shortDescription"]) <= 30

def test_metrics_skill_forbids_self_computation():
    t = Path("skills/em-metrics/SKILL.md").read_text().lower()
    assert "never compute" in t and "rank" in t
```

- [ ] **Step 2: Run** `uv run pytest tests/test_skills.py -v` — Expected: FAIL.
- [ ] **Step 3: Write** the skills, manifests, symlink, schedule prompt and setup doc.
- [ ] **Step 4: Run** `uv run pytest -v` — Expected: full suite PASS. Then run `claude plugin validate .` if that command exists in the installed Claude Code; otherwise check that `.claude-plugin/plugin.json` is valid JSON with the documented fields.
- [ ] **Step 5: Commit** `git commit -am "feat: skills, plugin manifests, schedule prompt, setup docs"`
