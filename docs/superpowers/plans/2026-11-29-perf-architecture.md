# Performance and architecture pass: implementation plan

**Goal:** Do every item from the 2026-11-29 performance and architecture review. Behaviour stays the same: no command, option, output, stored file or published page changes, except where a task says so.

**Base:** `origin/main` 77c77da (Projects 1–6 merged). Branch `refactor/perf-architecture`, worktree `.claude/worktrees/perf`. Baseline: 1071 passed, about 105 s.

## Global constraints (bind every task)

- **No behaviour change.** The following must all stay identical:
  - CLI command paths, options, exit codes and output text;
  - the YAML config keys on disk;
  - the JSONL record shapes;
  - the dashboard golden (`tests/fixtures/health/expected.html`);
  - the VP golden (`tests/fixtures/compare/expected_vp.html`);
  - every number a metric produces.
- **Tests:**
  - Existing tests may only be edited to follow a moved import or monkeypatch target. Never weaken an assertion.
  - Privacy tests and canaries keep their strength.
  - Every task ends with `uv run pytest -q` green, plus `claude plugin validate .` if it touches skills or schedules.
- **CLI surface guard.** Task 3 adds `tests/test_cli_surface.py`. It pins every command path and its option names, collected from the typer app. Later tasks must keep it green without regenerating it.
- **Moves are moves.** Moved code is not rewritten in the same task. No compatibility shims or re-exports: update every importer, including tests.
- **Privacy rules from Projects 1–6 still hold:**
  - per-person data never reaches team-level or shareable outputs;
  - other teams are never named;
  - the scheduled run's context never sees labels (`em compare status` only).
