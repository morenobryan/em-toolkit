import json

import pytest
import yaml
from typer.testing import CliRunner

from em.cli import app
from em.compare import cli as compare_cli
from em.compare.config import (
    CompareConfig,
    compare_store,
    load_compare,
    team_dir,
    team_config_path,
    writable_compare_path,
)
from em.config import load_team
from em.config import Review
from em.config import RepoConfig
from fixtures.synth import TEAM_ID, synth_config

runner = CliRunner()
LABEL = "Platform Wonders"


def _cli(tmp_path, *args):
    return runner.invoke(app, ["compare", *args, "--config", str(tmp_path / "config"), "--data", str(tmp_path / "data")])


def _cfg(tmp_path):
    return load_compare(tmp_path / "config", tmp_path / "data")


@pytest.fixture
def fake_detect(monkeypatch):
    calls = []

    def detect(linear, github, team_key, now):
        cfg = synth_config().model_copy(update={"key": "ZQX", "name": "Zqx Real Team", "linear_team_key": "ZQX"})
        calls.append(team_key)
        cfg.workflow.review = Review(status="needs_review", note="check states")
        cfg.incidents.review = Review(status="needs_review", note="pick label")
        return cfg, []

    monkeypatch.setenv("LINEAR_API_KEY", "x")
    monkeypatch.setenv("GITHUB_TOKEN", "y")
    monkeypatch.setattr("em.detect.detect_team", detect)
    monkeypatch.setattr(compare_cli, "resolve_team_key", lambda linear, tid: "ZQX")
    return calls


def _add(tmp_path, *extra):
    assert _cli(tmp_path, "enable", "--approved-on", "2026-11-01", "--note", "VP ok").exit_code == 0
    return _cli(tmp_path, "add-team", "--linear-team", "lin-1", "--repo", "acme/a", "--shared-repo", "acme/s", *extra)


def test_defaults_disabled(tmp_path):
    cfg = _cfg(tmp_path)
    assert cfg.enabled is False and cfg.approved_on is None and cfg.teams == []
    assert (cfg.min_teams, cfg.window_weeks, cfg.min_weeks_with_data) == (5, 12, 6)
    assert cfg.vp_page.republish == "auto"


def test_enable_requires_date_and_note_every_path(tmp_path):
    for args in ((), ("--approved-on", "2026-11-01"), ("--note", "ok by VP"), ("--approved-on", "nope", "--note", "x")):
        r = _cli(tmp_path, "enable", *args)
        assert r.exit_code == 1 and "Traceback" not in r.output
    assert not writable_compare_path(tmp_path / "data").exists()
    with pytest.raises(ValueError):
        CompareConfig(enabled=True)
    with pytest.raises(ValueError):
        CompareConfig(enabled=True, approved_on="2026-11-01", approval_note="  ")
    path = writable_compare_path(tmp_path / "data")
    path.parent.mkdir(parents=True)
    for text in ("enabled: true\n", "enabled: true\napproved_on: 2026-11-01\napproval_note: '  '\n"):
        path.write_text(text)
        with pytest.raises(ValueError):
            _cfg(tmp_path)
        assert _cli(tmp_path, "show-config").exit_code == 1
    path.write_text("enabled: [unclosed\n")
    assert _cli(tmp_path, "show-config").exit_code == 1
    path.unlink()
    assert _cli(tmp_path, "enable", "--approved-on", "2026-11-01", "--note", "VP ok").exit_code == 0
    cfg = _cfg(tmp_path)
    assert cfg.enabled and cfg.approval_note == "VP ok"
    assert _cli(tmp_path, "disable").exit_code == 0
    cfg = _cfg(tmp_path)
    assert cfg.enabled is False and str(cfg.approved_on) == "2026-11-01"


def test_add_team_assigns_neutral_key_and_saves_detected_config(tmp_path, fake_detect):
    r = _add(tmp_path, "--label", LABEL)
    assert r.exit_code == 0, r.output
    assert "added t1" in r.output and "needs_review" in r.output and "workflow" in r.output
    assert "Zqx Real Team" not in r.output and LABEL not in r.output
    saved = load_team(team_config_path(tmp_path / "data", "t1"))
    assert saved.people == [] and saved.key == "t1" and saved.name == "t1"
    team = _cfg(tmp_path).teams[0]
    # M-2: the resolved Linear team UUID is stored, not the typed string
    assert (team.key, team.repos, team.shared_repos, team.linear_team_id) == ("t1", ["acme/a", "acme/s"], ["acme/s"], TEAM_ID)
    assert _add(tmp_path).exit_code == 0
    assert [t.key for t in _cfg(tmp_path).teams] == ["t1", "t2"]
    assert _cli(tmp_path, "confirm", "t1", "workflow").exit_code == 0
    assert load_team(team_config_path(tmp_path / "data", "t1")).workflow.review.status == "confirmed"
    assert _cfg(tmp_path).teams[0].confirmed == ["workflow"]
    assert _cli(tmp_path, "confirm", "t1", "bogus").exit_code == 1


