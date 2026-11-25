# Ceremonies (Project 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add 1:1 prep, meeting capture, nudges and the 07:00 brief to the EM toolkit. Skills do the reading and writing through claude.ai connectors. Small, tested `em` commands handle everything that must be exact.

**Architecture:** A new `em.ceremonies` package provides config, working days, meeting classification, nudge rules, and a capture-schema validator. A new `em.metrics.person` module provides per-person facts. All of it is pure JSON-in/JSON-out, with no network calls. Five new skills (`em-ceremonies-setup`, `em-capture`, `em-prep`, `em-brief`, `em-approve`) and two cloud schedule prompts tie them to Notion, Calendar, Drive/Docs, Granola, Slack, Gmail and Linear.

**Tech Stack:** Python ≥3.12 via uv (existing), pydantic v2, typer, pytest. No new runtime dependencies.

**Spec:** `docs/superpowers/specs/2026-11-25-ceremonies-design.md` (builds on `2026-11-24-foundation-design.md`)

## Global Constraints

- Nothing is sent, shared or created in someone else's view without Bryan's approval in the current session. There are two exceptions:
  - Bryan's own brief to himself.
  - Automatic creation of the next 1:1 page with its Development focus and an empty Your topics section.
  
  Agreed actions on shared pages are approval-gated.