- **Repo conventions:**
  - use `uv run`;
  - `ConfigModel` is `extra=forbid`;
  - commands write only through `writable_*` data-repo paths;
  - commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`;
  - signing is off repo-locally (Bryan set this). Never touch the signing config.

## Tasks

### Task 1: Hot paths (vectorised Spearman bootstrap, C YAML loader)

**Files:**
- Modify: `src/em/stats/spearman.py`.
- Create: `src/em/yamlio.py`.
- Modify: every `yaml.safe_load` site in `src/em`: `config.py`, `ceremonies/config.py`, `plan/config.py`, `people/config.py`, `health/config.py`, `compare/config.py`, `people/cli.py`, `stats/bands.py`.
- Test: `tests/test_spearman.py` (extend) and `tests/test_yamlio.py`.

**Interfaces:**
- `spearman_ci(x, y, resamples, seed)` keeps its signature and returns bit-identical results.
  - Draw `idx = rng.integers(0, n, size=(resamples, n))` once, in the same order as the old per-resample draws.
  - Turn values into codes with `np.unique(..., return_inverse=True)`.
  - Compute average ranks per row with `np.bincount` over `codes + row*m`, then cumsum.
  - Drop rows where x or y is constant (the old `_rho` returned None for those) and rows with a zero denominator.
  - Take the percentile as before.
  - `spearman` and `_rho` are unchanged.
- `em.yamlio.safe_load(text_or_stream)` uses `yaml.CSafeLoader` when `yaml.__with_libyaml__`, otherwise `yaml.SafeLoader`. Every `yaml.safe_load` in `src/em` uses it.
  - Dumping is unchanged.
  - Keep existing `except yaml.YAMLError` handling working: the C loader raises the same classes.

**Steps:**
- [ ] **Step 1: write failing tests.**
  - `test_ci_matches_reference_implementation`: copy the current loop implementation into the test as `_reference_spearman_ci`. Over 300 random (x, y) cases, with ties, constant runs and n from 3 to 150, assert exact equality, None included.
  - `test_ci_is_fast`: 300 pairs and 2000 resamples finish in under 0.15 s.
  - `test_safe_load_uses_c_loader_when_available`.
  - `test_safe_load_same_result_as_pyyaml` on every YAML file under `config/`.
- [ ] **Step 2:** run them and see them fail.
- [ ] **Step 3:** implement.
- [ ] **Step 4:** run the full suite and report the before and after duration.
- [ ] **Step 5:** commit `perf: vectorised Spearman bootstrap and C YAML loader`.

### Task 2: Shared helpers in neutral modules

This task fixes dependencies that point the wrong way.

**Files:**
- Create: `src/em/cliutil.py`.
- Create: `src/em/calendar.py`, moved from `src/em/ceremonies/workdays.py`.
- Move `TimeOffCoverage` from `src/em/people/availability.py` into `src/em/model.py`.
- Create: `src/em/render.py` for the shared HTML helpers.
- Update every importer.

**Interfaces:**
- `em.cliutil` holds, under public names:
  - from `em/cli.py`: `ConfigOpt`, `DataOpt`, `JsonOpt`, `fail` (was `_fail`), `emit` (was `_emit`), `tokens` (was `_tokens`), `one_team` (was `_one_team`), `team_files` (was `_team_files`);
  - from `plan/capacity_cli.py`: `NowOpt`, `TeamOpt`, `now_or` (was `_now`), `pick_team` (was `_team`).

  Find and include the other private helpers that more than one CLI module uses. `em.compare`, `em.plan` and `em.people` must no longer import `em.cli` or `em.plan.capacity_cli` for helpers.
- `em.calendar` holds everything in `ceremonies/workdays.py`, under the same public names. Delete `ceremonies/workdays.py`.
- `em.model.TimeOffCoverage` is the record class, with an unchanged `SOURCE`, `ENTITY` and fields, so stored files keep their path. `people/availability.py` keeps only its logic and imports the record.
- `em.render` holds, under public names:
  - from `health/page.py`: `CSS`, `STALE_SCRIPT`, `escape` (was `_e`), `stamp` (was `_stamp`), `format_value` (was `_value`), `sparkline`;
  - from `em.stats.summary`: `percentile` exists, so replace every importer of `_pct` with it. Remove `_pct`'s cross-module users (keep `_pct` private).

  `health/page.py`, `plan/page.py` and `compare/vp_page.py` import from `em.render`.
- Fix the other cross-package private imports found in the review:
  - `pipeline` → `sources.github._ts`;
  - `detect` → `sources.linear._parse_settings` and `_fetch_team`;
  - `plan` → `metrics.forecast._closed_weeks`;
  - `people.slipping` → `people.stuck._find`.

  Make each a public function in its home module, or move it. Within one package, private use is fine.

**Steps:**
- [ ] **Step 1:** write `tests/test_imports.py`. It parses `src/em` with `ast` and fails on:
  - any `from em.X import _name` where X is a different package from the importer's;
  - any import of `em.cli` from inside `src/em`;
  - any import of `em.ceremonies.workdays`.

  Run it and see it fail.
- [ ] **Step 2:** do the moves, updating every importer and test monkeypatch target.
- [ ] **Step 3:** run the full suite and the import test. Both goldens must be unchanged.
- [ ] **Step 4:** commit `refactor: shared CLI, calendar and render helpers in neutral modules`.

### Task 3: Split `src/em/cli.py` into package CLIs

**Files:**
- Create:
  - `src/em/ceremonies/cli.py`: the `ceremonies`, `meetings` and `nudges` apps;
  - `src/em/health/cli.py`: the `dashboard` app;
  - `src/em/datarepo_cli.py` or `src/em/data_cli.py`: the `data` app;
  - `src/em/metrics/cli.py` or `src/em/forecast_cli.py`: `forecast`, `ramp` and `baseline`;
  - `src/em/people/facts_cli.py`, or fold `person facts` into `src/em/people/cli.py`.

  Pick names that match the existing package-CLI pattern.
- Modify: `src/em/cli.py`. It keeps the root `app`, the top-level `sync`, `compute`, `run`, `query`, `detect` and `config` commands, and the `add_typer` lines. Target: under 300 lines.
- Test: `tests/test_cli_surface.py`.

**Steps:**
- [ ] **Step 1:** before moving anything, write `tests/test_cli_surface.py`.
  - Walk the typer app (`typer.main.get_command(app)`) recursively.
  - Collect every command path, its params (name, opts and required) and its help first line.
  - Compare against a pinned JSON in `tests/fixtures/cli_surface.json`, generated now from the unchanged code.
  - Commit the fixture in this task.
- [ ] **Step 2:** move the command groups. Imports inside command bodies may stay lazy where they already are.
- [ ] **Step 3:** run the full suite. `test_cli_surface` stays green without regenerating the fixture.
- [ ] **Step 4:** commit `refactor: split the root CLI into package CLIs`.

### Task 4: Shared published-page settings and a shared approval gate

**Files:**
- Create: `src/em/publish.py` and `src/em/approval.py`.
- Modify:
  - `health/config.py` (`DashboardConfig`);
  - `plan/config.py` (`PlanningConfig`);
  - `compare/config.py` (`VpPage`, `CompareConfig`, `is_approved`);
  - `people/config.py` (`PeersConfig`);
  - the `set-url`, `set-republish` and status-showing commands in the dashboard, plan and compare CLIs;
  - the peers enable path.
- Test: `tests/test_publish.py` and `tests/test_approval.py`.

**Interfaces:**
- `em.publish.PublishSettings(ConfigModel)` has `artifact_url: str | None = None` and `republish: Literal["auto","manual"] = "auto"`.
  - `DashboardConfig`, `PlanningConfig` and `VpPage` inherit it, with the same YAML keys and positions.
- `em.publish.add_publish_commands(app, *, load, save, label)` registers `set-url` and `set-republish`.
  - Command names, help text, the validation message ("mode must be auto or manual") and output (`artifact_url: …`, `republish: …`) stay exactly as now.
  - `load` and `save` are the feature's config callables, plus how to reach the publish settings, e.g. the compare `vp_page` sub-model.
  - The dashboard, plan and compare CLIs use it. `test_cli_surface` must stay green.
- `em.approval.ApprovalGate(ConfigModel)` has `enabled`, `approved_on` and `approval_note`, plus the "cannot be enabled without approved_on and a non-blank approval_note" model validator.
  - The error text must keep naming the feature ("compare …" / "peers …"), via a class attribute `GATE_NAME`.
  - `is_approved(gate) -> bool` covers both features. `PeersConfig` and `CompareConfig` inherit it.
  - Every current approval check uses `is_approved`.

**Steps:**
- [ ] **Step 1:** write failing tests:
  - both config YAML shapes round-trip unchanged (load a fixture and dump it, keys equal);
  - the approval errors are unchanged;
  - `is_approved` gives the same result as the old checks over a truth table;
  - the publish commands give the same output for each feature.
- [ ] **Step 2:** implement.
- [ ] **Step 3:** run the full suite.
- [ ] **Step 4:** commit `refactor: shared publish settings and approval gate`.

### Task 5: Strict public models for shareable outputs, with one generic leak test

Shareable outputs are what leaves Bryan's hands:
- the VP page (`em compare build-vp`, model and HTML);
- the stakeholder-update facts (`em plan report --json`, which `em-plan-update` drafts from).

The dashboard and the planning page are private and stay as they are.

**Files:**
- Create: `src/em/public.py`.
- Modify: `compare/vp_page.py` and the `plan report` builder (find it in `plan/`).
- Test: `tests/test_public_outputs.py`.

**Interfaces:**
- `em.public.PublicModel(BaseModel)`: `model_config = ConfigDict(extra="forbid", frozen=True)`.
  - Every field is a primitive, a `datetime` or `date`, a `Literal`, or another `PublicModel`. No `dict[str, Any]`, no `Any`.
  - `assert_public(model_cls)` checks this recursively at import or test time.
- The VP model becomes `VpModel(PublicModel)` with nested `VpArea` and `VpMetric`.
  - The current `build_vp_model` dict is built from it via `model_dump(mode="json")`, so the dict keys, `--json` output and golden HTML don't change.
  - The existing exact-key-set tests stay.
- The `plan report` payload becomes `PlanReport(PublicModel)`, with nested models. `--json` output is byte-identical (key order, `sort_keys` and indent as now).
- `SHAREABLE: dict[str, Callable]` in `em.public` registers both builders.
- `tests/test_public_outputs.py` runs every registered builder:
  - on a fixture with canaries planted in every per-person store (people, evidence, signals, levels, time-off coverage);
  - on the health-check ratings, the after-hours rows and the compare labels and repos.

  It asserts that no canary appears in the serialised output, and that `assert_public` holds. A new shareable output added to `SHAREABLE` gets the test for free.

**Steps:**
- [ ] **Step 1:** write the failing generic test plus the `assert_public` tests.
- [ ] **Step 2:** implement.
- [ ] **Step 3:** run the full suite, the VP golden and the plan report `--json` byte comparison against the pre-change output (capture it before you edit).
- [ ] **Step 4:** commit `refactor: strict public models for shareable outputs`.

### Task 6: Compute the comparison once per sync

**Files:**
- Modify: `compare/report.py`, the `compare/cli.py` `snapshot`, `report` and `build-vp` commands, and the dashboard learning hook.
- Test: `tests/test_compare_report.py` (extend).

**Behaviour:**
- `CompareSnapshot` additionally stores, all already label-free and in the report:
  - `excluded_teams`;
  - `company_data_as_of`;
  - `data_as_of`;
  - the `gaps` and `diverging` lists, or whatever `build_report` needs to rebuild its full output from the snapshot alone.

  It still stores only rounded company values.
- `build_report` gains `reuse: bool = True`. When a `CompareSnapshot` exists for today (team-local day, as written by `compare snapshot`), it returns the report rebuilt from it without computing any team. Otherwise it computes as now.
  - `compare snapshot` always computes fresh (`reuse=False`) and writes.
  - `compare report`, `build-vp` and the dashboard learning view reuse.
- `em compare report --fresh` forces recomputation. This is the one CLI addition: update `tests/fixtures/cli_surface.json` for exactly this option, and say so in the commit.
- The output of report, build-vp and the dashboard is identical whether rebuilt from the snapshot or computed. Test both paths on the same world.
- Docs: `docs/compare.md` gets one paragraph on reuse.

**Steps:**
- [ ] **Step 1:** write failing tests:
  - reuse makes zero `compute_team` calls (spy);
  - reuse gives output equal to fresh;
  - yesterday's snapshot is not reused;
  - disabled is unchanged;
  - `--fresh` recomputes.
- [ ] **Step 2:** implement.
- [ ] **Step 3:** run the full suite. Time `compare report` on `compare_world(6)` with reuse and fresh, and report both.
- [ ] **Step 4:** commit `perf: compare report, VP page and learning view reuse the day's snapshot`.

