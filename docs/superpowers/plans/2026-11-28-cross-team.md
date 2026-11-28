# Cross-team Comparison Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build Project 6. It compares Bryan's team with the company range across the comparison-safe metrics, without naming any other team. It produces a shared VP page that stays current and a private learning view. All of it is off until Bryan records approval.

**Architecture:**
- A new `em.compare` package covers config and the approval gate, a minimised read-only sync of comparison teams into `<data>/compare/<key>/`, per-team metric values, ranges and positions, the learning view, and the VP page.
- Each comparison team's numbers come from the existing Project 1 compute engine, run on that team's own store and detected config.
- `cli.py` only gets the `add_typer` line.

**Tech Stack:** Python 3.13 with uv, pydantic v2 (`ConfigModel`, extra=forbid), typer, pytest and respx. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-11-28-cross-team-design.md` (binding). It builds on Projects 1–5.

## Global Constraints

**Naming and the approval gate**
- No output ever names, ranks or lists another team. No output shows another team's value, minimum or maximum. Comparison teams appear only as neutral keys (`t1`, `t2`, …), and optional labels live only in `compare.yaml`.
- Comparison is off until `em compare enable --approved-on DATE --note TEXT`. A model validator rejects `enabled: true` unless both are set.
  - While off: `sync`, `snapshot` and `report` return `status: "disabled"` with the reason "Cross-team comparison is off until access and approval are confirmed", and nothing is synced.
  - The VP page shows only our team's values. The learning view is hidden.

**Ranges and display**
- Range: P25–P75 plus the median of the comparison teams' values, over `window_weeks` (12), with at least `min_teams` (5) teams. Our team is excluded from its own range.
- Below `min_teams`, the status is `not_enough_teams` and the text is "fewer than 5 teams to compare".
- Displayed company values are rounded to 2 significant figures. Our own value is shown unrounded.

**Metrics and eligibility**
- Compared metrics, all existing catalogue ids:
  - `team.throughput_per_engineer`, using comparison headcount for other teams
  - `flow.cycle_time`
  - `dora.deploy_frequency`, `dora.change_failure_rate`, `dora.recovery_time`
  - `commitment.say_do`, `velocity.cv`
  - `estimation.signal_strength`
  - `pr.time_to_first_review`, `pr.time_to_merge`
- Directions come from `config/health.yaml`. For metrics not listed there:
  - `estimation.signal_strength` is higher-is-better;
  - `dora.deploy_frequency` follows its health direction.
- A team is excluded from a metric's range when that metric depends on a team-config section still marked `needs_review`, or on cycles, estimates, a confirmed incident label, or Linear that it lacks.
  - In shared repos, PR and DORA metrics count only through Linear-key attribution. GitHub-only teams in shared repos are excluded from those metrics.
  - Repo-level DORA values never enter a team range.
- Comparison headcount per week is the larger of the distinct Linear completers in that team and the distinct authors of PRs attributed to that team, smoothed over 4 weeks. Reviewers are not counted.

**Storage and output**
- The comparison stores keep only what these metrics need. Never titles, bodies, comments, names or emails. People appear only as opaque ids.
- The VP page excludes all of the following:
  - per-person data;
  - Project 5 signals, evidence and packets;
  - health-check ratings;
  - `wellbeing.after_hours_share`;
  - follow-through item text;
  - any other team's identity.
- Learning-view text comes only from code templates in `em.compare.practices`. The VP footer is exactly: "Company range = middle half of N teams measured the same way. Teams are not named."
- Nothing writes to Linear or Notion. The sync never sends messages.

**Tests**
- Use synthetic fixtures only: team EXA, Europe/Berlin. Add new fixtures in `tests/fixtures/comparefix.py`. `synth.py` is pinned.

## Review Focus

1. **A comparison team with thin data in the window.** A team with fewer than 6 of 12 weeks with data for a metric is excluded from that metric's range, and doesn't count toward `min_teams` (Task 3).
2. **Our own team can't be measured the same way for a metric** (no cycles, unconfirmed section). Our value shows with the position `not_comparable` and the text "not measured the same way" (Task 4).
3. **Comparison turned off after being on.** Stored data stays. Every output returns to the disabled state, and the VP page drops the ranges on its next build (Tasks 1 and 6).
4. **A team removed.** `em compare remove-team KEY` deletes `<data>/compare/<KEY>/` and its config entry, and the next snapshot excludes it (Task 1).
5. **Ties and identical values.** With all teams equal, P25 = P75. A value equal to the bound is `within`, never `better` or `worse` (Task 4).

---

### Task 1: Compare config, approval gate and CLI scaffold

**Files:**
- Create: `src/em/compare/__init__.py`, `src/em/compare/config.py`, `src/em/compare/cli.py` (`compare_app`).
- Modify: `src/em/cli.py` (one `add_typer(compare_app, name="compare")` and its import).
- Test: `tests/test_compare_config.py`.

**Interfaces:**
- `CompareTeam(ConfigModel)`:
  - `key: str`, matching `^t\d+$`
  - `label: str | None = None`
  - `linear_team_id: str | None = None`
  - `repos: list[str] = []`
  - `shared_repos: list[str] = []`, a subset of `repos` that the team doesn't own alone
  - `confirmed: list[str] = []`, the team-config sections Bryan confirmed
- `VpPage(ConfigModel)`: `artifact_url: str | None = None`, `republish: Literal["auto","manual"] = "auto"`, `focus: list[str] = []` (each line at most 200 chars).
- `CompareConfig(ConfigModel)`:
  - `enabled: bool = False`, `approved_on: date | None = None`, `approval_note: str | None = None`
  - `min_teams: int = Field(5, ge=2)`, `window_weeks: int = Field(12, ge=4)`, `min_weeks_with_data: int = 6`
  - `teams: list[CompareTeam] = []`, with unique keys
  - `vp_page: VpPage = VpPage()`
  - A model validator gates `enabled` on `approved_on` and a non-blank `approval_note`.
- Functions: `compare_path`, `writable_compare_path(data_dir)`, `load_compare(config_dir, data_dir)` and `save_compare(cfg, path)`. Mirror `em.people.config`, including catching `yaml.YAMLError`.
- `compare_store(data_dir, key) -> JsonlStore` returns `JsonlStore(<data>/compare/<key>)`.
- `team_config_path(data_dir, key) -> Path` returns `<data>/compare/<key>/team.yaml`.
- CLI:
  - `em compare enable --approved-on D --note T`
  - `em compare disable`, which keeps the approval
  - `em compare add-team --linear-team ID --repo owner/repo [--repo …] [--shared-repo owner/repo …] [--label L]`
    - It assigns the next free `tN`.
    - It runs `em.detect.detect_team` for Linear teams, using the team key from Linear and `GITHUB_TOKEN`/`LINEAR_API_KEY` like `em detect`.
    - It saves the detected `TeamConfig` with `people=[]` to `team_config_path`.
    - It prints the sections marked `needs_review`.
  - `em compare confirm KEY SECTION`
  - `em compare remove-team KEY`, which deletes the store dir
  - `em compare set-focus "line" [--clear]`
  - `em compare set-url URL`
  - `em compare set-republish auto|manual`
  - `em compare show-config [--json]`

  Setters load, merge and save. Errors exit 1 with no traceback.

- [ ] **Step 1: Write the failing tests:**
  - `test_defaults_disabled`
  - `test_enable_requires_date_and_note_every_path`: CLI `set`-style edits and a hand-edited file are both rejected.
  - `test_add_team_assigns_neutral_key_and_saves_detected_config`: monkeypatch `detect_team` to return a synthetic `TeamConfig` with `deploys` marked `needs_review`. Expect key `t1`, the file written, and output that names `needs_review`.
  - `test_remove_team_deletes_store`
  - `test_labels_never_in_show_config_json_outputs_except_config`: labels appear only in `show-config`, Bryan's own view.
  - `test_writes_only_to_data_repo`
- [ ] **Step 2: Run** `uv run pytest tests/test_compare_config.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** The tests PASS. Then run the full suite (baseline 870).
- [ ] **Step 5: Commit:** `feat: cross-team config and approval gate`

