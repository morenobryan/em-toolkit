"""Spec section 9 privacy tests.

- With peers enabled and planted peer names, logins and values, nothing of them appears in the
  packet or signals JSON.
- Person signals and evidence never appear in any team-level output: the dashboard build, the
  planning page build or the stakeholder report.

Each test first checks that its canaries are really in the data, so a pass means they were kept
out, not that they were never there.
"""

import json
from datetime import date, timedelta

from typer.testing import CliRunner

from em.cli import app
from em.model import Issue, LinearUser
from em.people.availability import TimeOffCoverage
from em.people.config import PeopleConfig, StuckConfig, save_people, writable_people_path
from em.people.evidence import add_manual, new_entry, set_status, upsert_suggestions
from em.people.peers import level_ranges
from em.people.questions import SLIPPING_QUESTIONS, STUCK_QUESTIONS
from em.people.roles import LevelEntry, RoleChange
from em.store.jsonl import JsonlStore
from fixtures.peoplefix import synced
from fixtures.synth import TEAM_ID
from test_people_peers import CONFIG_DIR, NOW, ON, setup
from test_plan_page import NOW as PLAN_NOW
from test_plan_page import _data as plan_data

runner = CliRunner()

PEER_CANARIES = ("zed", "Zed", "Secretname", "lin-zed", "-login", "example.com", "1.75", '"p25"', '"p75"')


def _question_stems() -> list[str]:
    """The fixed text of every question template, before or after the issue key."""
    stems = [q for q in SLIPPING_QUESTIONS]
    for q in STUCK_QUESTIONS:
        stems += [part for part in q.split("{key}") if len(part.strip()) > 8]
    return stems


def test_peer_names_and_values_never_in_packet_or_signals(tmp_path):
    # Distinctive peer values: 7 and 9 items a week, 1.75-day cycle times, 4 PRs a week.
    reports = {"ada": ("L3", {"items": 3, "prs": 1, "reviews": 2})}
    peers = [(f"zed{i}", "L3", {"items": n, "cycle_days": 1.75, "prs": 4, "reviews": 3})
             for i, n in enumerate([7, 9, 7, 9, 7])]
    data, team, tstore, pstore, levels = setup(tmp_path, reports, peers)
    pstore.upsert([LinearUser(id="lin-zed0", name="Zed Secretname", email="zed@example.com")])
    synced(tstore, NOW)
    # Positive control: the peers are in the range, so their data was read.
    ranges = level_ranges(pstore, tstore, team, ON, tstore.load(LevelEntry), NOW)["L3"]
    assert ranges["items_per_available_week"]["status"] == "ok" and ranges["cycle_time_small"]["p25"] == 1.75

    base = ["--config", str(CONFIG_DIR), "--data", str(data), "--now", NOW.isoformat(), "--person", "ada"]
    packet = runner.invoke(app, ["person", "packet", *base, "--from", "2026-01-01", "--to", "2026-12-31", "--json"])
    assert packet.exit_code == 0, packet.output
    assert json.loads(packet.output)["peers"]["status"] == "ok"  # the comparison ran
    signals = runner.invoke(app, ["person", "signals", *base, "--json"])
    assert signals.exit_code == 0, signals.output
    for out in (packet.output, signals.output):
        for planted in PEER_CANARIES:
            assert planted not in out, planted


def test_person_data_never_in_team_outputs(tmp_path):
    data, team = plan_data(tmp_path)
    now = PLAN_NOW
    store = JsonlStore(data)
    # Person-signal data with planted canaries: evidence (accepted and suggested), role changes,
    # levels, time-off coverage and the people config.
    add_manual(store, "ada", date(2026, 11, 2), "delivery", "CANARY accepted evidence title",
               "https://notion.example/canary-accepted", accepted=True, now=now)
    sug = new_entry(person="bo", day=date(2026, 11, 3), theme="growth", kind="impact",
                    title="CANARY suggested evidence title", link="https://notion.example/canary-suggested",
                    source="manual", source_ref="canary", now=now)
    upsert_suggestions(store, [sug])
    set_status(store, sug.id, "suggested", now, note="CANARY private note")
    store.upsert([RoleChange(id="ada:canary", person="ada", on=date(2026, 6, 1), level="CANARY-LEVEL",
                             note="CANARY role note", recorded_at=now),
                  LevelEntry(id="github:canary-login", identity="github:canary-login", level="CANARY-LEVEL"),
                  TimeOffCoverage(id="calendar:ada:canary", person="ada", source="calendar",
                                  start=date(2026, 1, 1), end=date(2026, 12, 31), recorded_at=now)])
    save_people(PeopleConfig(stuck=StuckConfig(waiting_states=["CANARY-STATE"])), writable_people_path(data))
    # A long, quiet issue for ada, so a stuck signal exists to leak.
    started = now - timedelta(days=40)
    store.upsert([Issue(id="canary-issue", key="EXA-999", team_id=TEAM_ID, title="CANARY stuck issue",
                        assignee_id="lin-ada", state_id="state-in-progress", created_at=started,
                        started_at=started, updated_at=started)])

    base = ["--config", str(CONFIG_DIR), "--data", str(data), "--now", now.isoformat()]
    # Positive control: the person commands see the canaries.
    ev = runner.invoke(app, ["person", "evidence", "list", "--data", str(data), "--json"])
    assert "CANARY accepted evidence title" in ev.output and "CANARY private note" in ev.output
    stuck = runner.invoke(app, ["person", "stuck", *base, "--json"])
    assert stuck.exit_code == 0 and "EXA-999" in stuck.output

    outputs = {}
    site = tmp_path / "site"
    for name, args in (("dashboard", ["dashboard", "build", "--out", str(site / "health.html")]),
                       ("dashboard json", ["dashboard", "build", "--json"]),
                       ("planning", ["plan", "build", "--out", str(site / "planning.html")]),
                       ("planning json", ["plan", "build", "--json"]),
                       ("report", ["plan", "report", "--json"])):
        r = runner.invoke(app, [*args, *base])
        assert r.exit_code == 0, (name, r.output)
        outputs[name] = r.output
    outputs["dashboard page"] = (site / "health.html").read_text(encoding="utf-8")
    outputs["planning page"] = (site / "planning.html").read_text(encoding="utf-8")
    for name, text in outputs.items():
        for planted in ("CANARY", "canary", "long_and_quiet", "slipping.", *_question_stems()):
            assert planted not in text, (name, planted)