### Task 7: Privacy tiers enforced by an import-boundary test, plus `docs/architecture.md`

**Files:**
- Create: `tests/test_architecture.py` and `docs/architecture.md`.
- Modify: whatever the test finds. Fix it by moving code, not by adding exceptions; any exception needs a one-line reason in the test.

**Tiers:**

| Tier | Modules |
|---|---|
| core | `model`, `store`, `sources`, `config`, `periods`, `calendar`, `stats`, `metrics`, `compute`, `team`, `query`, `runlog`, `datarepo`, `detect`, `yamlio`, `render`, `public`, `publish`, `approval`, `cliutil`, `pipeline` |
| private (Bryan only) | `people`, `health`, `ceremonies` |
| shareable | `compare.vp_page`; the `plan report` builder module(s) |
| features | `plan` (other than its shareable module), `compare` (other than `vp_page`) |

**Rules:**
1. Core never imports the private tier or feature packages, `em.cli` or any `*.cli` module.
2. Shareable modules never import `em.people`, `em.health` or `em.ceremonies`. They may import core, and within their own feature only modules that are themselves allowed by this rule (check transitively).
3. No module in `src/em` imports `em.cli`.
4. The private tier may import core and features.

The test computes the module import graph with `ast` and checks these rules transitively for rule 2.

**Steps:**
- [ ] **Step 1:** write the test and run it. Record each violation in the report.
- [ ] **Step 2:** fix the violations by moving code.
- [ ] **Step 3:** write `docs/architecture.md` (short, plain language):
  - the tiers and why;
  - the data flow (sync, then compute and snapshots, then pages and reports that read them);
  - where shared helpers live;
  - how to add a new shareable output (`PublicModel` plus `SHAREABLE`) and a new published page (`PublishSettings` plus `add_publish_commands`).
- [ ] **Step 4:** run the full suite and `claude plugin validate .`.
- [ ] **Step 5:** commit `test: enforce privacy tiers and module boundaries`.
