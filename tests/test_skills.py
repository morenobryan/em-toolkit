import json
import re
from pathlib import Path

import pytest
import yaml

from em.ceremonies.config import CAPABILITY_KEYS

ROOT = Path(__file__).resolve().parent.parent

TOPICS = ["Easy to release", "Health of codebase", "Suitable process", "Fun", "Sustainable pace",
          "Teamwork", "Support", "Mission", "Pawns or players"]


@pytest.mark.parametrize("name", ["em-setup", "em-sync", "em-metrics"])
def test_skill_frontmatter_and_no_agent_specific_tools(name):
    text = (ROOT / f"skills/{name}/SKILL.md").read_text()
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", text)


def test_codex_path_points_at_skills():
    assert (ROOT / ".agents/skills").resolve() == (ROOT / "skills").resolve()


def test_codex_manifests_have_required_fields():
    root = json.loads((ROOT / "plugin.json").read_text())
    compat = json.loads((ROOT / ".codex-plugin/plugin.json").read_text())
    assert root["$schema"].startswith("https://agent-plugins.org/schemas/") and "skills" not in root
    assert compat["skills"] == "./skills/" and "$schema" not in compat
    for k in ["displayName", "shortDescription", "longDescription", "developerName",
              "category", "capabilities", "composerIcon", "logo"]:
        assert k in compat["interface"]
    assert len(compat["interface"]["displayName"]) <= 30
    assert len(compat["interface"]["shortDescription"]) <= 30
    assert (ROOT / compat["interface"]["logo"]).is_file()


def test_claude_manifest():
    m = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
    assert m["name"] == "em-toolkit" and m["version"] == "0.1.0"


def test_metrics_skill_forbids_self_computation():
    t = (ROOT / "skills/em-metrics/SKILL.md").read_text().lower()
    assert "never compute" in t and "rank" in t


def test_schedule_and_setup_docs_exist():
    s = (ROOT / "schedules/sync.md").read_text()
    assert "em data pull" in s and "em run --json" in s and "em data push" in s
    d = (ROOT / "docs/setup.md").read_text()
    assert "7 8,10,12,14,16,18 * * 1-5" in d and "api.linear.app" in d


def _command_lines():
    files = [*ROOT.glob("skills/*/SKILL.md"), ROOT / "schedules/sync.md", ROOT / "schedules/ceremonies-capture.md",
             ROOT / "schedules/ceremonies-brief.md", ROOT / "docs/setup.md", ROOT / "docs/ceremonies-capabilities.md",
             ROOT / "docs/planning.md"]
    for f in files:
        for line in f.read_text().splitlines():
            for code in re.findall(r"`([^`]*)`", line):
                yield f, code


def test_team_config_goes_to_data_repo_not_main():
    # final finding 13 (Ruling R10): no instruction to commit team configs to the code repo.
    for rel in ("skills/em-setup/SKILL.md", "docs/setup.md"):
        t = (ROOT / rel).read_text()
        assert "to `main`" not in t, rel
        assert "data/config/teams/<key>.yaml" in t and "uv run em data push" in t, rel
    assert "--write config/teams" not in (ROOT / "skills/em-setup/SKILL.md").read_text()


def test_every_em_invocation_uses_uv_run():
    for f, code in _command_lines():
        for part in re.split(r"&&|\|\|", code):
            part = part.strip()
            assert not re.match(r"em\s", part), (f, code)


def test_partial_run_instruction_and_no_push_chain():
    sched = (ROOT / "schedules/sync.md").read_text()
    sync = (ROOT / "skills/em-sync/SKILL.md").read_text()
    for t in (sched, sync):
        assert "results, not errors" in t and "exit" in t
        assert "&& uv run em data push" not in t and "&& em data push" not in t
    assert "Always run" in sched and "Always run" in sync
    assert "never run `git push`" in sched.lower()
    assert "claude/data" in sched


NEW = ["em-ceremonies-setup", "em-capture", "em-prep", "em-brief", "em-approve"]


@pytest.mark.parametrize("name", ["em-ceremonies-setup", "em-capture", "em-prep", "em-brief", "em-approve"])
def test_new_skill_frontmatter_rules(name):
    text = (ROOT / f"skills/{name}/SKILL.md").read_text()
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", text)
    assert "## Privacy rules" in text and "200" in text


def test_capture_never_writes_shared_pages_directly():
    t = (ROOT / "skills/em-capture/SKILL.md").read_text().lower()
    assert "shared_page_update" in t and "validate-capture" in t and "captured meetings" in t
    assert "linear_ticket" in t and "--items" in t


def test_capture_schedule_never_sends():
    t = (ROOT / "schedules/ceremonies-capture.md").read_text().lower()
    assert "never send" in t and "linear" in t and "uv run em" in t


def test_capabilities_doc_lists_all_keys():
    t = (ROOT / "docs/ceremonies-capabilities.md").read_text()
    assert all(k in t for k in CAPABILITY_KEYS)


