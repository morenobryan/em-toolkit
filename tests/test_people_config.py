import json
from datetime import UTC, date, datetime, timedelta

import pytest
import yaml
from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from em.people.config import PeopleConfig, load_people, writable_people_path
from em.people.roles import LevelEntry, RoleChange, allocation_on, baseline_start, level_on, ramp_end
from em.store.jsonl import JsonlStore
from em.team import ramp_weight
from fixtures.synth import synth_config

runner = CliRunner()
D = date
NOW = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


def _data(tmp_path):
    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")
    return data


def _cli(tmp_path, data, *args):
    cfg = [] if args[0] == "levels" else ["--config", str(tmp_path / "config")]  # levels need no config dir
    return runner.invoke(app, ["person", *args, *cfg, "--data", str(data)])


def _change(person, on, allocation=None, level=None, at=NOW):
    return RoleChange(id=f"{person}:{on}", person=person, on=on, allocation=allocation, level=level, recorded_at=at)


def test_people_defaults_when_absent(tmp_path):
    cfg = load_people(tmp_path / "config", tmp_path / "data")
    assert cfg.stuck.size_percentile == 85 and cfg.stuck.quiet_working_days == 3
    assert cfg.stuck.min_size_samples == 8 and cfg.stuck.waiting_states == []
    assert cfg.slipping.min_baseline_weeks == 12 and cfg.slipping.window_weeks == 4
    assert cfg.slipping.drop_fraction == 0.30 and cfg.slipping.min_availability == 0.4
    assert set(cfg.evidence.sources) == {"linear_project_lead", "milestones", "cross_team_reviews",
                                         "incidents", "design_docs", "manual"}
    assert set(cfg.evidence.sources.values()) == {"on"}
    assert cfg.evidence.incident_label == "incident"
    assert cfg.peers.enabled is False and cfg.peers.min_peers == 5 and cfg.peers.window_weeks == 26


def test_set_merges_and_validates(tmp_path):
    data = _data(tmp_path)
    assert _cli(tmp_path, data, "set", "slipping.window_weeks", "6").exit_code == 0
    assert _cli(tmp_path, data, "set", "stuck.waiting_states", "[Blocked, In review]").exit_code == 0
    assert _cli(tmp_path, data, "set", "evidence.sources.incidents", "off").exit_code == 0
    cfg = load_people(tmp_path / "config", data)
    assert cfg.slipping.window_weeks == 6
    assert cfg.stuck.waiting_states == ["Blocked", "In review"]
    assert cfg.evidence.sources["incidents"] == "off" and cfg.evidence.sources["manual"] == "on"
    before = writable_people_path(data).read_text()
    for key, value in (("slipping.window_weeks", "0"), ("slipping.nope", "1"), ("bogus", "1"),
                       ("evidence.sources.unknown", "on")):
        r = _cli(tmp_path, data, "set", key, value)
        assert r.exit_code == 1 and "Traceback" not in r.output
    assert writable_people_path(data).read_text() == before
    r = _cli(tmp_path, data, "show-config", "--json")
    assert json.loads(r.output)["slipping"]["window_weeks"] == 6


def test_bare_yaml_off_in_file_is_accepted(tmp_path):
    data = tmp_path / "data"
    writable_people_path(data).parent.mkdir(parents=True)
    writable_people_path(data).write_text("evidence:\n  sources:\n    incidents: off\n")
    assert load_people(tmp_path, data).evidence.sources["incidents"] == "off"
    writable_people_path(data).write_text("stuck: [unclosed\n")
    with pytest.raises(ValueError):
        load_people(tmp_path, data)


