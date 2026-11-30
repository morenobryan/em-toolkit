import json
from datetime import UTC, date, datetime, timedelta

import pytest

from em.ceremonies.config import load_ceremonies
from em.config import load_team
from em.demo.generate import generate
from em.compute import build_context
from em.demo.stories import LONG_LEAVE_DAYS, OWN_TEAMS
from em.demo.world import build_team
from em.model import Issue, TimeOffCoverage
from em.ceremonies.capture import validate_capture_detail
from em.ceremonies.items import ActionItem
from em.dashboard_config import load_health_topics
from em.people.evidence import EvidenceEntry
from em.people.stuck import stuck_issues
from em.pipeline import load_config
from em.plan.timeoff import active_time_off
from em.workweek import load_holidays
from pydantic import TypeAdapter
from em.people.config import load_people
from em.plan.config import load_planning
from em.runlog import last_success
from em.store.jsonl import JsonlStore

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    base = tmp_path_factory.mktemp("sandbox")
    cfg = base / "cfg"
    cfg.mkdir()
    out = base / "demo"
    generate(out, 1, NOW, False, cfg)
    return out


def test_layout(built):
    assert sorted(p.name for p in built.iterdir()) == [".em-demo", "config", "data"]
    assert sorted(p.name for p in (built / "config").iterdir()) == ["dora_bands_2024.yaml", "health.yaml", "metrics.yaml"]
    assert sorted(p.stem for p in (built / "data/config/teams").glob("*.yaml")) == ["atl", "bor", "cob", "dun"]


def test_team_yaml_round_trips(built):
    for story in OWN_TEAMS:
        expected = build_team(story, 1, NOW).team
        assert load_team(built / "data/config/teams" / f"{story.key.lower()}.yaml") == expected


def test_planning_entries_are_team_scoped(built):
    cfg = load_planning(built / "config", built / "data")
    assert {tp.team for tp in cfg.projects} == {"ATL", "BOR", "COB", "DUN"}


def test_ceremonies_and_people_validate(built):
    c = load_ceremonies(built / "data/config/ceremonies.yaml")
    assert c.holidays == [] and c.team == "demo"
    load_people(built / "config", built / "data")


def test_store_loads_every_record(built):
    store = JsonlStore(built / "data")
    assert len(store.load(Issue)) == sum(len(build_team(s, 1, NOW).issues) for s in OWN_TEAMS)


def test_run_log_says_synced_at_now(built):
    assert last_success(JsonlStore(built / "data")) == {"linear": NOW, "github": NOW}


def test_metric_rows_exist_for_every_team(built):
    store = JsonlStore(built / "data")
    rows = [r for p in (built / "data/snapshots/metrics").glob("*.jsonl")
            for r in store.read_partition(f"snapshots/metrics/{p.name}").values()]
    assert {r["team"] for r in rows} >= {"ATL", "BOR", "COB", "DUN"}


def test_no_wall_clock_stamps(built):
    rows = [json.loads(line) for p in (built / "data/snapshots/metrics").glob("*.jsonl")
            for line in p.read_text().splitlines()]
    stamps = {r["computed_at"] for r in rows}  # now, or one of the weekly past snapshot times; never the wall clock
    allowed = {(NOW - timedelta(weeks=k)).strftime("%Y-%m-%dT%H:%M:%SZ") for k in range(7)}
    assert rows and stamps <= allowed and "2026-11-24T12:00:00Z" in stamps


def test_data_is_not_a_git_repo(built):
    assert not (built / "data" / ".git").exists()


def _rows(built, metric_id, team):
    store = JsonlStore(built / "data")
    return [r for p in (built / "data/snapshots/metrics").glob("*.jsonl")
            for r in store.read_partition(f"snapshots/metrics/{p.name}").values()
            if r["metric_id"] == metric_id and r["team"] == team]


def test_everyone_has_time_off_coverage(built):
    cov = JsonlStore(built / "data").load(TimeOffCoverage)
    assert {c.person for c in cov} == {p.id for s in OWN_TEAMS for p in s.people}