def test_setup_skill_runs_spike_for_every_key_and_records_it():
    t = (ROOT / "skills/em-ceremonies-setup/SKILL.md").read_text()
    assert "set-capability" in t and "docs/ceremonies-capabilities.md" in t
    assert "set-notion" in t and "set-parent" in t and "uv run em data push" in t


def test_capture_skill_states_every_fallback():
    t = (ROOT / "skills/em-capture/SKILL.md").read_text()
    assert all(k in t for k in CAPABILITY_KEYS if k not in ("slack_dm_as_user", "gmail_send", "slack_post_channel", "notion_write_page"))
    assert "ceremonies show --json" in t


def test_parent_page_check_and_per_person_closing_text():
    for rel in ("skills/em-capture/SKILL.md", "skills/em-ceremonies-setup/SKILL.md"):
        t = (ROOT / rel).read_text()
        assert "person_parent_pages" in t and "never rely on a person property" in t.lower(), rel
    t = (ROOT / "skills/em-capture/SKILL.md").read_text()
    assert "Target database id" in t and "person_id" in t


def test_linear_spike_requires_explicit_approval():
    t = (ROOT / "skills/em-ceremonies-setup/SKILL.md").read_text()
    assert "explicit approval" in t and "visible to the team" in t and "notify" in t
    assert "em-toolkit capability test, please ignore" in t and "no `retro` label" in t


def test_data_push_always_has_message():
    for f in [*ROOT.glob("skills/*/SKILL.md"), ROOT / "schedules/ceremonies-capture.md",
              ROOT / "schedules/ceremonies-brief.md", *ROOT.glob("docs/ceremonies*.md")]:
        for m in re.finditer(r"`uv run em data push([^`]*)`", f.read_text()):
            assert "-m " in m.group(1), (f, m.group(0))


def test_capture_uses_date_commands_and_idempotent_retry():
    t = (ROOT / "skills/em-capture/SKILL.md").read_text()
    assert "capture-window" in t and "notes-cutoff" in t and "waiting" in t.lower()
    assert "asked" in t and "source_event" in t


def test_setup_clears_seed_values_and_spikes_before_structure():
    t = (ROOT / "skills/em-ceremonies-setup/SKILL.md").read_text()
    assert "--unset" in t and "uv run em ceremonies check" in t and "set team" in t
    assert t.index("Run the capability spike") < t.index("Create the Notion structure")


def test_capture_schedule_checks_granola_from_cloud():
    t = (ROOT / "schedules/ceremonies-capture.md").read_text()
    assert "granola_search" in t and "set-capability" in t


def test_setup_step4_lists_source_meeting_and_question_properties():
    t = (ROOT / "skills/em-ceremonies-setup/SKILL.md").read_text()
    step4 = t[t.index("Create the Notion structure"):t.index("Record the ids")]
    assert "Source meeting (event id), Target page id and Target database id" in step4
    assert "Questions (a text property holding a numbered list" in step4 and "Questions open (a checkbox" in step4


def test_approve_only_acts_on_explicit_approval():
    t = (ROOT / "skills/em-approve/SKILL.md").read_text().lower()
    assert "expired" in t and "current session" in t and "parent" in t
    assert "person_parent_pages" in t and "notion_todo_blocks" in t and "linear_create_issue" in t
    assert "slack_dm_as_user" in t and "gmail_send" in t and "action items" in t


def test_prep_quotes_person_facts_verbatim():
    t = (ROOT / "skills/em-prep/SKILL.md").read_text()
    assert "uv run em person facts" in t and "never compute" in t.lower()
    assert "`order`" in t and "briefs database" in t.lower()


def test_brief_creates_pages_and_expires_drafts():
    t = (ROOT / "skills/em-brief/SKILL.md").read_text()
    assert "person_parent_pages" in t and "Development focus" in t and "next-working-day" in t
    assert "working-days-between" in t and "draft_expiry_working_days" in t
    assert "nudges due" in t and "self-DM" in t


def test_brief_schedule_only_self_dm():
    t = (ROOT / "schedules/ceremonies-brief.md").read_text().lower()
    assert "self-dm" in t and "never send" in t


def test_setup_docs_project2_section():
    t = (ROOT / "docs/setup.md").read_text()
    assert "CRON_TZ=<tz> 0 7 * * 1-5" in t and "CRON_TZ=<tz> 37 8-18/2 * * 1-5" in t
    assert "em-ceremonies-setup" in t and "works council" in t.lower() and "Granola" in t


def test_every_new_skill_uses_uv_run_em():
    for n in NEW:
        for cmd in re.findall(r"`([^`]*\bem [a-z][^`]*)`", (ROOT / f"skills/{n}/SKILL.md").read_text()):
            assert cmd.startswith("uv run em "), (n, cmd)