def test_role_change_allocation_and_level_as_of(tmp_path):
    team = synth_config()
    ada = next(p for p in team.people if p.id == "ada")
    changes = [_change("ada", D(2026, 3, 1), allocation=0.5, level="L4"),
               _change("ada", D(2026, 8, 1), allocation=0.8),
               _change("bo", D(2026, 1, 1), allocation=0.2, level="L9")]
    assert allocation_on(team, "ada", D(2026, 2, 28), changes) == ada.allocation
    assert allocation_on(team, "ada", D(2026, 3, 1), changes) == 0.5
    assert allocation_on(team, "ada", D(2026, 9, 1), changes) == 0.8
    assert level_on(team, "ada", D(2026, 2, 28), changes) == ada.level
    assert level_on(team, "ada", D(2026, 9, 1), changes) == "L4"  # the later change set no level
    assert level_on(team, "nobody", D(2026, 9, 1), changes) is None

    data = _data(tmp_path)
    r = _cli(tmp_path, data, "role-change", "ada", "--on", "2026-03-01", "--allocation", "0.5", "--level", "L4",
             "--note", "moved to platform")
    assert r.exit_code == 0, r.output
    stored = JsonlStore(data).load(RoleChange)
    assert [(c.person, c.on, c.allocation, c.level, c.note) for c in stored] == [
        ("ada", D(2026, 3, 1), 0.5, "L4", "moved to platform")]
    assert _cli(tmp_path, data, "role-change", "nobody", "--on", "2026-03-01", "--level", "L4").exit_code == 1
    assert _cli(tmp_path, data, "role-change", "ada", "--on", "2026-03-01").exit_code == 1
    assert _cli(tmp_path, data, "role-change", "ada", "--on", "2026-03-01", "--allocation", "1.5").exit_code == 1


def test_baseline_start_after_ramp_and_role_change():
    team = synth_config()
    ada = next(p for p in team.people if p.id == "ada")
    end = ada.team_start + timedelta(days=team.ramp.days)
    assert ramp_weight(ada, end - timedelta(days=1), team.ramp) < 1.0
    assert ramp_weight(ada, end, team.ramp) == 1.0
    assert baseline_start(ada, team, []) == end
    assert baseline_start(ada, team, [_change("ada", end - timedelta(days=10), level="L4")]) == end
    later = end + timedelta(days=40)
    others = [_change("ada", later, allocation=0.5), _change("bo", end + timedelta(days=99), level="L4")]
    assert baseline_start(ada, team, others) == later
    moved = ada.model_copy(update={"internal_transfer": True})
    assert baseline_start(moved, team, []) == ada.team_start + timedelta(days=team.ramp.transfer_days)


def test_peers_enable_requires_date_and_note(tmp_path):
    data = _data(tmp_path)
    for args in ((), ("--approved-on", "2026-11-01"), ("--note", "ok by VP")):
        r = _cli(tmp_path, data, "peers", "enable", *args)
        assert r.exit_code == 1 and "required" in r.output
    assert not writable_people_path(data).exists()
    r = _cli(tmp_path, data, "peers", "enable", "--approved-on", "2026-11-01", "--note", "VP ok")
    assert r.exit_code == 0, r.output
    peers = load_people(tmp_path / "config", data).peers
    assert peers.enabled and peers.approved_on == D(2026, 11, 1) and peers.approval_note == "VP ok"
    assert _cli(tmp_path, data, "peers", "disable").exit_code == 0
    peers = load_people(tmp_path / "config", data).peers
    assert peers.enabled is False and peers.approved_on == D(2026, 11, 1)


def test_levels_import(tmp_path):
    data = _data(tmp_path)
    f = tmp_path / "levels.yaml"
    f.write_text(yaml.safe_dump([{"identity": "github:ada-synth", "level": "L3", "since": "2025-01-06"},
                                 {"identity": "linear:u-bo", "level": "L4"}]))
    r = _cli(tmp_path, data, "levels", "import", "--file", str(f))
    assert r.exit_code == 0, r.output
    assert _cli(tmp_path, data, "levels", "set", "linear:u-bo", "L5", "--since", "2026-06-01").exit_code == 0
    got = {e.identity: (e.level, e.since) for e in JsonlStore(data).load(LevelEntry)}
    assert got == {"github:ada-synth": ("L3", D(2025, 1, 6)), "linear:u-bo": ("L5", D(2026, 6, 1))}
    assert all(e.id == e.identity for e in JsonlStore(data).load(LevelEntry))
    f.write_text(yaml.safe_dump([{"identity": "ada", "level": "L3"}]))
    r = _cli(tmp_path, data, "levels", "import", "--file", str(f))
    assert r.exit_code == 1 and "Traceback" not in r.output
    assert _cli(tmp_path, data, "levels", "import", "--file", str(tmp_path / "missing.yaml")).exit_code == 1