---

### Task 2: Minimised comparison sync

**Files:**
- Create: `src/em/compare/sync.py`.
- Modify:
  - `src/em/pipeline.py`. Give `sync_explicit` an optional `deploys: bool = False` that also syncs deploys for the repos, using each repo's `deploy_source` from a passed `repo_configs: list[RepoConfig] | None`.
  - `src/em/compare/cli.py` (`em compare sync`).
- Test: `tests/test_compare_sync.py`.

**Interfaces:**
- `compare_keep(team: CompareTeam) -> Callable[[Record], Record | None]` decides what is kept:
  - **Issue:** id, key, team_id, estimate, cycle_id, labels (names only), relations, state_id, created/started/completed/canceled/updated times and assignee_id (opaque). `title` and `pr_urls` are emptied.
  - **IssueEvent:** kind, from/to and at, but no `actor_id`.
  - **Cycle, State, TeamSettings:** kept as they are.
  - **PullRequest:** repo, number, author, created/merged times, merge_commit_sha, first_commit_at, linear_keys, reverts_shas, reverts_pr, head_ref and updated_at. Title, body, labels and files are emptied.
    - For repos in `shared_repos`, a PR is kept only if `linear_keys` is non-empty.
  - **PrReview:** kept.
  - **Deploy:** kept.
  - **Dropped:** comments, users, projects and milestones.