def test_dates_come_from_em_commands():
    for n in ("em-brief", "em-approve", "em-prep"):
        t = (ROOT / f"skills/{n}/SKILL.md").read_text()
        assert "uv run em ceremonies today" in t, n
    for n in ("em-brief", "em-approve"):
        assert "uv run em ceremonies local-date --at" in (ROOT / f"skills/{n}/SKILL.md").read_text(), n
    assert "Today is the local date" not in (ROOT / "skills/em-brief/SKILL.md").read_text()


def test_self_dm_is_counts_and_link_only():
    t = (ROOT / "skills/em-brief/SKILL.md").read_text()
    assert "only counts" in t and "no names, item text, observations or brief content" in t


def test_prep_overdue_comes_from_nudges_due():
    t = (ROOT / "skills/em-prep/SKILL.md").read_text()
    assert "uv run em nudges due" in t and "bryan_owned" in t and "still open after 2 retros" in t
    assert "past their retro" not in t


def test_approve_manual_delivery_stays_approved_and_refuses_missing_ids():
    t = (ROOT / "skills/em-approve/SKILL.md").read_text()
    assert "confirms in the session" in t and "stays `approved`" in t
    assert "no stored Target page id or Target database id (the target is unset), refuse it" in t


def test_brief_keeps_created_date_when_replacing_nudge_draft():
    assert "keep its original created date" in (ROOT / "skills/em-brief/SKILL.md").read_text()


def test_setup_docs_have_both_cron_strings():
    t = (ROOT / "docs/setup.md").read_text()
    assert "`CRON_TZ=<tz> 0 7 * * 1-5`" in t and "`CRON_TZ=<tz> 37 8-18/2 * * 1-5`" in t
    b = (ROOT / "schedules/ceremonies-brief.md").read_text()
    assert "0 7 * * 1-5" in b


# ------------------------------------------------------------ final review (P12-P16)

def _skill(name):
    return (ROOT / f"skills/{name}/SKILL.md").read_text()


FIVE = ["em-ceremonies-setup", "em-capture", "em-prep", "em-brief", "em-approve"]


def test_f1_inline_one_on_one_db_per_report():
    s = _skill("em-ceremonies-setup")
    assert "uv run em ceremonies set-one-on-one-db <person-id> <database-id>" in s
    assert "create one inline database titled \"1:1 Pages\"" in s
    assert "create an inline database inside Bryan's own private test page" in s
    caps = (ROOT / "docs/ceremonies-capabilities.md").read_text()
    assert "create an inline database titled \"em spike\"" in caps
    b = _skill("em-brief")
    assert "Look in that database for a row whose Calendar event id is this event id" in b
    assert "never create a duplicate row" in b
    for n in FIVE:
        t = _skill(n)
        assert "it is a row of that person's configured `person_one_on_one_dbs` database" in t, n
        assert "this database's parent is that person's configured `person_parent_pages` entry" in t, n


def test_f2_agreed_actions_reach_next_page_and_third_parties_filtered():
    c = _skill("em-capture")
    assert "Its target is the held meeting's row" in c and "If no such row exists, leave both empty" in c
    b = _skill("em-brief")
    assert "write ONE pending Draft of kind `shared_page_update` for the new page" in b
    assert "has an unset target (empty Target page id), set its Target page id to the new row" in b
    assert "Source meeting left empty, because its items come from several meetings" in b
    a = _skill("em-approve")
    assert "(the target is unset), refuse it, leave it `pending`" in a
    for n in ("em-capture", "em-brief", "em-approve"):
        assert "Items owned by a `team_member`, `other` or the `manager` never" in _skill(n), n


def test_f3_ids_from_notion_unique_id_never_invented():
    s = _skill("em-ceremonies-setup")
    assert "ID (a Notion Unique ID property with prefix `A`" in s
    c = _skill("em-capture")
    assert "read its ID back from Notion and use only that id" in c and "never invent or predict an id" in c
    assert "new items carry no id: Notion assigns it" in c
    assert "Read the new row's ID back from Notion; never invent an id" in _skill("em-approve")


def test_f4_approved_drafts_wait_for_confirmation_and_are_not_renudged():
    a = _skill("em-approve")
    assert "**Waiting for your confirmation**: every Draft with status `approved`" in a
    assert "\"sent N\" on a line waiting for confirmation" in a and "\"cancel N\" on a line waiting" in a
    b = _skill("em-brief")
    assert "leave out every item already in an `approved` nudge Draft" in b
    assert "the waiting-for-confirmation count: the number of Drafts with status `approved`" in b


def test_f5_only_nudges_and_agenda_reminders_expire():
    for n in ("em-brief", "em-approve"):
        t = _skill(n)
        assert "`nudge`, `agenda_reminder` and `stakeholder_update` Drafts expire" in t, n
        assert "Only `nudge`" not in t, n
        assert "`linear_ticket` and `shared_page_update` Drafts never expire" in t, n
    assert "each with its age in working days" in _skill("em-brief")
    sched = (ROOT / "schedules/ceremonies-brief.md").read_text()
    assert "only those two kinds" not in sched
    assert "nudge, agenda-reminder and stakeholder-update drafts" in sched
    assert "`linear_ticket` and `shared_page_update` drafts never expire" in sched