def test_writes_only_to_data_repo(tmp_path):
    data = _data(tmp_path)
    config = tmp_path / "config"
    config.mkdir()
    _cli(tmp_path, data, "set", "stuck.quiet_working_days", "5")
    _cli(tmp_path, data, "role-change", "ada", "--on", "2026-03-01", "--level", "L4")
    _cli(tmp_path, data, "levels", "set", "github:ada-synth", "L4")
    assert list(config.iterdir()) == []
    assert writable_people_path(data) == data / "config" / "people.yaml"
    assert writable_people_path(data).exists()
    written = PeopleConfig.model_validate(yaml.safe_load(writable_people_path(data).read_text()))
    assert written.stuck.quiet_working_days == 5


def test_peers_cannot_be_enabled_without_approval(tmp_path):
    data = _data(tmp_path)
    assert _cli(tmp_path, data, "set", "slipping.window_weeks", "6").exit_code == 0
    before = writable_people_path(data).read_text()
    r = _cli(tmp_path, data, "set", "peers.enabled", "true")
    assert r.exit_code == 1 and "Traceback" not in r.output
    assert writable_people_path(data).read_text() == before
    for text in ("peers:\n  enabled: true\n", "peers:\n  enabled: true\n  approved_on: 2026-11-01\n  approval_note: '  '\n"):
        writable_people_path(data).write_text(text)
        r = _cli(tmp_path, data, "show-config")
        assert r.exit_code == 1 and "Traceback" not in r.output
        with pytest.raises(ValueError):
            load_people(tmp_path / "config", data)
    writable_people_path(data).write_text(before)
    r = _cli(tmp_path, data, "peers", "enable", "--approved-on", "2026-11-01", "--note", "VP ok")
    assert r.exit_code == 0, r.output
    assert load_people(tmp_path / "config", data).peers.enabled is True


def test_ramp_end_fitted_curve():
    team = synth_config()
    fitted = team.model_copy(update={"ramp": team.ramp.model_copy(update={"curve": "fitted",
                                                                          "fitted": [0.3, 0.6, 0.9]})})
    ada = next(p for p in fitted.people if p.id == "ada")
    end = ramp_end(ada, fitted)
    assert end == ada.team_start + timedelta(days=90)  # 30 days per fitted step
    assert ramp_weight(ada, end - timedelta(days=1), fitted.ramp) < 1.0
    assert ramp_weight(ada, end, fitted.ramp) == 1.0
    # An internal transfer ignores the fitted curve and uses transfer_days.
    moved = ada.model_copy(update={"internal_transfer": True})
    assert ramp_end(moved, fitted) == ada.team_start + timedelta(days=fitted.ramp.transfer_days)


def test_role_change_honours_now(tmp_path):
    data = _data(tmp_path)
    r = runner.invoke(app, ["person", "role-change", "ada", "--on", "2026-03-01", "--level", "L4",
                            "--config", str(tmp_path / "config"), "--data", str(data), "--now", NOW.isoformat()])
    assert r.exit_code == 0, r.output
    assert [c.recorded_at for c in JsonlStore(data).load(RoleChange)] == [NOW]


def test_levels_remove_and_forget_extra_identities(tmp_path):
    data = _data(tmp_path)
    for ident in ("github:gone-login", "linear:u-gone", "github:stay-login"):
        assert _cli(tmp_path, data, "levels", "set", ident, "L3").exit_code == 0
    r = _cli(tmp_path, data, "levels", "remove", "GitHub:Gone-Login")
    assert r.exit_code == 0 and "github:gone-login: removed" in r.output
    assert sorted(lv.identity for lv in JsonlStore(data).load(LevelEntry)) == ["github:stay-login", "linear:u-gone"]
    assert _cli(tmp_path, data, "levels", "remove", "github:gone-login").exit_code == 1  # nothing to remove
    # A person no longer in the team config: their identities are passed explicitly.
    r = runner.invoke(app, ["person", "forget", "gone", "--yes", "--identity", "linear:u-gone",
                            "--config", str(tmp_path / "config"), "--data", str(data), "--now", NOW.isoformat()])
    assert r.exit_code == 0, r.output
    assert "1 levels" in r.output
    assert [lv.identity for lv in JsonlStore(data).load(LevelEntry)] == ["github:stay-login"]


