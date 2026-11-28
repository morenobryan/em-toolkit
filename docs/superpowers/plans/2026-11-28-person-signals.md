# Per-person Signals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build Project 5. It covers:
- private stuck-work and slipping-output signals for 1:1 prep;
- a per-person evidence log with automatic suggestions;
- calibration packets;
- peer-level ranges, built but switched off.

**Architecture:**
- A new `em.people` package holds config, role changes and levels, availability, the stuck and slipping signals, the evidence log with its finders, peer ranges, and packet facts. It reads the existing store through `ComputeContext`.
- Its commands extend the existing `em person` group through `em.people.cli.register(person_app)`, so `cli.py` gains only one call.
- Skills phrase the output and write to Bryan's private Notion. Every signal, range and suggestion comes from `em … --json`.

**Tech Stack:** Python 3.13 with uv, pydantic v2 (`ConfigModel`, extra=forbid), typer, pytest and respx. No new runtime dependencies.

**Spec:** `docs/superpowers/specs/2026-11-28-person-signals-design.md` (binding). It builds on the Project 1–4 specs in the same folder.

## Global Constraints

**Storage and privacy**
- All per-person data lives in `<data>/` (the data repo) or Bryan's private Notion. Nothing goes in the code repo, claude.ai pages, logs, shared pages, Slack or email.
- Config is `<data>/config/people.yaml`, written only via `writable_people_path`. Setters load, merge, then save (P3).
- Peer data lives in a separate store root, `<data>/peers/`. It is used only for level ranges. No output ever contains a peer's name, identity or individual value.

**Signals**
- Never rank people. Never output an ordered list of people by any measure.
- Never call anyone a "low performer", "disengaged" or anything similar. Suggested questions come only from the code template set in `em.people.questions`.
- No signal for anyone inside their ramp-up period (Project 1 tenure), and none for non-members.
- Stuck work:
  - `long` means in progress longer than the team's P85 cycle time for that estimate. When a size has fewer than 8 completed samples, use the team's overall P85 and label it "(all sizes)".
  - `long_and_quiet` means `long` plus no movement by the assignee for at least 3 working days.
  - Movement counts only the assignee's own activity. Cycle rollovers, bots and other people's edits don't count.