def test_f6_questions_stored_and_resolved():
    s = _skill("em-ceremonies-setup")
    assert "Result with exactly five options (ok, no notes, asked, waiting, skipped)" in s
    c = _skill("em-capture")
    assert "write them to the row's Questions as a numbered list" in c and "tick Questions open" in c
    assert "Skip any with result `ok` or `skipped`" in c
    a = _skill("em-approve")
    for phrase in ("\"yes N\" on a question", "\"no N\" on a question", "\"skip N\" on a no-notes meeting",
                   "\"paste N\" on a no-notes meeting", "hand over to the `em-capture` skill",
                   "is removed from its row's Questions list"):
        assert phrase in a, phrase
    assert "uv run em ceremonies validate-capture --file <result.json> --items <open_items.json> --json" in a
    b = _skill("em-brief")
    assert "rows with result `skipped` are never listed" in b and "rows with Questions open ticked" in b


def test_f8_capture_schedule_has_no_send_capable_connectors():
    cap = (ROOT / "schedules/ceremonies-capture.md").read_text()
    assert "Connectors enabled: only Google Calendar, Notion, Granola and Google Drive" in cap
    assert "No Slack, Gmail or Linear" in cap
    brief = (ROOT / "schedules/ceremonies-brief.md").read_text()
    assert "Slack (used only for Bryan's DM to himself) and Linear (read-only" in brief and "No Gmail." in brief
    d = (ROOT / "docs/setup.md").read_text()
    assert "Connectors: only Google Calendar, Notion, Granola and Google Drive" in d and "No Gmail." in d
    assert "The brief never uses Gmail" in _skill("em-brief")


def test_f9_previous_working_day_for_dailies():
    b = _skill("em-brief")
    assert "uv run em ceremonies previous-working-day --date <today> --json" in b
    assert "blockers from the previous working day's dailies" in b and "yesterday" not in b.lower()


def test_f10_brief_turns_past_cutoff_waiting_into_no_notes():
    b = _skill("em-brief")
    assert "For every Captured Meetings row with result `waiting`" in b
    assert "uv run em ceremonies is-past --at <cutoff> --json" in b


def test_f11_first_try_and_is_past_from_em():
    c = _skill("em-capture")
    assert "returns `first_try_at`" in c and "uv run em ceremonies is-past --at <first_try_at> --json" in c
    assert "uv run em ceremonies is-past --at <cutoff> --json" in c
    assert "at least `capture.first_try_minutes` minutes ago" not in c


def test_f12_schedule_crons_match_setup_doc():
    d = (ROOT / "docs/setup.md").read_text()
    for f, cron in (("ceremonies-brief.md", "CRON_TZ=<tz> 0 7 * * 1-5"),
                    ("ceremonies-capture.md", "CRON_TZ=<tz> 37 8-18/2 * * 1-5")):
        assert f"`{cron}`" in (ROOT / "schedules" / f).read_text() and f"`{cron}`" in d, f


def test_f13_capability_results_live_in_data_repo_config():
    d = (ROOT / "docs/setup.md").read_text()
    assert "results in `docs/ceremonies-capabilities.md`" not in d
    assert "the results are recorded only in the data-repo config" in d


def test_f14_one_pending_nudge_per_person():
    assert "Keep at most one pending nudge Draft per person" in _skill("em-brief")


def test_f15_agenda_reminder_once_per_event_and_no_contact():
    b = _skill("em-brief")
    assert "no `agenda_reminder` Draft that is not `expired` (pending, approved, sent or skipped)" in b
    assert "list it for Bryan with the note `no_contact`" in b


def test_f16_recapture_updates_items_in_place():
    c = _skill("em-capture")
    assert "Action Items are updated in place, never deleted and recreated" in c
    assert "replace only `pending` Drafts of this event" in c
    assert "delete and recreate" not in c.replace("never deleted and recreated", "")


def test_f17_prep_labels_units():
    assert "\"per week (mean of the last N weeks)\" with N = `n_current`" in _skill("em-prep")


def test_f18_done_and_drop_take_item_ids():
    a = _skill("em-approve")
    assert "\"done A12\" / \"drop A12\"" in a and "These take item ids, never list numbers" in a
    assert "\"done 3\" / \"drop 5\"" not in a and "\"done N\"" not in a
    assert "(\"done A12\", \"drop A12\")" in (ROOT / "docs/ceremonies-capabilities.md").read_text()


def test_skills_share_vocabulary():
    # Draft kinds, statuses and Captured Meetings results are named the same everywhere.
    s = _skill("em-ceremonies-setup")
    assert "nudge, agenda_reminder, linear_ticket, shared_page_update" in s
    assert "pending / approved / sent / skipped / expired" in s
    for n in ("em-capture", "em-brief", "em-approve"):
        t = _skill(n)
        assert "Target page id" in t and "Target database id" in t, n
        assert "Question property" not in t and "parent id" not in t, n