def test_remove_team_deletes_store(tmp_path, fake_detect):
    data = tmp_path / "data"
    _add(tmp_path)
    _add(tmp_path)
    (compare_store(data, "t1").root / "raw").mkdir(parents=True)
    assert _cli(tmp_path, "remove-team", "../x").exit_code == 1
    assert _cli(tmp_path, "remove-team", "t9").exit_code == 1
    assert _cli(tmp_path, "remove-team", "t1").exit_code == 0
    assert not (data / "compare" / "t1").exists() and (data / "compare" / "t2").exists()
    assert [t.key for t in _cfg(tmp_path).teams] == ["t2"]
    assert (data / "config" / "compare.yaml").exists()


def test_labels_never_in_show_config_json_outputs_except_config(tmp_path, fake_detect):
    outs = [_add(tmp_path, "--label", LABEL).output, _cli(tmp_path, "confirm", "t1", "workflow").output,
            _cli(tmp_path, "set-focus", "ship faster").output, _cli(tmp_path, "set-url", "https://x.test/a").output,
            _cli(tmp_path, "set-republish", "manual").output, _cli(tmp_path, "disable").output]
    assert all(LABEL not in o for o in outs)
    assert LABEL in _cli(tmp_path, "show-config").output
    shown = json.loads(_cli(tmp_path, "show-config", "--json").output)
    assert shown["teams"][0]["label"] == LABEL and shown["vp_page"]["republish"] == "manual"
    assert shown["vp_page"]["focus"] == ["ship faster"] and shown["vp_page"]["artifact_url"] == "https://x.test/a"
    # labels live only in compare.yaml; the team config and store carry neutral names
    team_text = team_config_path(tmp_path / "data", "t1").read_text()
    assert LABEL not in team_text
    assert _cli(tmp_path, "set-focus", "x" * 201).exit_code == 1
    assert _cli(tmp_path, "set-focus", "--clear").exit_code == 0
    assert _cfg(tmp_path).vp_page.focus == []
    assert _cli(tmp_path, "set-republish", "sometimes").exit_code == 1


def test_writes_only_to_data_repo(tmp_path, fake_detect):
    for args in (("enable", "--approved-on", "2026-11-01", "--note", "ok"), ("set-focus", "a")):
        assert _cli(tmp_path, *args).exit_code == 0
    _add(tmp_path)
    _cli(tmp_path, "remove-team", "t1")
    assert not (tmp_path / "config").exists()
    assert {p.name for p in tmp_path.iterdir()} == {"data"}
    assert yaml.safe_load((tmp_path / "data" / "config" / "compare.yaml").read_text())["enabled"] is True


def test_add_team_stores_neither_real_key_nor_name(tmp_path, fake_detect):
    assert _add(tmp_path, "--label", LABEL).exit_code == 0
    files = [p for p in (tmp_path / "data" / "compare").rglob("*") if p.is_file()]
    files.append(writable_compare_path(tmp_path / "data"))
    assert len(files) >= 2
    for p in files:
        text = p.read_text()
        assert "ZQX" not in text and "Zqx" not in text, p
    assert load_team(team_config_path(tmp_path / "data", "t1")).linear_team_key == "t1"


def test_add_team_refused_until_approved(tmp_path, fake_detect):
    r = _cli(tmp_path, "add-team", "--linear-team", "lin-1", "--repo", "acme/a")
    assert r.exit_code == 1 and "approval" in r.output
    assert fake_detect == [] and not (tmp_path / "data").exists()
    _add(tmp_path)
    assert _cli(tmp_path, "disable").exit_code == 0
    assert _cli(tmp_path, "add-team", "--linear-team", "lin-1").exit_code == 1
    assert len(fake_detect) == 1


def test_failed_team_save_leaves_no_entry(tmp_path, fake_detect, monkeypatch):
    assert _cli(tmp_path, "enable", "--approved-on", "2026-11-01", "--note", "ok").exit_code == 0

    def boom(cfg, path):
        raise OSError("disk full")

    monkeypatch.setattr(compare_cli, "save_team", boom)
    r = _cli(tmp_path, "add-team", "--linear-team", "lin-1")
    assert r.exit_code == 1 and _cfg(tmp_path).teams == []


