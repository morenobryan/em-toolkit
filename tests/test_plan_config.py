from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from typer.testing import CliRunner

from em.cli import app
from em.model import Project, ProjectMilestone
from em.plan.config import (
    PlanningConfig,
    TrackedProject,
    load_planning,
    resolve_milestone,
    resolve_project,
    writable_planning_path,
)
from em.store.jsonl import JsonlStore

runner = CliRunner()


def _data(tmp_path, projects=None):
    data = tmp_path / "data"
    JsonlStore(data).upsert(projects if projects is not None else [
        Project(id="p1", name="Checkout revamp", status="started"),
        Project(id="p2", name="Search", status="started"),
        Project(id="p3", name="Dup", status="started"),
        Project(id="p4", name="dup", status="started"),
    ])
    return data


def _run(tmp_path, data, *args):
    return runner.invoke(app, ["plan", *args, "--config", str(tmp_path / "config"), "--data", str(data)])


def test_planning_defaults_when_absent(tmp_path):
    cfg = load_planning(tmp_path / "config", tmp_path / "data")
    assert cfg.flags.min_chance == 0.70
    assert cfg.update.weekday == "thu"
    assert cfg.projects == []


def test_track_by_name_and_merge(tmp_path):
    data = _data(tmp_path)
    r = _run(tmp_path, data, "track", "Checkout revamp", "--kind", "fixed_date")
    assert r.exit_code == 0, r.output
    r = _run(tmp_path, data, "set-url", "https://example.test/plan")
    assert r.exit_code == 0, r.output
    raw = yaml.safe_load(writable_planning_path(data).read_text())
    assert raw["artifact_url"] == "https://example.test/plan"
    assert [p["linear_project_id"] for p in raw["projects"]] == ["p1"]
    r = _run(tmp_path, data, "track", "p1", "--kind", "fixed_scope", "--share", "0.5")
    assert r.exit_code == 0, r.output
    raw = yaml.safe_load(writable_planning_path(data).read_text())
    assert len(raw["projects"]) == 1
    assert raw["projects"][0]["kind"] == "fixed_scope"
    assert raw["projects"][0]["share"] == 0.5
    assert raw["artifact_url"] == "https://example.test/plan"
    r = _run(tmp_path, data, "untrack", "Checkout revamp")
    assert r.exit_code == 0, r.output
    assert yaml.safe_load(writable_planning_path(data).read_text())["projects"] == []


def test_track_unknown_or_ambiguous_project_fails_cleanly(tmp_path):
    data = _data(tmp_path)
    path = writable_planning_path(data)
    for ref, msg in (("Nope", "no Linear project matches"), ("Dup", "several projects match")):
        r = _run(tmp_path, data, "track", ref, "--kind", "fixed_date")
        assert r.exit_code == 1
        assert msg in r.output
        assert "Traceback" not in r.output
        assert not path.exists()


def test_invalid_values_fail_cleanly(tmp_path):
    data = _data(tmp_path)
    r = _run(tmp_path, data, "set-republish", "sometimes")
    assert r.exit_code == 1 and "auto or manual" in r.output
    r = _run(tmp_path, data, "track", "p1", "--kind", "fixed_date", "--share", "2")
    assert r.exit_code == 1 and "Traceback" not in r.output
    r = _run(tmp_path, data, "set-update", "--weekday", "sun")
    assert r.exit_code == 1
    assert not writable_planning_path(data).exists()


def test_set_update_and_show_config(tmp_path):
    data = _data(tmp_path)
    r = _run(tmp_path, data, "set-update", "--channel", "notion", "--notion-page", "abc", "--weekday", "fri",
             "--expiry", "3")
    assert r.exit_code == 0, r.output
    r = _run(tmp_path, data, "show-config", "--json")
    assert r.exit_code == 0, r.output
    import json
    out = json.loads(r.output)
    assert out["update"]["channel"] == "notion"
    assert out["update"]["draft_expiry_working_days"] == 3
    assert out["republish"] == "auto"
    r = _run(tmp_path, data, "show-config")
    assert r.exit_code == 0 and "weekday: fri" in r.output


def test_duplicate_projects_rejected():
    t = TrackedProject(linear_project_id="p1", kind="fixed_date")
    with pytest.raises(ValidationError):
        PlanningConfig(projects=[t, t])


def test_resolve_project():
    ps = [Project(id="p1", name="Alpha", status="x"), Project(id="p2", name="alpha", status="x"),
          Project(id="p3", name="Beta", status="x")]
    assert resolve_project(ps, "p3").name == "Beta"
    assert resolve_project(ps, "BETA").id == "p3"
    with pytest.raises(ValueError, match="several projects match"):
        resolve_project(ps, "Alpha")
    with pytest.raises(ValueError, match="no Linear project matches"):
        resolve_project(ps, "Gamma")


def test_resolve_milestone_defaults_to_mvp_name():
    ms = [ProjectMilestone(id="m1", project_id="p1", name="Beta"),
          ProjectMilestone(id="m2", project_id="p1", name="MVP"),
          ProjectMilestone(id="m3", project_id="p2", name="mvp")]
    assert resolve_milestone(ms, "p1", None).id == "m2"
    assert resolve_milestone(ms, "p2", None).id == "m3"
    assert resolve_milestone(ms, "p1", "beta").id == "m1"
    assert resolve_milestone(ms, "p1", "m1").id == "m1"
    assert resolve_milestone([ms[0]], "p1", None) is None
    with pytest.raises(ValueError, match="no milestone"):
        resolve_milestone(ms, "p1", "zzz")


def test_writes_only_to_data_repo(tmp_path, monkeypatch):
    code = tmp_path / "code"
    code.mkdir()
    monkeypatch.chdir(code)
    data = _data(tmp_path)
    assert runner.invoke(app, ["plan", "track", "p1", "--kind", "fixed_date", "--data", str(data)]).exit_code == 0
    assert runner.invoke(app, ["plan", "set-republish", "manual", "--data", str(data)]).exit_code == 0
    assert not (code / "config").exists()
    assert (data / "config" / "planning.yaml").exists()


@pytest.mark.parametrize("cmd", [["show-config"], ["flags"], ["flags", "--json"]])
def test_malformed_planning_yaml_fails_cleanly(tmp_path, cmd):
    data = _data(tmp_path)
    path = writable_planning_path(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("projects: [unclosed\n  flags: {", encoding="utf-8")
    r = _run(tmp_path, data, *cmd)
    assert r.exit_code == 1, r.output
    assert "error:" in r.output  # a clean message, not an uncaught exception
    assert r.exception is None or isinstance(r.exception, SystemExit)
    assert "Traceback" not in r.output


@pytest.mark.parametrize("section,field,bad,ok", [
    ("flags", "drop_points", -1, 0), ("flags", "drop_days", 0, 1), ("flags", "growth_weeks", 0, 1),
    ("update", "draft_expiry_working_days", -1, 0)])
def test_planning_ints_are_bounded(section, field, bad, ok):
    with pytest.raises(ValidationError):
        PlanningConfig.model_validate({section: {field: bad}})
    assert getattr(getattr(PlanningConfig.model_validate({section: {field: ok}}), section), field) == ok


def test_set_update_rejects_negative_expiry(tmp_path):
    data = _data(tmp_path)
    r = _run(tmp_path, data, "set-update", "--expiry", "-2")
    assert r.exit_code == 1 and "error:" in r.output and "Traceback" not in r.output