# ------------------------------------------------------------ Project 3: health dashboard

@pytest.mark.parametrize("name", ["em-health-setup", "em-health"])
def test_health_skill_rules(name):
    t = _skill(name)
    fm = yaml.safe_load(t.split("---")[1])
    assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", t)
    for cmd in re.findall(r"`([^`]*\bem [a-z][^`]*)`", t):
        assert cmd.startswith("uv run em "), (name, cmd)
    assert "visible only to Bryan" in t and "never share" in t.lower()


def test_health_skill_never_computes():
    t = _skill("em-health").lower()
    assert "uv run em dashboard build --json" in t and "never compute" in t and "team's own rating" in t
    assert "address first" in t and "republish: manual" in t


def test_health_setup_flow_and_privacy():
    t = _skill("em-health-setup")
    assert "uv run em dashboard build --out" in t and "uv run em dashboard set-url" in t
    assert "uv run em dashboard set-republish manual" in t and "docs/health-check.md" in t
    assert "uv run em data push -m" in t and "private" in t and "no runtime capabilities" in t
    assert "/tmp/" not in t and "Never edit `dashboard.yaml` by hand" in t


def test_capture_health_check_rules():
    t = _skill("em-capture").lower()
    assert "em dashboard health-check" in t and "never infer a rating" in t
    assert "uv run em dashboard show-config --json" in t and "--rated-on" in t


def test_sync_schedule_builds_and_never_sends():
    t = (ROOT / "schedules/sync.md").read_text().lower()
    assert "em dashboard build" in t and "em dashboard followthrough" in t and "never send" in t
    assert "`republish` is `manual`" in t and "never write to notion or linear" in t and "/tmp/" not in t


def test_health_check_doc_lists_all_topics():
    t = (ROOT / "docs/health-check.md").read_text()
    assert all(topic in t for topic in TOPICS) and "not a validated" in t.lower()


def test_setup_docs_project3_section():
    t = (ROOT / "docs/setup.md").read_text()
    assert "Project 3" in t and "em-health-setup" in t and "docs/health-check.md" in t


def _resolves(words):
    from typer.testing import CliRunner

    from em.cli import app
    r = CliRunner().invoke(app, [*words, "--help"])
    return r.exit_code == 0 and "Usage" in r.output


HEALTH_FILES = ["skills/em-health-setup/SKILL.md", "skills/em-health/SKILL.md", "skills/em-capture/SKILL.md",
                "schedules/sync.md", "docs/setup.md"]


@pytest.mark.parametrize("rel", HEALTH_FILES)
def test_every_em_command_resolves_to_a_real_command(rel):
    seen = 0
    for code in re.findall(r"`(uv run em [^`]*)`", (ROOT / rel).read_text()):
        words = [w for w in code.split()[3:] if not w.startswith(("-", "<", "["))][:2]
        if not words:
            continue
        seen += 1
        assert _resolves(words), (rel, code)
    assert seen


def test_sync_schedule_order_and_guards():
    t = (ROOT / "schedules/sync.md").read_text()
    order = [t.index(x) for x in ("`uv run em dashboard followthrough", "`uv run em dashboard build --out",
                                  "republish the temp page", "Always run `uv run em data push")]
    assert order == sorted(order)
    assert "non-empty" in t or "missing or empty" in t
    assert "dashboard not set up; run em-health-setup" in t and "Delete all temp files" in t
    assert "retros_since_created" in t and "strictly after" in t and "notion.retro_summaries" in t
    assert "retro.label" in t and "`owner_kind`" in t and "`source_event`" in t


def test_setup_order_and_republish_target_and_direct_entry():
    d = (ROOT / "docs/setup.md").read_text()
    p3 = d[d.index("## Project 3"):]
    assert p3.index("Update the sync schedule first") < p3.index("Run `em-health-setup`")
    s = _skill("em-health-setup")
    assert s.index("schedules/sync.md") < s.index("run the sync schedule once")
    h = _skill("em-health")
    assert "`artifact_url`" in h and "no runtime capabilities" in h and "em-capture" in h
    assert "Entering a health check directly" in _skill("em-capture")


def test_health_check_rows_are_pushed_after_capture():
    # A1: a recorded health check must reach the data repo, in both capture paths and the schedule.
    t = _skill("em-capture")
    for section in (t[t.index("retro health check"):t.index("\n9. ")],
                    t[t.index("## Entering a health check directly"):t.index("## Rules")]):
        hc = section.index("uv run em dashboard health-check")
        push = section.find('uv run em data push -m "capture: health check', hc)
        assert push > hc, section
    sched = (ROOT / "schedules/ceremonies-capture.md").read_text()
    step5 = sched[sched.index("\n5. "):sched.index("\n6. ")]
    assert "health check was recorded" in step5 and "uv run em data push -m" in step5