- Cloud runs only draft. They never send to others.
- Private notes, observations and briefs never go to shared pages, Slack (except Bryan's self-DM) or email.
- Notes and transcripts are never copied anywhere. Only extracted items and evidence quotes of at most 200 characters are stored.
- No number is written by the model. Metrics, working-day arithmetic, classification and nudge selection all come from `em`.
- Per-person config lives in the data repo: `<data>/config/ceremonies.yaml`. The code repo has only the synthetic `config/ceremonies.example.yaml`, and `config/ceremonies.yaml` is git-ignored.
- Defaults:
  - `first_try_minutes: 15`; capture retries until the next working day's 07:00 brief;
  - `daily_overdue_working_days: 2`, `nudge_every_working_days: 3`, `max_nudges_per_person_per_day: 2`, `draft_expiry_working_days: 3`;
  - `default_channel: slack`;
  - `recurring_theme_min: 2` across `recurring_theme_window: 4` retros;
  - `person_facts_current_weeks: 4`, `person_facts_previous_weeks: 8`;
  - `evidence_max_chars: 200`;
  - retro ticket label `retro`;
  - classification rules: retro regex `(?i)retro`, daily regex `(?i)daily|stand-?up|sync`.
- Classification order: report 1:1, then manager 1:1, then retro, then daily. Declined or cancelled events are ignored.
- Config models extend `em.config.ConfigModel` (`extra="forbid"`).
- Skills follow Project 1's rules:
  - shared `SKILL.md` with `name`/`description` frontmatter;
  - no agent-specific tool names;
  - every command is `uv run em ...`;
  - numbers are reported only as `em` returns them.
- Connector capabilities are unverified until `em-ceremonies-setup` runs the capability spike. Skills must use the spec §7.12a fallback for any capability that isn't `ok`.
- No live network calls in tests. Synthetic data only.

## Review Focus

1. **A "1:1" that has a third attendee** (Bryan + report + a buddy) is not a report 1:1, and is ignored unless a title rule matches. (Task 3)
2. **An item due Friday, checked on Monday** is 1 working day overdue, not 3. Weekends and configured holidays are excluded. (Tasks 2, 4)
3. **A person with 3 overdue items on the same day** gets one merged draft, never 3 messages. A person nudged about an item 2 working days ago gets nothing new for it. (Task 4)
4. **`person facts` for someone who joined 5 weeks ago or has left the team** returns the ramp flag, or `not_configured` / not-a-member. It never returns a silent comparison against a baseline they weren't present for. (Task 5)
5. **Model output that breaks the rules** is rejected with a clear error before anything is written to Notion: an action item with no owner, an evidence quote over 200 characters, or an update referencing an unknown item id. (Task 6)

---

## File Structure

```
src/em/ceremonies/__init__.py
src/em/ceremonies/config.py      CeremoniesConfig model + load/save + path resolution
src/em/ceremonies/workdays.py    working-day arithmetic
src/em/ceremonies/events.py      CalendarEvent input model
src/em/ceremonies/classify.py    meeting classification
src/em/ceremonies/items.py       ActionItem input model + id tags
src/em/ceremonies/nudges.py      nudge selection rules
src/em/ceremonies/capture.py     CaptureResult schema + validation
src/em/metrics/person.py         per-person facts
src/em/cli.py                    (modify) new sub-apps: ceremonies, meetings, nudges, person
config/ceremonies.example.yaml   synthetic example
.gitignore                       (modify) ignore config/ceremonies.yaml
tests/test_ceremonies_config.py, test_workdays.py, test_classify.py, test_nudges.py,
tests/test_person.py, test_capture.py, tests/fixtures/ceremonies/*  (synthetic notes + expected)
scripts/eval_capture.py          prints the eval set for a manual extraction check
skills/em-ceremonies-setup/, em-capture/, em-prep/, em-brief/, em-approve/  SKILL.md each
schedules/ceremonies-brief.md, schedules/ceremonies-capture.md
docs/ceremonies-capabilities.md  capability spike checklist + results table
docs/setup.md                    (modify) Project 2 section
tests/test_skills.py             (modify) cover the new skills
```

---

### Task 1: Ceremonies config

**Files:**
- Create: `src/em/ceremonies/__init__.py`, `src/em/ceremonies/config.py`, `config/ceremonies.example.yaml`
- Modify: `.gitignore`, `src/em/cli.py` (add `ceremonies` sub-app)
- Test: `tests/test_ceremonies_config.py`

**Interfaces:**
- Consumes: `em.config.ConfigModel`, `em.pipeline.teams_dir` (pattern to copy for the data-repo path).
- Produces (`em.ceremonies.config`):
  - `Capability = Literal["ok","missing","unknown"]`.
  - `Rules`:
    - `retro_title: str = r"(?i)retro"`
    - `daily_title: str = r"(?i)daily|stand-?up|sync"`
  - `NotesSources`:
    - `default: Literal["granola","gemini","manual"] = "granola"`
    - `by_type: dict[Literal["report_1on1","manager_1on1","retro","daily"], str] = {}`
    - `by_person: dict[str, str] = {}`
  - `Capture`:
    - `first_try_minutes: int = 15`
  - `Nudges`:
    - `daily_overdue_working_days: int = 2`
    - `nudge_every_working_days: int = 3`
    - `max_nudges_per_person_per_day: int = 2`
    - `draft_expiry_working_days: int = 3`
    - `default_channel: Literal["slack","email"] = "slack"`
    - `channel_by_person: dict[str, Literal["slack","email"]] = {}`
  - `Notion`:
    - `action_items, private_notes, one_on_one_pages, growth_plans, retro_summaries, drafts, captured_meetings, briefs: str | None = None` (database ids)
    - `person_parent_pages: dict[str, str] = {}`
    - `template_id: str | None = None`
  - `Retro`:
    - `label: str = "retro"`
    - `recurring_theme_min: int = 2`
    - `recurring_theme_window: int = 4`
    - `theme_metric_areas: dict[str, str] = {}`
  - `PersonFacts`:
    - `current_weeks: int = 4`
    - `previous_weeks: int = 8`
  - `CeremoniesConfig`:
    - `team: str`
    - `bryan_email: str`
    - `manager_email: str | None = None`
    - `timezone: str`
    - `holidays: list[date] = []`
    - `rules: Rules`, `notes: NotesSources`, `capture: Capture`, `nudges: Nudges`, `notion: Notion`, `retro: Retro`, `person_facts: PersonFacts`
    - `capabilities: dict[str, Capability]`, defaulting to every key in `CAPABILITY_KEYS` set to `"unknown"`
    - `evidence_max_chars: int = 200`
  - `CAPABILITY_KEYS = ("notion_create_under_parent", "notion_todo_blocks", "slack_dm_as_user", "gmail_send", "granola_search", "linear_create_issue")`.
  - `ceremonies_path(config_dir: Path, data_dir: Path) -> Path` returns `<data>/config/ceremonies.yaml` if it exists, else `<config>/ceremonies.example.yaml`.
  - `load_ceremonies(path) -> CeremoniesConfig`
  - `save_ceremonies(cfg, path)` (atomic, stable round-trip, using `em.store.jsonl.atomic_write`).
- CLI:
  - `uv run em ceremonies show [--json]` prints the resolved config.
  - `uv run em ceremonies set-capability KEY ok|missing|unknown` writes back to the resolved path.

- [ ] **Step 1: Write the failing tests**

```python
def test_example_loads_with_defaults():
    c = load_ceremonies(Path("config/ceremonies.example.yaml"))
    assert c.nudges.daily_overdue_working_days == 2 and c.nudges.max_nudges_per_person_per_day == 2
    assert c.capture.first_try_minutes == 15 and c.evidence_max_chars == 200
    assert set(c.capabilities) == set(CAPABILITY_KEYS) and set(c.capabilities.values()) == {"unknown"}

def test_unknown_key_rejected(tmp_path):
    (tmp_path/"c.yaml").write_text("team: exa\nbryan_email: b@example.com\ntimezone: Europe/Berlin\nnudgs: {}\n")
    with pytest.raises(ValidationError):
        load_ceremonies(tmp_path/"c.yaml")

def test_data_repo_path_takes_precedence(tmp_path):
    (tmp_path/"data/config").mkdir(parents=True); write_minimal(tmp_path/"data/config/ceremonies.yaml")
    assert ceremonies_path(Path("config"), tmp_path/"data") == tmp_path/"data/config/ceremonies.yaml"

def test_real_config_is_gitignored():
    assert subprocess.run(["git", "check-ignore", "-q", "config/ceremonies.yaml"]).returncode == 0
    assert subprocess.run(["git", "check-ignore", "-q", "config/ceremonies.example.yaml"]).returncode == 1

def test_cli_set_capability_round_trip(tmp_path): ...  # set notion_todo_blocks ok, reload, assert "ok"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_ceremonies_config.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.** The example file is synthetic: team `exa`, `bryan_email: bryan@example.com`, `manager_email: manager@example.com`, `timezone: Europe/Berlin`, and no Notion ids.
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite once.
- [ ] **Step 5: Commit** `feat: ceremonies config`.

---

### Task 2: Working days

**Files:**
- Create: `src/em/ceremonies/workdays.py`
- Test: `tests/test_workdays.py`

**Interfaces:**
- Produces:
  - `is_working_day(d: date, holidays: Iterable[date]) -> bool` returns True for Mon–Fri and False for holidays.
  - `add_working_days(d: date, n: int, holidays) -> date`.
  - `working_days_overdue(due: date, today: date, holidays) -> int` counts the working days strictly after `due` up to and including `today`, and returns 0 when `today <= due`.
  - `next_working_day(d: date, holidays) -> date`.

- [ ] **Step 1: Write the failing tests**

```python
def test_friday_due_monday_is_one_working_day_overdue():
    assert working_days_overdue(date(2026,11,27), date(2026,11,30), []) == 1

def test_not_overdue_on_or_before_due():
    assert working_days_overdue(date(2026,11,27), date(2026,11,27), []) == 0

def test_holiday_excluded():
    assert working_days_overdue(date(2026,12,23), date(2026,12,28), [date(2026,12,24), date(2026,12,25)]) == 1

def test_add_working_days_skips_weekend():
    assert add_working_days(date(2026,11,27), 1, []) == date(2026,11,30)

def test_next_working_day_from_saturday():
    assert next_working_day(date(2026,11,28), []) == date(2026,11,30)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_workdays.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: working-day arithmetic`.

---

### Task 3: Meeting classification

**Files:**
- Create: `src/em/ceremonies/events.py`, `src/em/ceremonies/classify.py`
- Modify: `src/em/cli.py` (add `meetings` sub-app)
- Test: `tests/test_classify.py`

**Interfaces:**
- Consumes: `CeremoniesConfig` (Task 1), `TeamConfig.people[].email`.
- Produces:
  - `Attendee(email: str, response: Literal["accepted","declined","tentative","needsAction"] = "accepted", is_self: bool = False)`.
  - `CalendarEvent(id: str, title: str, start: AwareDatetime, end: AwareDatetime, status: Literal["confirmed","tentative","cancelled"] = "confirmed", attendees: list[Attendee])`, extending `ConfigModel` so unknown keys are rejected.
  - `Classified(event_id: str, type: Literal["report_1on1","manager_1on1","retro","daily"], person_id: str | None, start: datetime, end: datetime)`.
  - `classify(events: list[CalendarEvent], cfg: CeremoniesConfig, team: TeamConfig) -> list[Classified]` returns results sorted by start, with unmatched events omitted.
- Rules:
  - **Ignored entirely:** cancelled events, and events Bryan declined (his attendee has `response == "declined"`).
  - **Counting attendees:** use only attendees whose response isn't "declined". Emails are compared case-insensitively.
  - **report_1on1:** exactly two attendees, Bryan plus one person in `team.people` whose `email` matches.
  - **manager_1on1:** exactly two attendees, Bryan plus `manager_email`.
  - **retro:** the title matches `rules.retro_title`.
  - **daily:** the title matches `rules.daily_title`, and at least one team member attends.
  - The first matching rule in that order wins.
- CLI: `uv run em meetings classify --events FILE.json [--team T] --json` reads a JSON array of `CalendarEvent` and prints `Classified` list JSON.

- [ ] **Step 1: Write the failing tests**

```python
def test_report_one_on_one(): assert types(classify([ev(["bryan@example.com","alex@example.com"])], cfg(), team())) == [("report_1on1","alex")]
def test_third_attendee_is_not_a_one_on_one(): assert classify([ev(["bryan@example.com","alex@example.com","buddy@example.com"], title="Alex / Bryan")], cfg(), team()) == []
def test_manager_one_on_one(): assert types(classify([ev(["bryan@example.com","manager@example.com"])], cfg(), team())) == [("manager_1on1", None)]
def test_retro_and_daily_by_title(): assert [c.type for c in classify([ev(ALL, title="Sprint Retro"), ev(ALL, title="Daily standup")], cfg(), team())] == ["retro","daily"]
def test_declined_and_cancelled_ignored(): assert classify([ev(TWO, status="cancelled"), ev(TWO, bryan_response="declined")], cfg(), team()) == []
def test_email_case_insensitive(): assert types(classify([ev(["Bryan@Example.com","ALEX@example.com"])], cfg(), team())) == [("report_1on1","alex")]
def test_order_report_wins_over_title(): assert types(classify([ev(["bryan@example.com","alex@example.com"], title="Retro prep")], cfg(), team())) == [("report_1on1","alex")]
def test_cli_rejects_unknown_event_keys(tmp_path): ...  # exit code 1, message names the key
```

- [ ] **Step 2: Run** `uv run pytest tests/test_classify.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** `is_self` or a match on `cfg.bryan_email` identifies Bryan.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: meeting classification`.

---

### Task 4: Action items and nudge selection

**Files:**
- Create: `src/em/ceremonies/items.py`, `src/em/ceremonies/nudges.py`
- Modify: `src/em/cli.py` (add `nudges` sub-app)
- Test: `tests/test_nudges.py`

**Interfaces:**
- Consumes: `workdays` (Task 2), `CeremoniesConfig` (Task 1), `TeamConfig.people` (slack, email).
- Produces (`items`):
  - `ActionItem(id: str, title: str, owner_kind: Literal["bryan","report","manager","team_member","other"], person_id: str | None, source_type: Literal["report_1on1","manager_1on1","retro","daily"], source_event: str, due: date | None, status: Literal["open","done","dropped"], last_nudged: date | None = None, created: date)`, extending `ConfigModel`.
  - `tag(item_id: str) -> str` returns `"[A12]"`-style tags, `f"[{item_id}]"`. Item ids match `^A\d+$`.
  - `parse_tag(text: str) -> str | None` returns the last `[A\d+]` in a to-do's text.
- Produces (`nudges`):
  - `NudgeDraft(person_id: str, item_ids: list[str], channel: Literal["slack","email"], reasons: dict[str, str])`
  - `ForBryan(item_id: str, reason: Literal["bryan_owned","manager_owned","other_owner","no_contact"])`
  - `select_nudges(items: list[ActionItem], today: date, cfg: CeremoniesConfig, team: TeamConfig) -> tuple[list[NudgeDraft], list[ForBryan]]`
- Rules (spec §7.7):
  - Only open items with a due date are considered.
  - `report` items from `report_1on1` qualify when `working_days_overdue > 0`.
  - Items from `daily` (owner `report` or `team_member`) qualify when `working_days_overdue > daily_overdue_working_days`.
  - Throttle: skip an item if `last_nudged` is within `nudge_every_working_days` working days of today, i.e. `working_days_overdue(last_nudged, today) < nudge_every_working_days`.
  - Per person, merge all qualifying items into one draft. A person gets at most one draft per run, and `max_nudges_per_person_per_day` caps the number of drafts per person per day, so with one run per day this is one merged draft.
  - Channel: `channel_by_person` if set, else `default_channel`. If that channel's contact (`slack` id or `email`) is missing, the item goes to `ForBryan(reason="no_contact")`.
  - `bryan` → `ForBryan("bryan_owned")` if overdue. `manager` → `ForBryan("manager_owned")` if overdue. `other` → `ForBryan("other_owner")` if overdue.
  - `retro` source items are never drafted, since they are Linear tickets.
- CLI: `uv run em nudges due --items FILE.json --today YYYY-MM-DD [--team T] --json` prints `{"drafts": [...], "for_bryan": [...]}` with sorted keys.

- [ ] **Step 1: Write the failing tests**

```python
def test_report_item_overdue_after_weekend_drafts_once():
    d, b = select_nudges([item("A1", due=date(2026,11,27))], date(2026,11,30), cfg(), team())
    assert [(x.person_id, x.item_ids) for x in d] == [("alex", ["A1"])]

def test_three_overdue_items_merge_into_one_draft():
    d, _ = select_nudges([item(f"A{i}", due=date(2026,11,20)) for i in (1,2,3)], date(2026,11,30), cfg(), team())
    assert len(d) == 1 and d[0].item_ids == ["A1","A2","A3"]

def test_throttle_three_working_days():
    d, _ = select_nudges([item("A1", due=date(2026,11,20), last_nudged=date(2026,11,26))], date(2026,11,30), cfg(), team())
    assert d == []   # 26 Nov → 30 Nov = 2 working days < 3

def test_daily_commitment_needs_more_than_two_working_days():
    i = item("A1", source_type="daily", due=date(2026,11,26))
    assert select_nudges([i], date(2026,11,30), cfg(), team())[0] == []          # 2 working days
    assert select_nudges([i], date(2026,12,1), cfg(), team())[0] != []           # 3 working days

def test_bryan_manager_other_and_retro_never_drafted():
    d, b = select_nudges([item("A1", owner_kind="bryan", due=OLD), item("A2", owner_kind="manager", due=OLD),
                          item("A3", owner_kind="other", due=OLD), item("A4", source_type="retro", due=OLD)],
                         TODAY, cfg(), team())
    assert d == [] and {x.reason for x in b} == {"bryan_owned","manager_owned","other_owner"}

def test_missing_contact_listed_for_bryan():
    d, b = select_nudges([item("A1", person_id="nosl", due=OLD)], TODAY, cfg(), team_with_person_without_slack("nosl"))
    assert d == [] and b[0].reason == "no_contact"

def test_tag_round_trip():
    assert parse_tag(f"Send the RFC draft {tag('A12')}") == "A12" and parse_tag("no tag here") is None
```

- [ ] **Step 2: Run** `uv run pytest tests/test_nudges.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: action item model and nudge selection`.

---

### Task 5: Person facts

**Files:**
- Create: `src/em/metrics/person.py`
- Modify: `src/em/cli.py` (add `person` sub-app)
- Test: `tests/test_person.py`

**Interfaces:**
- Consumes:
  - `em.compute.build_context` (pass `now`);
  - `ComputeContext` (`issues`, `timelines`, `prs`, `reviews`, `weeks`, `team`);
  - `em.team.members_on`, `ramp_weight`, `local_dates`;
  - `em.metrics.attribution.team_prs`, `is_bot`, `same_login`;
  - `em.stats.summary.median`;
  - `CeremoniesConfig.person_facts`.
- Produces:
  - `Fact(id: Literal["items_completed","prs_merged","reviews_given","cycle_time_days"], current: float | None, previous_median: float | None, n_current: int, n_previous: int)`
  - `PersonFacts(person_id: str, status: Literal["ok","not_configured","not_member"], ramping: bool, current_weeks: list[str], previous_weeks: list[str], facts: list[Fact])`
  - `person_facts(ctx, person_id: str, current_weeks: int = 4, previous_weeks: int = 8) -> PersonFacts`
- Definitions. "Current" is the last `current_weeks` complete (closed) weeks; "previous" is the `previous_weeks` before them.
  - `items_completed`: per-week count of timelines with `done_at` in the week and `assignee_id == person.linear_id`. `current` is the per-week mean over the current weeks; `previous_median` is the median of the previous weekly counts.
  - `prs_merged`: team PRs authored by the person (`same_login`), by merge week. Same aggregation as `items_completed`.
  - `reviews_given`: reviews on team PRs by the person, excluding self-reviews and bots, by submitted week. Same aggregation.
  - `cycle_time_days`: median cycle time of the person's completed items in each window, with `n` = items.
  - `status`:
    - `not_configured` if `team.section_status("people") == "needs_review"` or the person has no `linear_id`/`github`;
    - `not_member` if the person isn't a member on the last day of the current window;
    - otherwise `ok`.
  - `ramping`: `ramp_weight(person, last_day, team.ramp) < 1.0`.
  - Previous weeks before the person's `team_start` are excluded. `n_previous` reflects this, and `previous_median` is None when no previous weeks remain.
- CLI: `uv run em person facts --person ID [--team T] [--now ISO] --json`.

- [ ] **Step 1: Write the failing tests** (hand-computed on the synth team; derive the expected values from the `tests/fixtures/synth.py` docstring table, adding synth data only through new opt-in parameters)

```python
def test_items_completed_current_vs_previous():
    f = facts_by_id(person_facts(synth_ctx(), "ada"))
    assert f["items_completed"].current == pytest.approx(EXPECTED_ADA_CURRENT) and f["items_completed"].n_current == 4

def test_reviews_exclude_self_and_bots():
    assert facts_by_id(person_facts(synth_ctx(bot_review_on=42), "ada"))["reviews_given"].current == pytest.approx(EXPECTED_ADA_REVIEWS)

def test_new_joiner_flags_ramping_and_trims_previous():
    pf = person_facts(synth_ctx(), "ed")   # ed joined 2026-10-09
    assert pf.ramping and all(f.n_previous < 8 for f in pf.facts)

def test_people_needs_review_is_not_configured():
    ctx = synth_ctx(); ctx.team.people[0].review.status = "needs_review"
    assert person_facts(ctx, ctx.team.people[0].id).status == "not_configured"

def test_left_member_is_not_member():
    assert person_facts(synth_ctx(left_person="bo"), "bo").status == "not_member"

def test_open_week_excluded():
    pf = person_facts(synth_ctx(now=MID_WEEK), "ada")
    assert MID_WEEK_ID not in pf.current_weeks
```

- [ ] **Step 2: Run** `uv run pytest tests/test_person.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Replace the `EXPECTED_*` constants with values hand-computed from the fixture table, and write each derivation in a comment.
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite once.
- [ ] **Step 5: Commit** `feat: per-person facts`.

---

### Task 6: Capture schema, validator and eval set

**Files:**
- Create: `src/em/ceremonies/capture.py`, `tests/fixtures/ceremonies/` (6 synthetic notes as `.md` + `expected.json`), `scripts/eval_capture.py`
- Modify: `src/em/cli.py` (add `ceremonies validate-capture`)
- Test: `tests/test_capture.py`

**Interfaces:**
- Consumes: `ActionItem`, `parse_tag` (Task 4), `CeremoniesConfig.evidence_max_chars`.
- Produces:
  - `NewItem(title: str, owner_kind: ..., person_id: str | None, due: date | None, confidence: Literal["high","low"], evidence: str)`
  - `ItemUpdate(item_id: str, status: Literal["done","dropped","open"] | None = None, due: date | None = None, note: str | None = None, evidence: str)`
  - `CaptureResult(event_id: str, meeting_type: ..., decisions: list[str], new_items: list[NewItem], updates: list[ItemUpdate], blockers: list[str], observations: list[str], growth_mentions: list[str], retro: RetroPart | None)`
  - `RetroPart(went_well: list[str], didnt: list[str], themes: list[str])`
  - All extend `ConfigModel`.
  - `validate_capture(raw: dict, known_items: list[ActionItem], cfg) -> tuple[CaptureResult, list[str]]` returns the parsed result plus a list of questions for Bryan.
- Rules:
  - These raise `CaptureError` (whole capture rejected):
    - an evidence string longer than `cfg.evidence_max_chars`;
    - an update `item_id` that isn't in `known_items`;
    - a new item with `owner_kind` `report`/`team_member` and no `person_id`;
    - `retro` present for a non-retro meeting, or observations present for a retro or daily.
  - Low-confidence new items are removed from `new_items` and turned into questions: `f"Did {owner} commit to: {title}?"`.
  - A new item whose normalized title (lowercase, collapsed whitespace) equals an open known item for the same person becomes an `ItemUpdate` with no changes and is dropped from `new_items`. This is the duplicate guard.
- CLI: `uv run em ceremonies validate-capture --file RESULT.json --items OPEN_ITEMS.json --json` prints `{"result": ..., "questions": [...]}`, or exits 1 with the error.
- Eval set: 6 synthetic notes:
  - 2 report 1:1s, one containing vague talk ("we should maybe look at caching sometime") that expected.json marks as NOT an item;
  - 1 manager 1:1;
  - 1 retro;
  - 2 dailies, one with a blocker and one with a commitment.
  
  `scripts/eval_capture.py` prints each note next to its expected output for a manual check. It makes no model calls and isn't run in CI.

- [ ] **Step 1: Write the failing tests**

```python
def test_evidence_over_limit_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(new_items=[new(evidence="x"*201)]), [], cfg())

def test_unknown_update_id_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(updates=[upd("A99", status="done")]), [known("A1")], cfg())

def test_report_item_without_person_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(new_items=[new(owner_kind="report", person_id=None)]), [], cfg())

def test_low_confidence_becomes_question():
    r, q = validate_capture(result(new_items=[new(title="Write the RFC", confidence="low", person_id="alex")]), [], cfg())
    assert r.new_items == [] and q == ["Did alex commit to: Write the RFC?"]

def test_restated_open_item_is_not_duplicated():
    r, _ = validate_capture(result(new_items=[new(title="  Write the  RFC ", person_id="alex")]), [known("A1", title="write the rfc", person_id="alex")], cfg())
    assert r.new_items == []

def test_observations_not_allowed_in_daily():
    with pytest.raises(CaptureError):
        validate_capture(result(meeting_type="daily", observations=["seems tired"]), [], cfg())

def test_eval_fixtures_are_valid_capture_results():
    for exp in Path("tests/fixtures/ceremonies").glob("*.expected.json"):
        validate_capture(json.loads(exp.read_text()), fixture_known_items(), cfg())
```

- [ ] **Step 2: Run** `uv run pytest tests/test_capture.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite once.
- [ ] **Step 5: Commit** `feat: capture schema, validator and eval set`.

---

### Task 7: Setup and capture skills, capability spike

**Files:**
- Create: `skills/em-ceremonies-setup/SKILL.md`, `skills/em-capture/SKILL.md`, `docs/ceremonies-capabilities.md`, `schedules/ceremonies-capture.md`
- Modify: `tests/test_skills.py`

**Interfaces:**
- Consumes the CLI commands from Tasks 1–6. Check exact flags with `uv run em <cmd> --help` before writing.
- `em-ceremonies-setup` steps:
  1. Confirm the team config exists in the data repo (Project 1's em-setup has run).
  2. Collect `bryan_email`, `manager_email`, notes sources, and the timezone from the team config.
  3. Create the Notion structure from spec §7.1 through the Notion connector: the eight databases, and one parent page per report titled "1:1 — <name>".
  4. Write all the ids into `<data>/config/ceremonies.yaml` with `uv run em ceremonies ...` (add a small `uv run em ceremonies set-notion KEY ID` and `set-parent PERSON PAGE_ID` command in this task if needed, with tests).
  5. Ask Bryan to share each parent page with that report, once, by hand.
  6. Run the capability spike: for each key in `CAPABILITY_KEYS`, follow `docs/ceremonies-capabilities.md` with a harmless test action, such as a test page under Bryan's own private parent, a Slack DM to himself, or a Gmail draft. Never send to anyone else. Record results with `uv run em ceremonies set-capability`.
  7. Finish with `uv run em data push`.
- `em-capture` steps:
  1. Fetch events ended in the last 24 h from Calendar, save them to a temp JSON file, and run `uv run em meetings classify --events ... --json`.
  2. Skip event ids already in Captured Meetings, unless Bryan asked to re-capture.
  3. Find the notes per spec §7.3, using the configured source. If there are none and the 07:00 cut-off of the next working day hasn't passed, leave the meeting for the next run. After the cut-off, add a "no notes" row.
  4. Load the relevant open items from the Action Items database (spec §7.4), and extract into the CaptureResult JSON shape.
  5. Run `uv run em ceremonies validate-capture`. If validation fails, record a question for Bryan rather than writing anything.
  6. Write the outputs per the spec §7.4 table. Shared-page agreed actions become pending Drafts rows (kind `shared_page_update`), never direct writes.
  7. Read the to-do states on the person's shared pages, and close items by `parse_tag`.
  8. Record the Captured Meetings row.
  9. Respect the capability flags, using the fallbacks in spec §7.12a.
- `schedules/ceremonies-capture.md` is the cloud prompt, run every 2 hours on weekdays at :37:
  - run `em-capture` non-interactively;
  - never send messages, create Linear tickets, or write to shared pages;
  - code repo read-only; only `uv run em data push` to the data repo, and only if config changed;
  - end with a summary of meetings captured, meetings waiting for notes, and questions.
- `docs/ceremonies-capabilities.md`: a table of the six capabilities, each with its test procedure and the spec §7.12a fallback.
- Every new skill carries a "Privacy rules" section repeating spec §8 rules 1–4 verbatim in substance.

- [ ] **Step 1: Write the failing tests** (extend `tests/test_skills.py`)

```python
NEW = ["em-ceremonies-setup", "em-capture", "em-prep", "em-brief", "em-approve"]

@pytest.mark.parametrize("name", ["em-ceremonies-setup", "em-capture"])
def test_new_skill_frontmatter_rules(name):
    text = (ROOT / f"skills/{name}/SKILL.md").read_text()
    fm = yaml.safe_load(text.split("---")[1]); assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", text)
    assert "## Privacy rules" in text and "200" in text

def test_capture_never_writes_shared_pages_directly():
    t = (ROOT / "skills/em-capture/SKILL.md").read_text().lower()
    assert "shared_page_update" in t and "validate-capture" in t and "captured meetings" in t

def test_capture_schedule_never_sends():
    t = (ROOT / "schedules/ceremonies-capture.md").read_text().lower()
    assert "never send" in t and "linear" in t and "uv run em" in t

def test_capabilities_doc_lists_all_keys():
    t = (ROOT / "docs/ceremonies-capabilities.md").read_text()
    assert all(k in t for k in CAPABILITY_KEYS)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_skills.py -v`. Expected: FAIL.
- [ ] **Step 3: Write** the skills, the doc and the schedule.
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite once.
- [ ] **Step 5: Commit** `feat: ceremonies setup and capture skills`.

---

### Task 8: Prep, brief and approve skills; brief schedule; setup docs

**Files:**
- Create: `skills/em-prep/SKILL.md`, `skills/em-brief/SKILL.md`, `skills/em-approve/SKILL.md`, `schedules/ceremonies-brief.md`
- Modify: `docs/setup.md` (Project 2 section), `tests/test_skills.py`

**Interfaces:**
- Consumes: Tasks 1–7 commands and the Notion structure.
- `em-prep`: the briefs per spec §7.6.
  - **Report 1:1:**
    - open items both ways;
    - growth topics with "last discussed";
    - "Metrics worth a look" from `uv run em person facts --person ID --json`, quoted verbatim and ordered by largest relative change (|current − previous_median| / previous_median, computed by the skill only for ordering, never shown as a number; ties are broken by fact id). The ramp flag is shown when set; nothing is shown when the status isn't `ok`.
    - "How they're doing" from the last 3 private notes, with dates;
    - their topics from the page.
  - **Manager 1:1:**
    - commitments both ways;
    - team highlights from `uv run em query` (metrics with signals in the latest period, DORA bands);
    - wins (Linear projects completed since the last manager 1:1);
    - risks.
  - **Retro:**
    - last retro's tickets with Linear status, stale after 2 retros;
    - recurring themes (at least `recurring_theme_min` in the last `recurring_theme_window` summaries);
    - related metrics via `theme_metric_areas`.
  - Briefs are saved to the Briefs database only.
- `em-brief` (07:00):
  1. Fetch today's and tomorrow's events and classify them.
  2. Run `em-prep` for today's meetings.
  3. Create tomorrow's 1:1 pages under each person's parent page. Use the template if configured, check the page's parent first, and fill Development focus automatically.
  4. Draft agenda reminders and nudges: `uv run em nudges due --items ... --today ... --json`, then write Drafts rows.
  5. Expire drafts older than `draft_expiry_working_days`.
  6. Write the Briefs page (spec §7.9) and send Bryan's self-DM.
- `em-approve`:
  - Show all pending Drafts (nudges, agenda reminders, Linear tickets, shared_page_update) as one numbered list.
  - Accept "send 1 and 3, skip 2", "edit 4: …", "assign 5 to sam", "done 3", "drop 5".
  - Send or create only what was approved in this session, then update the statuses.
  - Re-check the shared page's parent before writing.
  - Never act on drafts with status `expired`.
- `schedules/ceremonies-brief.md` is the cloud prompt for 07:00 on weekdays:
  - runs `em-brief` non-interactively;
  - its only outbound message is the self-DM to Bryan;
  - code repo read-only;
  - nothing is sent to others.
- `docs/setup.md` "Project 2" section:
  - connectors to add on claude.ai (Notion, Google Calendar, Google Drive, Gmail, Slack, Linear, Granola);
  - run `em-ceremonies-setup`;
  - share each report's parent page by hand;
  - recording consent and works-council note;
  - create the two cloud scheduled tasks (cron `CRON_TZ=<tz> 0 7 * * 1-5` and `CRON_TZ=<tz> 37 8-18/2 * * 1-5`);
  - never create them before setup is done.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("name", ["em-prep", "em-brief", "em-approve"])
def test_new_skill_frontmatter_rules(name): ...   # same assertions as Task 7

def test_approve_only_acts_on_explicit_approval():
    t = (ROOT / "skills/em-approve/SKILL.md").read_text().lower()
    assert "expired" in t and "current session" in t and "parent" in t

def test_prep_quotes_person_facts_verbatim():
    t = (ROOT / "skills/em-prep/SKILL.md").read_text()
    assert "uv run em person facts" in t and "never compute" in t.lower()

def test_brief_schedule_only_self_dm():
    t = (ROOT / "schedules/ceremonies-brief.md").read_text().lower()
    assert "self-dm" in t and "never send" in t

def test_every_new_skill_uses_uv_run_em():
    for n in NEW:
        for cmd in re.findall(r"`([^`]*\bem [a-z][^`]*)`", (ROOT / f"skills/{n}/SKILL.md").read_text()):
            assert cmd.startswith("uv run em ")
```

- [ ] **Step 2: Run** `uv run pytest tests/test_skills.py -v`. Expected: FAIL.
- [ ] **Step 3: Write** the skills, the schedule and the docs section.
- [ ] **Step 4: Run.** Expected: PASS. Then run the full suite and `claude plugin validate .`.
- [ ] **Step 5: Commit** `feat: prep, brief and approve skills; brief schedule; setup docs`.
