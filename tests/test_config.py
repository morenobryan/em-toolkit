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


# ---------------------------------------------------------------- final finding 6


def _yaml_with(src: str, tmp_path, edit) -> Path:
    import yaml
    data = yaml.safe_load(Path(src).read_text())
    edit(data)
    out = tmp_path / Path(src).name
    out.write_text(yaml.safe_dump(data, sort_keys=False))
    return out


@pytest.mark.parametrize("edit", [
    lambda d: d.update(backfil_months=6),                       # top-level typo
    lambda d: d["incidents"].update(use_revert=False),          # nested typo
    lambda d: d["people"][0].update(alocation=0.5),             # list-item typo
    lambda d: d["repos"][0]["review"].update(stauts="confirmed"),
])
def test_team_config_typo_raises(tmp_path, edit):
    with pytest.raises(ValidationError):
        load_team(_yaml_with("config/teams/example.yaml", tmp_path, edit))


def test_catalogue_and_storage_typo_raises(tmp_path):
    with pytest.raises(ValidationError):
        load_catalogue(_yaml_with("config/metrics.yaml", tmp_path, lambda d: d["params"].update(mc_trails=5)))
    with pytest.raises(ValidationError):
        load_catalogue(_yaml_with("config/metrics.yaml", tmp_path,
                                  lambda d: d["metrics"][0].update(cross_team=True)))
    with pytest.raises(ValidationError):
        load_storage(_yaml_with("config/storage.example.yaml", tmp_path, lambda d: d.update(brnach="x")))


def test_all_shipped_configs_load():
    for p in sorted(Path("config/teams").glob("*.yaml")):
        load_team(p)
    load_catalogue(Path("config/metrics.yaml"))
    load_storage(Path("config/storage.example.yaml"))


def test_person_level_optional():
    p = Person(id="a", name="A", team_start=date(2026, 1, 1))
    assert p.level is None
    assert Person(id="a", name="A", team_start=date(2026, 1, 1), level="senior").level == "senior"


def test_catalogue_params_have_no_unused_backfill_months():
    """M7: the catalogue's backfill_months was never read (each team's own backfill_months is);
    it is gone, and a metrics.yaml that still has it loads."""
    from em.config import CatalogueParams
    assert "backfill_months" not in CatalogueParams.model_fields
    assert CatalogueParams.model_validate({"backfill_months": 12, "mc_trials": 5}).mc_trials == 5