- Slipping:
  - The baseline needs at least 12 closed weeks after ramp-up or after a role change.
  - The window is 4 weeks.
  - It fires only when the window median is at least 30% below the baseline median AND (a Project 1 XmR rule fires OR at least 3 of the 4 weeks are below the baseline's lower quartile) AND at least 3 of the 4 window weeks have known availability.
  - Weeks with availability under 0.4 are excluded.
  - It uses one series: items, or points when estimates are configured and Project 4's `choose_unit` picks points.

**Peers**
- Peer ranges are off by default. When off, every peer command returns `status: "disabled"` with the reason "Peer comparison is off until access and approval are confirmed".
- When on, the range is the P25–P75 over engineers at the same level with at least 8 active weeks in a 26-week window.
- A level with fewer than 5 engineers gives `not_enough_peers`.

**Other**
- Nothing writes to Linear. Sync never writes to Notion or Linear and never sends messages.
- Capture "impact" items land as `suggested`. The quote stays in Notion; the entry stores a title, theme and Notion link only.
- Signals are not recorded or counted anywhere.
- Fixtures are synthetic only, in the new `tests/fixtures/peoplefix.py`. `tests/fixtures/synth.py` is pinned. Team EXA, timezone Europe/Berlin.

## Review Focus

1. **A person with no `linear_id`/`github` mapping, or who left the team.** The status is `not_configured` or `not_member`, with no signal and no crash (Tasks 4 and 5).
2. **A team with estimates off (`scale: none`).** Stuck work uses the all-sizes P85, and slipping uses items (Tasks 4 and 5).
3. **Re-running finders.** No duplicates. Dismissed entries are never resurrected. An accepted entry survives a later Linear change, such as a new project lead (Task 6).
4. **A level with exactly 4 engineers, or identities in `levels` with no peer data.** The result is `not_enough_peers`. Engineers with no data are left out of the count (Task 7).
5. **Data synced before this change.** Issue history with no actor and issues with no comment records give "last attributable movement unknown", never a false `long_and_quiet` (Task 4).

---

### Task 1: Sync additions for attribution and project leads

**Files:**
- Modify: `src/em/model.py`, `src/em/sources/linear.py` and `src/em/config.py` (`Person.level: str | None = None`).
- Test: `tests/test_linear.py`, plus `tests/test_config.py` for `level`.

**Interfaces:**
- `IssueEvent` gains `actor_id: str | None = None`, from history `actor { id }`.
- New record `IssueComment(Record)`:
  - `SOURCE="linear"`, `ENTITY="issue_comments"`, `PARTITION_FIELD="created_at"`.
  - Fields: `id`, `issue_id`, `author_id: str | None`, `created_at: UtcDatetime`.
  - **Never store the comment body.**
  - Fetched with the issue as `comments(first: 50) { nodes { id createdAt user { id } } }`.
- `Project` gains `lead_id: str | None = None`, from `lead { id }`.
- All new fields are optional, so the old store loads.

- [ ] **Step 1: Write the failing tests.**
  - `test_history_actor_parsed`
  - `test_comments_stored_without_body`: assert that no `body` key appears in the stored JSONL.
  - `test_project_lead_parsed`
  - `test_old_events_without_actor_load`
  - `test_person_level_optional`
- [ ] **Step 2: Run them.** `uv run pytest tests/test_linear.py tests/test_config.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** This includes the query field additions.
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite (baseline 756).
- [ ] **Step 5: Commit.** `feat: Linear actors, comment metadata and project leads`

---

### Task 2: People config, role changes, levels and the CLI scaffold

**Files:**
- Create:
  - `src/em/people/__init__.py`
  - `src/em/people/config.py`
  - `src/em/people/roles.py`
  - `src/em/people/cli.py`, with `register(person_app: typer.Typer) -> None` adding the commands to the existing group.
- Modify: `src/em/cli.py`. Add one `register(person_app)` call plus its import. The existing `person facts` stays where it is.
- Test: `tests/test_people_config.py`.

**Interfaces:**
- `PeopleConfig(ConfigModel)` has four sections:
  - `stuck`: `size_percentile=85`, `quiet_working_days=3`, `min_size_samples=8`, `waiting_states: list[str] = []`.
  - `slipping`: `min_baseline_weeks=12`, `window_weeks=4`, `drop_fraction=0.30`, `min_known_weeks=3`, `min_availability=0.4`.
  - `evidence`:
    - `sources: dict[str, Literal["on","off"]]`, with all six on by default: `linear_project_lead`, `milestones`, `cross_team_reviews`, `incidents`, `design_docs` and `manual`.
    - `incident_label="incident"`.
    - `docs_locations: list[str] = []`.
  - `peers`: `enabled=False`, `approved_on: date|None`, `approval_note: str|None`, `min_peers=5`, `window_weeks=26`, `min_active_weeks=8`, `linear_team_ids: list[str] = []`, `repos: list[str] = []`.
- `people_path(config_dir, data_dir) -> Path | None`, `writable_people_path(data_dir) -> Path`, `load_people(config_dir, data_dir) -> PeopleConfig`, `save_people(cfg, path)`. Mirror `em.plan.config`, and catch `yaml.YAMLError` too.
- `RoleChange(Record)`:
  - `SOURCE="em"`, `ENTITY="role_changes"`, static partition.
  - Fields: `id`, `person`, `on: date`, `allocation: float|None`, `level: str|None`, `note`, `recorded_at`.
- `LevelEntry(Record)`:
  - `SOURCE="em"`, `ENTITY="levels"`, static partition.
  - Fields: `id` (= identity), `identity` (`github:<login>` or `linear:<id>`), `level`, `since: date|None`.
- `allocation_on(team, person_id, day, changes) -> float` and `level_on(team, person_id, day, changes) -> str|None`. Each returns the latest change on or before `day`, else the team-config value.
- `baseline_start(person, team, changes) -> date` is the later of the ramp end and the latest role change.
- CLI (add `--json` where output is data):
  - `em person set KEY VALUE` uses dotted keys such as `slipping.window_weeks`.
  - `em person show-config [--json]`
  - `em person role-change PERSON --on DATE [--allocation F] [--level L] [--note T]`
  - `em person levels set IDENTITY LEVEL [--since D]`
  - `em person levels import --file F`
  - `em person peers enable --approved-on DATE --note TEXT`. Both options are required.
  - `em person peers disable`
  - Errors go through a local `_fail` with exit 1 and no traceback.

- [ ] **Step 1: Write the failing tests.**
  - `test_people_defaults_when_absent`
  - `test_set_merges_and_validates`: `slipping.window_weeks 0` is rejected.
  - `test_role_change_allocation_and_level_as_of`
  - `test_baseline_start_after_ramp_and_role_change`
  - `test_peers_enable_requires_date_and_note`
  - `test_levels_import`
  - `test_writes_only_to_data_repo`
- [ ] **Step 2: Run them.** `uv run pytest tests/test_people_config.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit.** `feat: people config, role changes and levels`

---

### Task 3: Per-person availability and known time-off coverage

**Files:**
- Create: `src/em/people/availability.py`.
- Modify: `src/em/plan/timeoff.py` (coverage records on import) and `src/em/plan/capacity_cli.py` (no new options).
- Test: `tests/test_people_availability.py`.

**Interfaces:**
- `TimeOffCoverage(Record)`:
  - `SOURCE="em"`, `ENTITY="time_off_coverage"`, static partition.
  - Fields: `id = f"{source}:{person}:{start}:{end}"`, `person`, `source`, `start`, `end`, `recorded_at`.
  - `import_time_off` writes one for each person in `people` over `window`.
  - `add_time_off` (manual) makes that person's covered range known for the record's dates only.
- `week_availability(team, person_id, week: tuple[date,date], holidays, time_off, changes) -> float` is working days minus time off, times `allocation_on`, divided by the working days of a full-time week. Half days count as 0.5.
- `week_known(person_id, week, coverage, time_off) -> bool`. It is True when any coverage range or manual record covers at least one working day of the week.

- [ ] **Step 1: Write the failing tests.**
  - `test_availability_holidays_time_off_and_allocation_change`: a 5-day week with 1 day off at allocation 0.5 gives `0.4`.
  - `test_import_records_coverage_for_read_people_only`
  - `test_week_known_from_coverage_or_manual`
  - `test_no_coverage_is_unknown`
- [ ] **Step 2: Run them.** `uv run pytest tests/test_people_availability.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit.** `feat: per-person availability and time-off coverage`

---

### Task 4: Stuck work

**Files:**
- Create: `src/em/people/stuck.py`, `src/em/people/questions.py` and `tests/fixtures/peoplefix.py`.
- Modify: `src/em/people/cli.py` (`em person stuck`).
- Test: `tests/test_people_stuck.py`.

**Interfaces:**
- `tests/fixtures/peoplefix.py` provides `people_ctx(specs: dict, now: datetime, store_root=None) -> tuple[ComputeContext, JsonlStore]`. It builds EXA people, issues, events (with actors), comments, PRs, reviews and time off from compact specs.
- `StuckIssue` (frozen dataclass):
  - `issue_id`, `key`, `title`, `person`
  - `level: Literal["long","long_and_quiet"]`
  - `days_in_progress: int` (working days), `usual_days: float`, `usual_basis: Literal["size","all_sizes"]`
  - `last_movement: date | None`, `quiet_days: int | None`, `movement_known: bool`
  - `context: list[str]`, for example "2 days of time off in this period", "blocked by ABC-9" or "estimate changed after start"
  - `question: str`
- `last_movement(issue, person, ctx, comments, prs, reviews) -> date | None`. It considers only events whose `actor_id` is the person's `linear_id`, comments by them, and PRs they authored (opened, commit, review request). It returns None when nothing is attributable.
- `stuck_issues(ctx, store, cfg: PeopleConfig, holidays, time_off, person: str | None = None) -> list[StuckIssue]`. It uses P85 values from the `estimation.cycle_time_by_size` rows (`extras.p85`, segment = size) and the overall cycle-time P85.
  - It skips issues in `cfg.stuck.waiting_states` (they get context only), people in ramp-up, and non-members.
  - When `movement_known` is False, the level stays `long` and the context gets "last attributable movement unknown".
- `em.people.questions` has two template sets: `STUCK_QUESTIONS: tuple[str, ...]` (formatted with `{key}`) and `SLIPPING_QUESTIONS`.
  - `pick(templates, key: str) -> str` chooses deterministically by a hash of `key`.
  - Templates are open and neutral, for example "Anything slowing down {key}? Want a second pair of eyes?"
- CLI: `em person stuck [--person ID] [--team T] [--now ISO] [--json]`.

- [ ] **Step 1: Write the failing tests.**
  - `test_long_vs_long_and_quiet_thresholds`: P85 is 5 working days, the issue has been in progress 6 days and quiet 3 days, so the level is `long_and_quiet`. With 2 quiet days it is `long`.
  - `test_others_activity_does_not_reset_quiet`: a cycle rollover, a bot event and a comment by Bryan leave `quiet_days` unchanged.
  - `test_size_fallback_all_sizes`
  - `test_no_signal_in_ramp_or_waiting_state`
  - `test_old_events_without_actor_movement_unknown`
  - `test_unmapped_person_not_configured`
  - `test_question_from_template_set`
  - `test_stuck_json_no_other_people`
- [ ] **Step 2: Run them.** `uv run pytest tests/test_people_stuck.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit.** `feat: stuck work signal`

---

### Task 5: Slipping output and combined signals

**Files:**
- Create: `src/em/people/slipping.py`.
- Modify: `src/em/people/cli.py` (`em person slipping`, `em person signals`).
- Test: `tests/test_people_slipping.py`.

**Interfaces:**
- `Slipping` (dataclass):
  - `person`
  - `status: Literal["ok","not_enough_history","not_enough_time_off_data","not_configured","not_member","ramping"]`
  - `firing: bool`
  - `unit`
  - `window: list[dict]`: one entry per week with `week`, `value`, `availability`, `known`, `excluded` and `reason`
  - `baseline_median: float | None`, `baseline_q1: float | None`, `baseline_n: int`
  - `window_median: float | None`, `rule: str | None`: `"xmr:<name>"` or `"3_of_4_below_q1"`
  - `context: list[str]`: time off, the size mix (for example "2 of 3 tickets were 8+ points"), reviews given in the window against the baseline, and any `long` stuck issue
  - `question: str | None`
- `slipping(ctx, store, cfg: PeopleConfig, person, holidays, time_off, coverage, changes) -> Slipping`. The series is weekly done (unit via `em.plan.history.choose_unit`) divided by `week_availability`, with excluded weeks dropped. It reuses Project 1's XmR rule functions in `em.stats.xmr`.
- `signals(ctx, store, cfg, person, …) -> dict`: `{"person", "stuck": [...], "slipping": {...}}`, with sorted keys.
- CLI: `em person slipping --person ID` and `em person signals --person ID`, each with `[--team T] [--now ISO] [--json]`.

- [ ] **Step 1: Write the failing tests.**
  - `test_single_bad_week_never_fires`
  - `test_fires_on_drop_and_rule`: a baseline of 3/week for 12 weeks, then 1.5, 1.5, 2, 1.5, fires with rule `3_of_4_below_q1`.
  - `test_drop_without_rule_does_not_fire`
  - `test_not_enough_history_below_12_weeks`
  - `test_unknown_time_off_blocks_firing`: only 2 of the 4 weeks are known, so the status is `not_enough_time_off_data`.
  - `test_low_availability_week_excluded`
  - `test_role_change_restarts_baseline`
  - `test_points_when_unit_points_else_items`
  - `test_signals_combined_json`
- [ ] **Step 2: Run them.** `uv run pytest tests/test_people_slipping.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit.** `feat: slipping output signal`

---

### Task 6: Evidence log, finders and forget

**Files:**
- Create: `src/em/people/evidence.py` and `src/em/people/finders.py`.
- Modify: `src/em/people/cli.py`.
- Test: `tests/test_people_evidence.py`.

**Interfaces:**
- `EvidenceEntry(Record)`:
  - `SOURCE="em"`, `ENTITY="evidence"`, `PARTITION_FIELD="date"`.
  - Fields:
    - `id`, deterministic: `sha1(f"{source}:{source_ref}:{person}")[:16]`
    - `person`, `date`
    - `theme: Literal["delivery","leadership","collaboration","growth"]`
    - `kind`, `title` (≤ 120 chars), `link`
    - `source`, `source_ref`
    - `status: Literal["suggested","accepted","dismissed"]`
    - `note: str = ""`, `found_at`
- `upsert_suggestions(store, entries) -> int` inserts only ids not already present, so it never changes an existing entry's status or text.
- `set_status(store, id, status, now, theme=None, note=None)`.
- `add_manual(store, person, date, theme, title, link, accepted: bool, now)`.
- Finders in `finders.py`, each `(ctx, store, cfg, now) -> list[EvidenceEntry]`:
  - `find_project_leads`: projects with `lead_id` equal to the person's `linear_id`. Theme leadership.
  - `find_milestones`: completed projects or milestones they lead, with the title "Shipped X on D (target T)". Theme delivery.
  - `find_incidents`: issues labelled `cfg.evidence.incident_label` that they own or resolve. Theme leadership.
  - `find_cross_team_reviews(client: GitHubClient, …)`: one GitHub search per person per quarter, `is:pr reviewed-by:<login> -author:<login>` excluding the team's repos. It stores the count per repo plus a search link. Theme collaboration.
- `import_entries(store, file, source: Literal["design_docs","manual"], now) -> int`. The file is a JSON list of `{person, date, theme, title, link, source_ref}`. `design_docs` lands as suggested. `manual` from capture lands as suggested, with the link to the private Notion note and no quote field allowed.
- `forget(store, person) -> dict`. It removes that person's evidence, role changes, time-off coverage and their `levels` entries from the current data, and returns counts plus the warning "Old versions remain in the data repo's git history; an admin can purge it if retention rules require."
- CLI:
  - `em person evidence find [--now]` runs the enabled finders and needs `GITHUB_TOKEN` for cross-team reviews. It skips that source with a note when the token is missing.
  - `em person evidence list [--person] [--status] [--json]`
  - `em person evidence accept|dismiss ID`
  - `em person evidence edit ID [--theme] [--note]`
  - `em person evidence add --person --date --theme --title --link`, which lands accepted.
  - `em person evidence import --file F --source design_docs|manual`
  - `em person forget PERSON --yes`

- [ ] **Step 1: Write the failing tests.**
  - `test_finders_idempotent_and_never_resurrect_dismissed`
  - `test_accepted_entry_survives_lead_change`
  - `test_cross_team_reviews_counts_only` (respx). The search query excludes team repos, the entry holds a count and link, and no other person's login is stored.
  - `test_manual_import_rejects_quote_field`
  - `test_capture_impact_lands_suggested`
  - `test_forget_removes_person_records_and_warns`
  - `test_sources_off_are_skipped`
- [ ] **Step 2: Run them.** `uv run pytest tests/test_people_evidence.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit.** `feat: evidence log and finders`

---

### Task 7: Peer-level ranges (gated)

**Files:**
- Create: `src/em/people/peers.py`.
- Modify: `src/em/people/cli.py` and `src/em/pipeline.py` (a helper only, to run Linear and GitHub sync for an explicit team-id and repo list into a given store root).
- Test: `tests/test_people_peers.py`.

**Interfaces:**
- `peer_sync(config_dir, data_dir, now, linear, github) -> dict`. It syncs `cfg.peers.linear_team_ids` and `cfg.peers.repos` into `JsonlStore(<data>/peers)`, read-only. When peers are disabled it raises `PeersDisabled`.
- `PeerMeasure = Literal["items_per_available_week","cycle_time_small","prs_merged_per_week","reviews_given_per_week"]`.
- `level_ranges(peer_store, team_store, team, cfg, levels, now) -> dict[str, dict[PeerMeasure, dict]]`. For each level it gives `{p25, p75, n_peers, weeks}`, or `{status: "not_enough_peers", n_peers}`. Identities are joined via `LevelEntry`. Only engineers with at least `min_active_weeks` active weeks count.
- `compare(person, …) -> dict`: `{person, level, status, measures: {m: {position: "within"|"above"|"below", n_peers, weeks, adjusted: bool}}, caveat}`. The caveat is exactly: "Output depends on the kind of work. Compare within the same kind of role before drawing conclusions."
- CLI:
  - `em person peers sync`
  - `em person peers compare --person ID [--json]`

  Both return the disabled status when peers are off.

- [ ] **Step 1: Write the failing tests.**
  - `test_disabled_status_and_reason`
  - `test_range_p25_p75_and_positions`
  - `test_not_enough_peers_at_four`
  - `test_identity_without_data_excluded`
  - `test_compare_json_has_no_peer_names_or_values`: plant peer logins and values, and assert they are absent.
  - `test_peer_store_separate_root`
- [ ] **Step 2: Run them.** `uv run pytest tests/test_people_peers.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit.** `feat: gated peer-level ranges`

---

### Task 8: Calibration packet facts

**Files:**
- Create: `src/em/people/packet.py`.
- Modify: `src/em/people/cli.py`.
- Test: `tests/test_people_packet.py`.

**Interfaces:**
- `packet(ctx, store, cfg, person, start: date, end: date, …) -> dict` returns:
  - `person` and `range`.
  - `evidence`: accepted entries only, grouped by theme in the fixed order delivery, leadership, collaboration, growth, each sorted by date.
  - `output`: per calendar quarter in range, `{quarter, median_per_available_week, baseline_median, weeks, unit}`.
  - `peers`: the `compare` result, or `{status: "disabled", reason}`.
  - `context`: time off days, ramp period and role changes in range.
  - Sorted keys. **No signal history.**
- CLI: `em person packet --person ID --from D --to D [--json]`.

- [ ] **Step 1: Write the failing tests.**
  - `test_packet_accepted_only_grouped_by_theme`
  - `test_packet_quarters_and_context`
  - `test_packet_peers_disabled_text`
  - `test_packet_has_no_signal_fields`
  - `test_every_evidence_item_has_link`
- [ ] **Step 2: Run them.** `uv run pytest tests/test_people_packet.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit.** `feat: calibration packet facts`

---

### Task 9: Capture, skills, schedules and docs

**Files:**
- Create:
  - `skills/em-person-setup/SKILL.md`
  - `skills/em-person-evidence/SKILL.md`
  - `skills/em-person-packet/SKILL.md`
  - `docs/person-signals.md`
- Modify:
  - `src/em/ceremonies/capture.py`. Add `ImpactItem(ConfigModel)` with `person_id`, `theme`, `title` (≤ 120), `evidence` (≤ `evidence_max_chars`) and `private_note_link: str | None`, and give `CaptureResult` `impact: list[ImpactItem] = []`. Only report 1:1s and retros allow it, the person must be a team member, and an empty `evidence` is rejected.
  - `skills/em-capture/SKILL.md`. Extract impact into private notes. Then run `uv run em person evidence import --source manual` with the title, theme and private-note link, never the quote, then `uv run em data push -m ...`.
  - `skills/em-prep/SKILL.md`. In report 1:1 prep, add a "Worth asking about" section from `uv run em person signals --person ID --json`, plus an "N new evidence suggestions" line from `uv run em person evidence list --person ID --status suggested --json`. The section is omitted when there is nothing to raise. It goes to the private Briefs database only.
  - `schedules/sync.md`. After the planning steps:
    - set the calendar import window to start 8 weeks back;
    - run `uv run em person evidence find`;
    - run the read-only design-doc search over `docs_locations` via Notion or Drive, then `uv run em person evidence import --source design_docs`;
    - if peers are enabled, run `uv run em person peers sync`;
    - delete temp files.

    It still never sends anything or writes to Notion or Linear.
  - `docs/setup.md` (Project 5 section).
  - `tests/test_skills.py` and `tests/test_capture.py`.
- `em-person-evidence`: review the suggestions with accept, dismiss or edit, and add evidence Bryan states himself, which lands accepted.
- `em-person-packet`:
  - It runs `uv run em person packet --json` and writes a private Notion page in the Briefs database, kind `calibration`.
  - It restates entries only, every line links its source, and Claude adds no claims of its own.
  - It never writes to shared pages, Slack or email.
- `em-person-setup`: set levels, evidence sources and docs locations; explain the peer switch and the approval check (works council, HR); explain `forget`.

- [ ] **Step 1: Write the failing tests.**
  - Frontmatter and banned-tool lint for the three new skills.
  - Every `uv run em …` command resolves (the existing lint).
  - `test_prep_worth_asking_rules`: the skill contains "Worth asking about", "Briefs database" and "never" plus "shared page".
  - `test_packet_skill_rules`: "adds no claims" and "links".
  - `test_capture_impact_rules`: "never the quote" and "evidence import --source manual".
  - `test_sync_person_steps_and_limits`
  - `test_capture_impact_validation` in `test_capture.py`: rejected outside 1:1s and retros, a non-member is rejected, an empty evidence is rejected.
- [ ] **Step 2: Run them.** `uv run pytest tests/test_skills.py tests/test_capture.py -v`. Expected: FAIL.
- [ ] **Step 3: Write the code and text.** `docs/person-signals.md` covers:
  - what each signal means and doesn't mean;
  - fairness rules;
  - the evidence sources;
  - how to enable peers responsibly;
  - retention and `forget`.
- [ ] **Step 4: Run them again.** Expected: PASS. Then run the full suite and `claude plugin validate .`.
- [ ] **Step 5: Commit.** `feat: person signals skills, capture and docs`