def test_sync_followthrough_failure_never_blocks_build_or_republish():
    # A3(a) / Ruling Q9: only a failed or empty build skips the republish.
    t = (ROOT / "schedules/sync.md").read_text()
    steps = {n: t[t.index(f"   {n}. "):] for n in range(1, 7)}
    for n in (1, 2, 3):
        s = steps[n][:steps[n].index(f"   {n + 1}. ")]
        assert not re.search(r"skip[^.;]*4\.[45]", s), (n, s)
        assert "steps 4.4 to 4.6 still run" in s, (n, s)
    build = steps[4][:steps[4].index("   5. ")]
    assert "skip 4.5" in build and "missing or empty" in build
    assert "half-done" not in t
    assert "Whatever the status, also name every failed or skipped dashboard step" in t
    d = (ROOT / "docs/setup.md").read_text()
    p3 = d[d.index("## Project 3"):]
    assert "still builds and republishes" in p3 and "grey" in p3


# ------------------------------------------------------------ Project 4: planning

PLAN_SKILLS = ["em-plan-setup", "em-plan", "em-plan-update"]


@pytest.mark.parametrize("name", PLAN_SKILLS)
def test_plan_skill_frontmatter_rules(name):
    text = _skill(name)
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", text)
    assert "## Privacy rules" in text


def test_plan_skill_never_computes():
    t = _skill("em-plan")
    assert "never compute" in t.lower() and "uv run em plan" in t
    assert "uv run em capacity pto add" in t and "--out-days" in t and "--cut" in t


def test_update_skill_rules():
    t = _skill("em-plan-update")
    assert "never a single date" in t.lower() and "Drafts database" in t and "data as of" in t
    assert "`mvp.chance`" in t and "uv run em plan report --json" in t
    # Ruling Q16: quote tracked_chance, and the MVP lists (MVP issues only).
    d = (ROOT / "docs/planning.md").read_text()
    for doc in (t, d):
        assert "`tracked_chance`" in doc and "`mvp.will`" in doc and "`mvp.at_risk`" in doc


def test_sync_plan_steps_order_and_limits():
    t = (ROOT / "schedules/sync.md").read_text()
    order = [t.index(x) for x in ("`uv run em plan snapshot`", "`uv run em plan build --out",
                                  "republish the planning page", "Always run `uv run em data push")]
    assert order == sorted(order)
    assert t.index("`uv run em dashboard build --out") < t.index("`uv run em capacity pto import")
    assert "--source calendar" in t and "read-only" in t
    assert "--people <id,id,...>" in t and "calendars were actually read" in t  # Ruling Q17
    # The snapshot runs before the dashboard build, also with nothing tracked, so the
    # projects-at-risk tile is current (or says "No tracked projects").
    assert t.index("`uv run em plan snapshot`") < t.index("`uv run em dashboard build --out")
    assert "No tracked projects" in t
    assert "never write to Notion or Linear" in t.lower() or "never write to notion or linear" in t.lower()
    assert "never send" in t.lower() and "planning not set up; run em-plan-setup" in t


def test_brief_drafts_update_on_weekday():
    s = (ROOT / "schedules/ceremonies-brief.md").read_text()
    assert "uv run em plan update-due --json" in s and "`due` is true" in s and "`week`" in s
    assert "em-plan-update" in s and "update.weekday" not in s
    b = _skill("em-brief")
    assert "uv run em plan flags --json" in b and "Projects" in b


def test_approve_and_setup_know_stakeholder_updates():
    a = _skill("em-approve")
    assert "stakeholder_update" in a and "slack_post_channel" in a and "notion_write_page" in a
    s = _skill("em-ceremonies-setup")
    assert "stakeholder_update" in s and "Slack channel" in s and "Notion page" in s
    d = (ROOT / "docs/ceremonies-capabilities.md").read_text()
    assert "slack_post_channel" in d and "notion_write_page" in d
    assert "docs/planning.md" in (ROOT / "docs/setup.md").read_text()


def test_update_skill_gates_on_update_due():
    t = _skill("em-plan-update")
    assert "uv run em plan update-due --json" in t and "`week`" in t and "`due`" in t
    assert "uv run em sync --full-history" in _skill("em-plan-setup")
    assert "sync --full-history` once" in _skill("em-plan-setup") and "--team" not in _skill("em-plan-setup").split("em sync --full-history")[1].split("\n")[0]
    assert "--team <KEY>` when several teams are configured" in _skill("em-brief")


# ------------------------------------------------------------ Project 5: person signals

PERSON_SKILLS = ["em-person-setup", "em-person-evidence", "em-person-packet"]
PERSON_FILES = [f"skills/{n}/SKILL.md" for n in PERSON_SKILLS] + [
    "skills/em-prep/SKILL.md", "skills/em-capture/SKILL.md", "schedules/sync.md", "docs/setup.md"]