def test_github_identity_case_is_normalised_everywhere(tmp_path):
    from em.people.roles import normalize_identity, repair_levels
    assert normalize_identity(" GitHub:Alice ") == "github:alice"
    assert normalize_identity("LINEAR:U-Bo") == "linear:U-Bo"
    with pytest.raises(ValueError):
        normalize_identity("gitlab:x")
    data = _data(tmp_path)
    assert _cli(tmp_path, data, "levels", "set", "github:Alice", "L3").exit_code == 0
    assert [lv.identity for lv in JsonlStore(data).load(LevelEntry)] == ["github:alice"]
    r = _cli(tmp_path, data, "levels", "remove", "github:alice")
    assert r.exit_code == 0, r.output
    f = tmp_path / "lv.yaml"
    f.write_text("- {identity: 'GITHUB:Bob', level: L4}\n- {identity: 'github:bob', level: L5}\n")
    assert _cli(tmp_path, data, "levels", "import", "--file", str(f)).exit_code == 0
    assert [(lv.id, lv.level) for lv in JsonlStore(data).load(LevelEntry)] == [("github:bob", "L5")]
    # Entries stored by an older version are repaired by the levels commands; duplicates keep the latest `since`.
    store = JsonlStore(data)
    store.delete(LevelEntry, ["github:bob"])
    store.upsert([LevelEntry(id="github:Cy", identity="github:Cy", level="L2", since=D(2026, 1, 1)),
                  LevelEntry(id="github:cy", identity="github:cy", level="L3", since=D(2026, 6, 1))])
    assert [(lv.id, lv.level) for lv in repair_levels(store)] == [("github:cy", "L3")]
    assert [(lv.id, lv.level) for lv in store.load(LevelEntry)] == [("github:cy", "L3")]


def test_forget_matches_github_identities_in_any_case(tmp_path):
    data = _data(tmp_path)
    store = JsonlStore(data)
    store.upsert([LevelEntry(id="github:Alice", identity="github:Alice", level="L3"),
                  LevelEntry(id="github:bob", identity="github:bob", level="L4")])
    r = runner.invoke(app, ["person", "forget", "gone", "--yes", "--identity", "GitHub:ALICE",
                            "--config", str(tmp_path / "config"), "--data", str(data), "--now", NOW.isoformat()])
    assert r.exit_code == 0 and "1 levels" in r.output
    assert [lv.identity for lv in store.load(LevelEntry)] == ["github:bob"]


def test_forget_lowercases_the_team_config_github_login(tmp_path):
    data = _data(tmp_path)
    cfg = synth_config()
    cfg.people[0].github = "Mixed-Case"
    save_team(cfg, data / "config" / "teams" / "exa.yaml")
    store = JsonlStore(data)
    store.upsert([LevelEntry(id="github:mixed-case", identity="github:mixed-case", level="L3")])
    r = runner.invoke(app, ["person", "forget", cfg.people[0].id, "--yes", "--config", str(tmp_path / "config"),
                            "--data", str(data), "--now", NOW.isoformat()])
    assert r.exit_code == 0 and "1 levels" in r.output, r.output
    assert store.load(LevelEntry) == []


def _old_levels(store):
    store.upsert([LevelEntry(id="github:Cy", identity="github:Cy", level="L2", since=D(2026, 1, 1)),
                  LevelEntry(id="github:cy", identity="github:cy", level="L3", since=D(2026, 6, 1)),
                  LevelEntry(id="github:Dee", identity="github:Dee", level="L4")])


def _snapshot(root):
    return {str(p): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_reading_levels_writes_nothing(tmp_path):
    from em.people.roles import normalised_levels
    store = JsonlStore(tmp_path)
    _old_levels(store)
    before = _snapshot(tmp_path)
    got = normalised_levels(store)
    assert sorted((lv.id, lv.level) for lv in got) == [("github:cy", "L3"), ("github:dee", "L4")]
    assert _snapshot(tmp_path) == before


def test_repair_survives_a_crash_between_its_two_writes(tmp_path, monkeypatch):
    from em.people.roles import repair_levels
    store = JsonlStore(tmp_path)
    _old_levels(store)
    before = sorted(lv.id for lv in store.load(LevelEntry))

    def boom(*a, **k):
        raise OSError("crash")
    monkeypatch.setattr(JsonlStore, "upsert", boom)
    with pytest.raises(OSError):
        repair_levels(store)
    monkeypatch.undo()
    assert sorted(lv.id for lv in store.load(LevelEntry)) == before  # nothing lost
    repair_levels(store)
    assert sorted((lv.id, lv.level) for lv in store.load(LevelEntry)) == [("github:cy", "L3"), ("github:dee", "L4")]