@pytest.mark.parametrize("bad", ["../x", "t1/..", "t1\n", "t", "T1", ""])
def test_team_dir_rejects_unsafe_keys(tmp_path, bad):
    with pytest.raises(ValueError):
        team_dir(tmp_path, bad)


def test_hand_edited_unsafe_team_key_fails_validation(tmp_path):
    path = writable_compare_path(tmp_path / "data")
    path.parent.mkdir(parents=True)
    path.write_text("teams:\n  - key: ../x\n")
    with pytest.raises(ValueError):
        _cfg(tmp_path)


def test_remove_team_reports_delete_failure(tmp_path, fake_detect, monkeypatch):
    _add(tmp_path)

    def boom(path):
        raise PermissionError("denied")

    monkeypatch.setattr(compare_cli.shutil, "rmtree", boom)
    r = _cli(tmp_path, "remove-team", "t1")
    assert r.exit_code == 1 and "denied" in r.output
    assert [t.key for t in _cfg(tmp_path).teams] == ["t1"]


def test_status_json_has_exact_keys_and_no_labels_keys_ids_or_repos(tmp_path, fake_detect):
    assert _add(tmp_path, "--label", LABEL).exit_code == 0
    _cli(tmp_path, "set-url", "https://x.test/a")
    _cli(tmp_path, "set-focus", "ship faster")
    r = _cli(tmp_path, "status", "--json")
    assert r.exit_code == 0
    data = json.loads(r.output)
    assert sorted(data) == ["approved_on", "enabled", "focus_set", "team_count", "vp_page"]
    assert sorted(data["vp_page"]) == ["artifact_url", "republish"]
    assert data["enabled"] is True and data["approved_on"] == "2026-11-01" and data["team_count"] == 1
    assert data["focus_set"] is True and data["vp_page"]["artifact_url"] == "https://x.test/a"
    assert r.output == json.dumps(data, sort_keys=True) + "\n"
    for planted in (LABEL, "lin-1", "acme/a", "acme/s", "t1", "ship faster", "VP ok"):
        assert planted not in r.output


def test_status_json_when_unconfigured(tmp_path):
    data = json.loads(_cli(tmp_path, "status", "--json").output)
    assert data == {"approved_on": None, "enabled": False, "focus_set": False, "team_count": 0,
                    "vp_page": {"artifact_url": None, "republish": "auto"}}


def test_min_teams_floor_is_five():
    for bad in (2, 3, 4):
        with pytest.raises(ValueError):
            CompareConfig(min_teams=bad)
    assert CompareConfig(min_teams=5).min_teams == 5 and CompareConfig(min_teams=7).min_teams == 7


def test_add_team_measures_exactly_the_given_repos(tmp_path, fake_detect, monkeypatch):
    detected = [RepoConfig(name="acme/a", deploy_source="workflow", workflow_file="deploy.yml",
                           attribution="whole_repo", review=Review(status="detected")),
                RepoConfig(name="acme/not-given", deploy_source="deployments", review=Review(status="detected"))]
    import em.detect
    real = em.detect.detect_team

    def detect(*a):
        cfg, todo = real(*a)
        return cfg.model_copy(update={"repos": detected}), todo

    monkeypatch.setattr("em.detect.detect_team", detect)
    assert _add(tmp_path).exit_code == 0
    repos = {r.name: r for r in load_team(team_config_path(tmp_path / "data", "t1")).repos}
    assert set(repos) == {"acme/a", "acme/s"} == set(_cfg(tmp_path).teams[0].repos)  # not-given dropped
    assert repos["acme/a"] == detected[0]  # detected config reused where the names match
    assert repos["acme/s"].review.status == "needs_review" and repos["acme/s"].deploy_source == "deployments"


def test_add_team_refuses_our_own_team(tmp_path, fake_detect):
    from em.config import save_team
    ours = synth_config()  # its linear_team_id is what fake_detect resolves to
    save_team(ours, tmp_path / "data" / "config" / "teams" / "exa.yaml")
    r = _add(tmp_path)
    assert r.exit_code == 1 and "our own team" in r.output
    assert _cfg(tmp_path).teams == [] and not (tmp_path / "data" / "compare").exists()
    # typed as our own id: refused before any Linear or GitHub call
    calls = len(fake_detect)
    r = _cli(tmp_path, "add-team", "--linear-team", ours.linear_team_id, "--repo", "acme/a")
    assert r.exit_code == 1 and len(fake_detect) == calls