def test_long_leave_spans_the_next_sprint(built):
    off = [r for r in active_time_off(JsonlStore(built / "data")) if r.person == "roaming-albatross"]
    assert any(r.start <= TODAY + timedelta(days=14) <= r.end for r in off)
    assert any(r.start == TODAY + timedelta(days=LONG_LEAVE_DAYS[0]) for r in off)


def test_manual_time_off_and_role_change(built):
    off = active_time_off(JsonlStore(built / "data"))
    assert any(r.source == "manual" and r.person == "calm-heron" and r.note == "demo" for r in off)
    from em.people.roles import LevelEntry, RoleChange
    store = JsonlStore(built / "data")
    assert [c.level for c in store.load(RoleChange)] == ["L4"]
    assert {lv.identity for lv in store.load(LevelEntry)} >= {"github:keen-kestrel-demo"}
    assert len(store.load(LevelEntry)) == sum(len(s.people) for s in OWN_TEAMS)


def test_stuck_issue_reads_long_and_quiet(built):
    config, data = built / "config", built / "data"
    teams, catalogue, _ = load_config(config, data)
    team = next(t for t in teams if t.key == "DUN")
    store = JsonlStore(data)
    holidays = load_holidays(config, data)
    ctx = build_context(store, team, catalogue, NOW, {"linear": NOW, "github": NOW}, holidays)
    from em.people.config import PeopleConfig
    found = stuck_issues(ctx, store, PeopleConfig(), holidays, active_time_off(store), None,
                         coverage=store.load(TimeOffCoverage))
    assert [(s.person, s.level) for s in found if s.person == "still-starling"] == [("still-starling", "long_and_quiet")]


def test_captures_validate(built):
    cfg = load_ceremonies(built / "data/config/ceremonies.yaml")
    topics = load_health_topics(built / "config")
    assert len(topics) == 9
    for s in OWN_TEAMS:
        d = built / "data/ceremonies"
        items = TypeAdapter(list[ActionItem]).validate_json((d / f"{s.key.lower()}-action-items.json").read_text())
        files = sorted(d.glob(f"{s.key.lower()}-retro-2*.json"))
        assert len(files) == 6
        for f in files:
            raw = json.loads(f.read_text())
            validate_capture_detail(raw, items, cfg, topics, [p.id for p in s.people])
            assert len(raw["health_check"]) == 9
        for p in s.people:
            raw = json.loads((d / f"{s.key.lower()}-1on1-{p.id}.json").read_text())
            assert raw["meeting_type"] == "report_1on1" and raw["impact"]
            validate_capture_detail(raw, items, cfg, topics, [q.id for q in s.people])


def test_health_rows_cover_six_rounds(built):
    rows = _rows(built, "health_check.sustainable_pace", "COB")
    assert len({r["extras"]["rated_on"] for r in rows}) == 6
    assert max(rows, key=lambda r: r["extras"]["rated_on"])["value"] == 0


def test_strong_performer_has_a_rich_log(built):
    acc = [e for e in JsonlStore(built / "data").load(EvidenceEntry) if e.person == "keen-kestrel" and e.status == "accepted"]
    assert len(acc) >= 10 and {e.theme for e in acc} == {"delivery", "leadership", "collaboration", "growth"}


def test_overdue_items_per_team(built):
    for team, n in {"ATL": 0, "BOR": 4, "COB": 6, "DUN": 1}.items():
        latest = max(_rows(built, "followthrough.overdue_items", team), key=lambda r: r["period_start"])
        assert latest["value"] == n, team
    for team, n in {"ATL": 0, "BOR": 2, "COB": 3, "DUN": 0}.items():
        latest = max(_rows(built, "followthrough.stale_retro_tickets", team), key=lambda r: r["period_start"])
        assert latest["value"] == n, team


def test_ids_are_unique_and_private_files_live_in_data(built):
    ids = [i["id"] for s in OWN_TEAMS for i in json.loads((built / f"data/ceremonies/{s.key.lower()}-action-items.json").read_text())]
    assert len(ids) == len(set(ids))