- `compare_sync(config_dir, data_dir, now, linear, github) -> dict[str, dict]` gives per-team-key results.
  - It raises `CompareDisabled` when off.
  - It reads `team_config_path` for each team's repo configs.
- CLI: `em compare sync`. When disabled it prints the reason and exits 0.

- [ ] **Step 1: Write the failing tests:**
  - `test_disabled_syncs_nothing`: no `<data>/compare` dir is created.
  - `test_keep_drops_names_titles_bodies_comments`: plant canaries and check the stored JSONL.
  - `test_shared_repo_keeps_only_linked_prs`
  - `test_deploys_synced_when_configured`: use respx.
  - `test_team_store_untouched`
- [ ] **Step 2: Run** `uv run pytest tests/test_compare_sync.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** The tests PASS. Then run the full suite.
- [ ] **Step 5: Commit:** `feat: minimised comparison sync`

---

### Task 3: Per-team metric values and eligibility

**Files:**
- Create: `src/em/compare/values.py` and `tests/fixtures/comparefix.py`.
- Test: `tests/test_compare_values.py`.

**Interfaces:**
- `COMPARED: tuple[str, ...]` lists the 10 metric ids from the Global Constraints, in display order, grouped by area:

  | Area | Metrics |
  |---|---|
  | Delivery | `team.throughput_per_engineer`, `flow.cycle_time` |
  | Reliability | `dora.deploy_frequency`, `dora.change_failure_rate`, `dora.recovery_time` |
  | Planning | `commitment.say_do`, `velocity.cv` |
  | Estimation | `estimation.signal_strength` |
  | Developer experience | `pr.time_to_first_review`, `pr.time_to_merge` |

- `REQUIRES: dict[str, set[str]]` maps each metric to the sections and capabilities it needs:
  - `linear`, `cycles`, `estimates`, `incident_label`, `deploy_source`, `github`
  - plus the team-config section names, so that `needs_review` on any of them excludes the team.
- `TeamValue` is a dataclass:
  - `metric`
  - `value: float | None`
  - `weeks_with_data: int`
  - `eligible: bool`
  - `reason: str | None`. For example "no cycles", "deploy source not confirmed", "Linear not readable", "not enough weeks".
- `comparison_headcount(ctx, weeks) -> list[float]`. Per week, the larger of the distinct Linear completers in the team and the distinct authors of attributed PRs. Smoothed with a 4-week trailing mean.
- `team_values(ctx, team_cfg: TeamConfig, confirmed: set[str], has_linear: bool, window_weeks, min_weeks_with_data, headcount: list[float] | None = None) -> list[TeamValue]`.
  - It runs `em.compute.compute_team(ctx)` and reads each compared metric's rows in the last `window_weeks` closed periods.
  - The value is the median of the non-null period values. With fewer than `min_weeks_with_data` periods it isn't eligible.
  - For `team.throughput_per_engineer`, when `headcount` is given, the value is recomputed as weekly `flow.throughput` divided by headcount.
  - Repo-scope DORA rows are ignored; only team-scope rows count.
- `our_values(ctx, team_cfg, window_weeks, min_weeks_with_data) -> list[TeamValue]` uses the team's real config and no headcount override.
- `tests/fixtures/comparefix.py` provides `compare_world(n_teams, now, variants: dict) -> tuple[...]`. It builds our EXA store and `n_teams` comparison stores with controllable per-team values, missing cycles and so on.

- [ ] **Step 1: Write the failing tests:**
  - `test_headcount_max_of_linear_and_github_no_reviewers`
  - `test_needs_review_section_excludes_team`
  - `test_no_cycles_excludes_say_do_and_cv`
  - `test_github_only_team_only_pr_metrics`: Linear isn't readable, and shared repos give no PR or DORA metrics.
  - `test_incident_label_required_for_cfr_and_recovery`
  - `test_thin_data_not_eligible`: 5 of 12 weeks makes the team ineligible.
  - `test_window_median_value`
- [ ] **Step 2: Run** `uv run pytest tests/test_compare_values.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** The tests PASS. Then run the full suite.
- [ ] **Step 5: Commit:** `feat: per-team comparison values and eligibility`

---

### Task 4: Ranges, positions, trends and rounding

