from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from em.config import (
    Person,
    load_catalogue,
    load_storage,
    load_team,
    load_teams,
    save_team,
)


def test_example_team_loads():
    t = load_team(Path("config/teams/example.yaml"))
    assert t.key == "example" and t.timezone == "Europe/Berlin"
    assert t.ramp.start_weight == 0.25 and t.ramp.days == 90
    assert len(t.people) == 5 and len(load_teams(Path("config/teams"))) == 1


def test_section_status_needs_review_propagates_from_entries(tmp_path):
    t = load_team(Path("config/teams/example.yaml"))
    assert t.section_status("repos") == "detected"
    t.repos[0].review.status = "needs_review"
    assert t.section_status("repos") == "needs_review"
    t.people[1].review.status = "needs_review"
    assert t.section_status("people") == "needs_review"
    assert t.section_status("cycles") == "detected"


def test_allocation_out_of_range_rejected():
    for bad in (1.5, 0):
        with pytest.raises(ValidationError):
            Person(id="a", name="A", team_start=date(2026, 1, 1), allocation=bad)


def test_save_team_round_trip_is_stable(tmp_path):
    t = load_team(Path("config/teams/example.yaml"))
    save_team(t, tmp_path / "t.yaml")
    first = (tmp_path / "t.yaml").read_bytes()
    save_team(load_team(tmp_path / "t.yaml"), tmp_path / "t.yaml")
    assert (tmp_path / "t.yaml").read_bytes() == first


def test_catalogue_params_defaults():
    c = load_catalogue(Path("config/metrics.yaml"))
    assert c.params.seed == 20261124 and c.params.mc_trials == 10000
    assert c.params.composition_threshold == 0.20
    assert "flow.cycle_time" in [m.id for m in c.metrics]
    with pytest.raises(KeyError):
        c.get("nope")


def test_storage_example_loads():
    s = load_storage(Path("config/storage.example.yaml"))
    assert s.owner == "your-company" and s.branch == "claude/data"
    assert s.local_path == Path("data")