@pytest.mark.parametrize("name", PERSON_SKILLS)
def test_person_skill_frontmatter_rules(name):
    text = _skill(name)
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", text)
    assert "## Privacy rules" in text and "shared page" in text and "claude.ai page" in text


@pytest.mark.parametrize("rel", PERSON_FILES)
def test_person_commands_resolve_with_their_subcommand(rel):
    seen = 0
    for code in re.findall(r"`(uv run em person [^`]*)`", (ROOT / rel).read_text()):
        words = [w for w in code.split()[4:] if not w.startswith(("-", "<", "[", "'", '"'))]
        words = words[:2] if words and words[0] in ("evidence", "peers", "levels") else words[:1]
        if not words or words[0] in ("on", "off"):
            continue
        seen += 1
        assert _resolves(["person", *words]), (rel, code)
    assert seen


def test_prep_worth_asking_rules():
    t = _skill("em-prep")
    assert "Worth asking about" in t and "Briefs database" in t
    assert "never" in t and "shared page" in t
    assert "uv run em person signals --person" in t and "Omit the whole section" in t
    assert "uv run em person evidence list --person <ID> --status suggested --json" in t
    assert "new evidence suggestions" in t and "context only" in t
    assert "`slipping.facts` exactly as given" in t and "working days" in t
    assert "no top-level status" in t


def test_packet_skill_rules():
    t = _skill("em-person-packet")
    assert "adds no claims" in t and "links" in t and "Kind `calibration`" in t
    assert "uv run em person packet --person" in t and "Briefs database" in t
    assert "`note` exactly as given" in t and "`window.from` to `window.to`" in t and "`unknown_weeks`" in t


def test_capture_impact_rules():
    t = _skill("em-capture")
    assert "never the quote" in t and "evidence import --source manual" in t
    assert 'uv run em data push -m "capture: impact' in t and "Private Notes" in t


def test_sync_person_steps_and_limits():
    t = (ROOT / "schedules/sync.md").read_text()
    assert "8 weeks back" in t
    order = [t.index(x) for x in ("`uv run em person evidence find`", "docs_locations",
                                  "`uv run em person evidence import --source design_docs --file",
                                  "`uv run em person peers sync`", "Always run `uv run em data push")]
    assert order == sorted(order)
    assert "peers.enabled" in t and "Delete all temp files" in t and "read-only" in t
    assert "Notion page id or Drive file id" in t
    assert "never write to Notion or Linear" in t and "Never send messages" in t


def test_setup_skill_covers_every_setting():
    t = _skill("em-person-setup")
    for x in ("levels set", "levels import", "evidence.sources.<source> on", "evidence.docs_locations",
              "stuck.waiting_states", "peers enable --approved-on", "works council", "person forget",
              "levels remove", "--identity", "no comment data"):
        assert x in t, x


def test_person_signals_doc_caveats():
    t = (ROOT / "docs/person-signals.md").read_text()
    assert "counts only the person's own activity" in t and "Review requests are not counted" in t
    assert "no requester" in t and "forget" in t and "Never rank" in t
    assert "Project 5" in (ROOT / "docs/setup.md").read_text()


def test_time_off_import_does_not_depend_on_tracked_projects():
    t = (ROOT / "schedules/sync.md").read_text()
    i1 = t.index("   1. Time-off import (read-only).")
    i2 = t.index("   2. Run `uv run em plan show-config --json`")
    step1 = t[i1:i2]
    assert "uv run em capacity pto import" in step1 and "--people" in step1 and "8 weeks back" in step1
    assert "no project is tracked" not in step1 and "plan show-config" not in step1
    step2 = t[i2:t.index("   3. Run `uv run em plan build")]
    assert "no project is tracked, skip 5.2 to 5.4" in step2 and "plan snapshot" in step2
    assert "Step 5.1 always runs" in t


# ------------------------------------------------------------ Project 6: cross-team comparison

COMPARE_SKILLS = ["em-compare-setup", "em-compare"]
COMPARE_FILES = [f"skills/{n}/SKILL.md" for n in COMPARE_SKILLS] + ["schedules/sync.md", "docs/setup.md",
                                                                    "docs/compare.md"]


@pytest.mark.parametrize("name", COMPARE_SKILLS)
def test_compare_skill_frontmatter_rules(name):
    text = _skill(name)
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", text)
    assert "## Privacy rules" in text
    for cmd in re.findall(r"`([^`]*\bem [a-z][^`]*)`", text):
        assert cmd.startswith("uv run em "), (name, cmd)


@pytest.mark.parametrize("rel", COMPARE_FILES)
def test_compare_commands_resolve_with_their_subcommand(rel):
    seen = 0
    for code in re.findall(r"`(uv run em compare [^`]*)`", (ROOT / rel).read_text()):
        words = [w for w in code.split()[4:] if not w.startswith(("-", "<", "[", "'", '"'))][:1]
        if not words:
            continue
        seen += 1
        assert _resolves(["compare", *words]), (rel, code)
    assert seen


