import json
from datetime import UTC, datetime

import pytest

from em.ceremonies.config import load_ceremonies
from em.config import load_team
from em.demo.generate import generate
from em.demo.stories import OWN_TEAMS
from em.demo.world import build_team
from em.model import Issue
from em.people.config import load_people
from em.plan.config import load_planning
from em.runlog import last_success
from em.store.jsonl import JsonlStore

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)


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
    assert rows and all(r["computed_at"].startswith("2026-11-24T12:00:00") for r in rows)


def test_data_is_not_a_git_repo(built):
    assert not (built / "data" / ".git").exists()
