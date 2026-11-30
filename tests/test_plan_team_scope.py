from datetime import UTC, date, datetime

import yaml
from typer.testing import CliRunner

from em.cli import app
from em.model import Project
from em.plan.config import PlanningConfig, TrackedProject, load_planning, writable_planning_path
from em.plan.forecasts import default_share
from em.plan.track import PlanSnapshot, plan_report, project_flags, record_snapshots
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)
runner = CliRunner()


def _specs():
    return [{"id": "p1", "issues": [{"id": "a"}]}, {"id": "p2", "issues": [{"id": "b"}]}]


def _two_teams():
    return PlanningConfig(projects=[TrackedProject(linear_project_id="p1", kind="fixed_scope", team="EXA"),
                                    TrackedProject(linear_project_id="p2", kind="fixed_scope", team="OTHER")])


def test_record_snapshots_skips_other_teams_projects(tmp_path):
    ctx, store = plan_ctx(_specs(), NOW, tmp_path)
    record_snapshots(store, ctx, _two_teams(), [], [])
    assert {s.project_id for s in store.load(PlanSnapshot)} == {"p1"}


def test_untagged_project_is_tracked_by_every_team(tmp_path):
    ctx, store = plan_ctx(_specs(), NOW, tmp_path)
    cfg = PlanningConfig(projects=[TrackedProject(linear_project_id="p1", kind="fixed_scope")])
    record_snapshots(store, ctx, cfg, [], [])
    assert {s.project_id for s in store.load(PlanSnapshot)} == {"p1"}


def test_report_and_flags_list_only_the_teams_projects(tmp_path):
    ctx, store = plan_ctx(_specs(), NOW, tmp_path)
    cfg = _two_teams()
    assert [p.project_id for p in plan_report(store, ctx, cfg, TODAY, [], []).projects] == ["p1"]
    assert [f["project_id"] for f in project_flags(store, ctx, cfg, [])] == ["p1"]


def test_default_share_counts_the_teams_projects_only():
    projects = [Project(id="p1", name="p1", status="started"), Project(id="p2", name="p2", status="started")]
    assert default_share(_two_teams(), projects, "EXA") == 1.0
    assert default_share(_two_teams(), projects) == 0.5


def test_track_keeps_an_entrys_team(tmp_path):
    data = tmp_path / "data"
    JsonlStore(data).upsert([Project(id="p1", name="Alpha", status="started")])
    path = writable_planning_path(data)
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump({"projects": [
        {"linear_project_id": "p1", "kind": "fixed_scope", "team": "EXA"}]}))
    r = runner.invoke(app, ["plan", "track", "p1", "--kind", "fixed_date",
                            "--config", str(tmp_path / "config"), "--data", str(data)])
    assert r.exit_code == 0, r.output
    (entry,) = load_planning(tmp_path / "config", data).projects
    assert (entry.kind, entry.team) == ("fixed_date", "EXA")


def test_planning_yaml_without_team_loads_unchanged(tmp_path):
    data = tmp_path / "data"
    path = writable_planning_path(data)
    path.parent.mkdir(parents=True)
    path.write_text("projects:\n- linear_project_id: p1\n  kind: fixed_scope\n")
    (entry,) = load_planning(tmp_path / "config", data).projects
    assert entry.team is None