**Files:**
- Create: `src/em/compare/ranges.py`.
- Test: `tests/test_compare_ranges.py`.

**Interfaces:**
- `round2(x: float) -> float` rounds to 2 significant figures, for example `3.149 → 3.1` and `0.04567 → 0.046`.
- `MetricComparison` is a dataclass:
  - `metric`, `area`, `direction`
  - `ours: float | None`
  - `status: Literal["ok","not_enough_teams","not_comparable","no_data"]`
  - `p25`, `median`, `p75`: rounded
  - `n_teams: int | None`, set only when ok
  - `position: Literal["within","better","worse"] | None`
  - `our_trend` and `company_trend`, each `Literal["up","down","flat"] | None`
  - `text: str`
- `compare_metric(metric, ours: TeamValue, others: list[TeamValue], direction, min_teams, our_weekly: list[float|None], company_weekly_median: list[float|None]) -> MetricComparison`.
  - Only eligible others count.
  - Fewer than `min_teams` gives `not_enough_teams` with the text "fewer than 5 teams to compare".
  - Ours ineligible gives `not_comparable` with the text "not measured the same way".
  - P25, median and P75 use `em.stats.summary` percentiles, computed on the unrounded values and rounded for output.
  - Position: a value inside or on the bounds is `within`. Outside, `better` or `worse` follows the direction.
  - Trend: compare the mean of the last 4 weeks with the 4 before. `flat` when the change is within ±10%.
- `gap_size(c) -> float` gives the distance outside the range, divided by `max(p75 - p25, abs(median)*0.1, 1e-9)`. It is 0 when the position is `within` or `better`.

- [ ] **Step 1: Write the failing tests:**
  - `test_range_excludes_our_team`
  - `test_min_teams_gate`
  - `test_position_direction_and_bounds_inclusive`
  - `test_all_equal_values_within`
  - `test_not_comparable_when_ours_ineligible`
  - `test_round2`
  - `test_trends_flat_band`
  - `test_no_individual_team_value_in_output`: plant distinct values and assert that no unrounded other-team value appears in `asdict(c)`.
- [ ] **Step 2: Run** `uv run pytest tests/test_compare_ranges.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** The tests PASS. Then run the full suite.
- [ ] **Step 5: Commit:** `feat: comparison ranges and positions`

---

### Task 5: Snapshot, report and the learning view

**Files:**
- Create: `src/em/compare/report.py` and `src/em/compare/practices.py`.
- Modify:
  - `src/em/compare/cli.py` (`em compare snapshot`, `em compare report`).
  - `src/em/health/page.py`. Add an optional learning section built from `em compare report` data. It is hidden when that data is disabled or missing. The existing dashboard snapshot must stay byte-identical when there's no comparison data.
- Test: `tests/test_compare_report.py` and `tests/test_health_page.py` (extend).

**Interfaces:**
- `CompareSnapshot(Record)`:
  - `SOURCE="em"`, `ENTITY="compare_snapshots"`, `PARTITION_FIELD="day"`, id `{team}:{day}`.
  - Fields: `team`, `day`, `comparisons: list[dict]` (asdict of `MetricComparison`) and `window_weeks`.
  - It is stored in the team store. It holds only rounded company values.
- `build_report(store, data_dir, config_dir, team, now, holidays) -> dict` returns `{status, team, data_as_of, window_weeks, areas: [{area, metrics: [...]}], gaps: [...], diverging: [...]}`, with sorted keys.
  - When disabled it returns `{status: "disabled", reason, team, ours: [...]}`, with our values only.
- `PRACTICES: dict[str, tuple[str, str]]` maps each metric to `(why it matters, practice pointer)`. The text is factual and non-judgemental. For example, `pr.time_to_first_review` maps to ("Long review waits stall work in progress.", "Teams in the top quarter usually agree a review rota or a same-day review norm.").
- `gaps(comparisons) -> list[dict]` returns up to 5 `worse` metrics, sorted by `gap_size` descending. Each is `{metric, ours, range, top_quarter, why, practice}`. `top_quarter` is P25 for lower-better metrics and P75 for higher-better ones, both rounded.
- `diverging(comparisons) -> list[dict]` lists metrics where our trend is worse while the company trend is `flat` or better.
- CLI:
  - `em compare snapshot [--now]` writes the day's snapshot, and a same-day rerun replaces it.
  - `em compare report [--json] [--now]`.

- [ ] **Step 1: Write the failing tests:**
  - `test_report_disabled_shows_ours_only`
  - `test_gaps_top_five_by_size_with_templates`
  - `test_diverging_trends`
  - `test_snapshot_idempotent_same_day`
  - `test_report_has_no_team_keys_labels_or_values`: plant `t1`–`t6` labels, repo names and values.
  - `test_dashboard_learning_section_only_when_enabled`
  - `test_dashboard_snapshot_unchanged_without_compare`
- [ ] **Step 2: Run** `uv run pytest tests/test_compare_report.py tests/test_health_page.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** The tests PASS. Then run the full suite.
- [ ] **Step 5: Commit:** `feat: comparison report and learning view`

