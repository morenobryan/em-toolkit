import json
import re
from pathlib import Path

import pytest
import yaml

from em.ceremonies.config import CAPABILITY_KEYS

ROOT = Path(__file__).resolve().parent.parent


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
             ROOT / "schedules/ceremonies-brief.md", ROOT / "docs/setup.md", ROOT / "docs/ceremonies-capabilities.md"]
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
    assert all(k in t for k in CAPABILITY_KEYS if k not in ("slack_dm_as_user", "gmail_send"))
    assert "ceremonies show --json" in t


def test_parent_page_check_and_per_person_closing_text():
    for rel in ("skills/em-capture/SKILL.md", "skills/em-ceremonies-setup/SKILL.md"):
        t = (ROOT / rel).read_text()
        assert "person_parent_pages" in t and "never rely on a person property" in t.lower(), rel
    t = (ROOT / "skills/em-capture/SKILL.md").read_text()
    assert "parent id" in t and "person_id" in t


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
    assert "Drafts also carry Source meeting (event id)" in step4 and "Question property" in step4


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
    assert "no stored target page id or parent id" in t


def test_brief_keeps_created_date_when_replacing_nudge_draft():
    assert "keep its original created date" in (ROOT / "skills/em-brief/SKILL.md").read_text()


def test_setup_docs_have_both_cron_strings():
    t = (ROOT / "docs/setup.md").read_text()
    assert "`CRON_TZ=<tz> 0 7 * * 1-5`" in t and "`CRON_TZ=<tz> 37 8-18/2 * * 1-5`" in t
    b = (ROOT / "schedules/ceremonies-brief.md").read_text()
    assert "0 7 * * 1-5" in b