def test_compare_skill_never_names_teams():
    t = _skill("em-compare")
    assert "never name" in t.lower() and "uv run em compare report --json" in t
    assert "never compute" in t.lower() and "n_teams" in t
    assert "per-person" in t.lower()


def test_compare_schedule_and_answer_skill_never_use_compare_show_config():
    for rel in ("schedules/sync.md", "skills/em-compare/SKILL.md"):
        assert "compare show-config" not in (ROOT / rel).read_text(), rel
    assert "uv run em compare status --json" in _skill("em-compare-setup")


def test_setup_requires_approval_before_enable():
    full = _skill("em-compare-setup")
    t = full.split("---", 2)[2]  # the body, after the frontmatter
    hr = t.index("HR and, where one applies, the works council")
    assert hr < t.index("explicitly confirms") < t.index("`uv run em compare enable --approved-on")
    assert "HR" in t and "works council" in t.lower()
    assert t.index("works council") < t.index("`uv run em compare enable --approved-on")
    assert t.index("`uv run em compare enable --approved-on") < t.index("`uv run em compare add-team")
    assert "explicitly confirms" in t and "--note" in t
    assert "refuses before approval" in t
    # the page is built outside both repos, published private with no capabilities, and shared by Bryan.
    assert "outside the code repo and the data repo" in t and "no runtime capabilities" in t
    assert t.index("`uv run em compare build-vp --out") < t.index("`uv run em compare set-url")
    assert "shares the link with the VP himself" in t
    assert "never named" in t.lower() and "pseudonymous, not anonymous" in t
    assert "author" in t and "paths" in t and "unsupported" in t
    assert "`uv run em compare confirm" in t and "--shared-repo" in t and "`uv run em compare sync`" in t
    assert t.index("`uv run em compare sync`") < t.index("`uv run em compare build-vp --out")
    assert 'uv run em data push -m "compare:' in t


def test_sync_compare_steps_order_and_limits():
    t = (ROOT / "schedules/sync.md").read_text()
    order = [t.index(x) for x in ("`uv run em compare sync`", "`uv run em compare snapshot`",
                                  "`uv run em compare build-vp --out", "republish the VP page",
                                  "Always run `uv run em data push")]
    assert order == sorted(order)
    # after the person-signal steps, so after planning too
    assert t.index("`uv run em person evidence find`") < t.index("`uv run em compare sync`")
    assert "`uv run em compare status --json`" in t and "vp_page.artifact_url" in t
    s7 = t[t.index("7. Whatever happened before, do the comparison steps"):t.index("8. Always run")]
    assert "skip 7.2 and 7.3; still do 7.4" in s7 and "7.5" not in s7
    # each guard separately
    s72 = s7[s7.index("   2. "):s7.index("   3. ")]
    s73 = s7[s7.index("   3. "):s7.index("   4. ")]
    assert "missing or empty" in s72 and "skip 7.3" in s72  # failed or empty build skips the republish
    assert "If `artifact_url` is null, skip the republish and say \"VP page not set up; run em-compare-setup\"" in s73
    assert "If `republish` is `manual`, skip the republish (the summary says it is manual)" in s73
    assert "also runs when comparison is off" in s72 and "ours only" in s72  # disabled still republishes ours-only
    assert "If the republish is refused, name this step as failed" in s73
    assert "Delete all temp files" in t
    assert "never write to Notion or Linear" in t and "Never send messages" in t
    assert "read-only" in t


def test_only_compare_setup_uses_sync_detail():
    """I-7: raw sync errors can name repos; only em-compare-setup (with Bryan present) uses --detail."""
    for rel in ("schedules/sync.md", "skills/em-compare/SKILL.md"):
        assert "--detail" not in (ROOT / rel).read_text(), rel
    setup = _skill("em-compare-setup")
    assert "`uv run em compare sync --detail`" in setup and "only" in setup[setup.index("--detail") - 300:]


def test_compare_docs_state_github_only_teams_are_deferred():
    """Ruling C17: add-team needs a readable Linear team."""
    for rel in ("docs/compare.md", "skills/em-compare-setup/SKILL.md"):
        t = (ROOT / rel).read_text()
        assert "GitHub-only comparison teams are not supported yet" in t, rel


def test_schedules_never_use_the_detail_option():
    """--detail prints raw error text (other teams' ids and repos); unattended schedules must not ask for it."""
    for path in sorted((ROOT / "schedules").glob("*.md")):
        assert "--detail" not in path.read_text(), path.name


def test_packet_skill_quotes_a_never_synced_data_as_of():
    t = _skill("em-person-packet")
    assert "`never`" in t and "data never synced" in t


def test_setup_skill_peers_sync_failure_and_detail():
    t = _skill("em-person-setup")
    assert "Exit code 1 or 2 means the sync failed" in t and "`--detail`" in t and "while Bryan is present" in t