---

### Task 6: The VP page

**Files:**
- Create: `src/em/compare/vp_page.py`.
- Modify: `src/em/compare/cli.py` (`em compare build-vp`).
- Test: `tests/test_compare_vp_page.py` and `tests/fixtures/compare/expected_vp.html`.

**Interfaces:**
- `build_vp_model(store, data_dir, config_dir, team, now) -> dict` comes from `build_report` and the staleness check (`em.health.stale.staleness`, `stale_after`, with slots from `load_health`).
- `render_vp_html(model) -> str` produces a self-contained page with escaped text and the Project 3 stale banner plus inline script. It contains:
  - a header: team name, "data as of", window weeks;
  - per area, a row per metric: our value with its unit, the company range "p25–p75", `n_teams`, the position word (Within range / Better than most / Needs attention) and our trend arrow;
  - the "What we're working on" box, only when `vp_page.focus` is non-empty;
  - the footer, exactly: "Company range = middle half of N teams measured the same way. Teams are not named." N is the largest `n_teams` shown;
  - when disabled: our values only, with a note "Company comparison not enabled".
- CLI: `em compare build-vp --out FILE [--json] [--now]`.

- [ ] **Step 1: Write the failing tests:**
  - `test_vp_snapshot`: byte-identical. Check it by hand first.
  - `test_vp_self_contained_and_escaped`
  - `test_vp_excludes_forbidden`: plant a health-check rating, an after-hours row, Project 5 evidence, signals, a person name, team labels and repo names. None appear.
  - `test_vp_disabled_ours_only`
  - `test_vp_focus_box_optional`
  - `test_vp_footer_exact`
- [ ] **Step 2: Run** `uv run pytest tests/test_compare_vp_page.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** The tests PASS. Then run the full suite.
- [ ] **Step 5: Commit:** `feat: VP comparison page`

---

### Task 7: Skills, schedule and docs

**Files:**
- Create: `skills/em-compare-setup/SKILL.md`, `skills/em-compare/SKILL.md`, `docs/compare.md`.
- Modify: `schedules/sync.md`, `docs/setup.md` (Project 6 section) and `tests/test_skills.py`.

**Interfaces:**
- `em-compare-setup`:
  - explain the approval step (HR, works council), then run `em compare enable` only when Bryan confirms;
  - add teams (`em compare add-team`), mark shared repos, and confirm sections Bryan knows (`em compare confirm`);
  - run `em compare sync` once;
  - build the VP page to a temp file outside both repos, publish it as a private artifact with no runtime capabilities, and run `em compare set-url`;
  - tell Bryan that he shares the link with the VP himself;
  - run `em data push`.
- `em-compare`:
  - answers questions only from `uv run em compare report --json`;
  - never names, ranks or lists teams, and never computes;
  - quotes the positions, ranges and n exactly.
- `schedules/sync.md`: after the person steps, when comparison is enabled, run `em compare sync`, then `em compare snapshot`, then `em compare build-vp` into a temp file, then a guarded republish.
  - A failed or empty build skips the republish.
  - A null URL or manual mode skips it with a note.
  - When comparison is disabled, still build and republish the VP page, which then shows ours only, as long as a URL is set.
  - Delete temp files.
  - The sync never sends anything and never writes to Notion or Linear.
- `docs/compare.md` covers:
  - what "company range" means;
  - eligibility rules;
  - why teams are never named;
  - rounding;
  - headcount;
  - the approval gate.

- [ ] **Step 1: Write the failing tests** (extend `tests/test_skills.py`):
  - frontmatter and tool-name lint for both skills;
  - command existence;
  - `test_compare_skill_never_names_teams` (contains "never name" and "uv run em compare report --json");
  - `test_sync_compare_steps_order_and_limits`;
  - `test_setup_requires_approval_before_enable`.
- [ ] **Step 2: Run** `uv run pytest tests/test_skills.py -v`. Expected: FAIL.
- [ ] **Step 3: Write.**
- [ ] **Step 4: Run.** The tests PASS. Then run the full suite and `claude plugin validate .`.
- [ ] **Step 5: Commit:** `feat: comparison skills, schedule and docs`
