from datetime import UTC, date, datetime, timedelta
import json as jsonlib
import os
import shlex

import pytest
from typer.testing import CliRunner

from em.compare.report import CompareSnapshot
from em.cli import app
from em.demo.generate import generate
from em.demo.history import snapshot_times
from em.demo.stories import OWN_TEAMS
from em.demo.tour import AREAS, step_argv
from em.plan.track import PlanSnapshot
from em.runlog import read_runs
from em.store.jsonl import JsonlStore

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)


@pytest.fixture(scope="module")
def sandbox(demo_sandbox):
    return demo_sandbox


def test_same_seed_and_now_is_byte_identical(sandbox):
    assert sandbox.first == sandbox.second


def test_force_regeneration_leaves_nothing_stale(sandbox):
    assert sorted(sandbox.first) == sorted(sandbox.second)


def test_weekly_plan_snapshots(sandbox):
    days = sorted({s.day for s in JsonlStore(sandbox.data).load(PlanSnapshot) if s.team == "BOR"})
    assert days == [TODAY - timedelta(weeks=k) for k in range(6, 0, -1)] + [TODAY]


def test_past_snapshot_saw_only_its_past(sandbox):
    snaps = {s.day: s for s in JsonlStore(sandbox.data).load(PlanSnapshot) if s.project_id == "proj-bor-aurora"}
    assert snaps[TODAY - timedelta(weeks=6)].remaining < snaps[TODAY].remaining


def test_run_log_has_one_run_per_snapshot_day(sandbox):
    want = [t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") for t in [*snapshot_times(NOW), NOW]]
    assert [r["finished_at"] for r in read_runs(JsonlStore(sandbox.data))] == want


def test_compare_snapshot_written_today(sandbox):
    snaps = [s for s in JsonlStore(sandbox.data).load(CompareSnapshot) if s.day == TODAY]
    assert sorted(s.team for s in snaps) == sorted(s.key for s in OWN_TEAMS)


cli = CliRunner()
now_arg = NOW.isoformat()


def _runner(out, now):
    def run(args):
        r = cli.invoke(app, [*args, "--config", str(out / "config"), "--data", str(out / "data"), "--now", now])
        assert r.exit_code == 0, r.output
        return jsonlib.loads(r.output)
    return run


def check_signals(run):
    """The seven story signals, through the CLI's own JSON. `run(args)` returns the parsed output."""
    rep = run(["plan", "report", "--team", "BOR", "--json"])
    aurora = next(p for p in rep["projects"] if p["project_id"] == "proj-bor-aurora")
    assert aurora["status"] == "off_track" and aurora["tracked_chance"] < 0.40
    assert {"low_chance", "scope_outrunning"} <= {f["kind"] for f in aurora["flags"]}
    assert aurora["changes"] is not None  # last week's snapshot exists
    areas = {a["area_id"]: a["colour"] for a in run(["dashboard", "build", "--team", "COB", "--json"])["areas"]}
    assert areas["wellbeing"] == "red"
    assert run(["dashboard", "build", "--team", "ATL", "--json"])["overall"]["red_areas"] == 0
    out = run(["person", "signals", "--team", "DUN", "--person", "still-starling", "--json"])
    assert [s["level"] for s in out["stuck"]] == ["long_and_quiet"]
    assert run(["person", "slipping", "--team", "BOR", "--person", "rusty-falcon", "--json"])["firing"] is True
    assert run(["plan", "sprint", "--team", "DUN", "--json"])["capacity"]["people_out"] >= 1
    rep = run(["compare", "report", "--team", "COB", "--json"])
    m = {x["metric"]: x for a in rep["areas"] for x in a["metrics"]}
    assert rep["status"] == "ok" and m["pr.time_to_first_review"]["n_teams"] >= 5
    assert m["pr.time_to_first_review"]["position"] == "worse"


def test_result_names_own_teams(sandbox):
    assert sandbox.teams == ("ATL", "BOR", "COB", "DUN")


def test_tour_lists_every_step(sandbox):
    text = (sandbox.out / "TOUR.md").read_text()
    for step in sandbox.steps:
        assert shlex.join(step_argv(step, str(sandbox.out), now_arg)) in text
    assert "uv run em data " not in text
    assert {s.area for s in sandbox.steps} == set(AREAS)
    assert "DEMO ONLY" in text and "plain folder" in text


def test_every_tour_step_runs(sandbox):
    failed = []
    for step in sandbox.steps:
        r = cli.invoke(app, step_argv(step, str(sandbox.out), now_arg))
        if r.exit_code != 0:
            failed.append(f"{step.args}: {r.output}")
    assert not failed, "\n".join(failed)


def test_borealis_project_is_late(sandbox):
    run = _runner(sandbox.out, now_arg)
    rep = run(["plan", "report", "--team", "BOR", "--json"])
    aurora = next(p for p in rep["projects"] if p["project_id"] == "proj-bor-aurora")
    assert aurora["status"] == "off_track" and aurora["tracked_chance"] < 0.40
    assert {"low_chance", "scope_outrunning"} <= {f["kind"] for f in aurora["flags"]}
    assert aurora["changes"] is not None


def test_cobalt_wellbeing_is_red(sandbox):
    run = _runner(sandbox.out, now_arg)
    areas = {a["area_id"]: a["colour"] for a in run(["dashboard", "build", "--team", "COB", "--json"])["areas"]}
    assert areas["wellbeing"] == "red"


def test_atlas_is_mostly_green(sandbox):
    run = _runner(sandbox.out, now_arg)
    assert run(["dashboard", "build", "--team", "ATL", "--json"])["overall"]["red_areas"] == 0


def test_dune_stuck_person_is_flagged(sandbox):
    run = _runner(sandbox.out, now_arg)
    out = run(["person", "signals", "--team", "DUN", "--person", "still-starling", "--json"])
    assert [s["level"] for s in out["stuck"]] == ["long_and_quiet"]


def test_slipping_person_is_flagged(sandbox):
    run = _runner(sandbox.out, now_arg)
    assert run(["person", "slipping", "--team", "BOR", "--person", "rusty-falcon", "--json"])["firing"] is True


def test_dune_capacity_drops(sandbox):
    run = _runner(sandbox.out, now_arg)
    assert run(["plan", "sprint", "--team", "DUN", "--json"])["capacity"]["people_out"] >= 1


def test_comparison_has_enough_teams(sandbox):
    run = _runner(sandbox.out, now_arg)
    rep = run(["compare", "report", "--team", "COB", "--json"])
    m = {x["metric"]: x for a in rep["areas"] for x in a["metrics"]}
    assert rep["status"] == "ok" and m["pr.time_to_first_review"]["n_teams"] >= 5
    assert m["pr.time_to_first_review"]["position"] == "worse"


def test_weekend_naive_now_generates(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    out = tmp_path / "d"
    naive = "2026-11-28T10:00:00"  # a Saturday, no offset
    r = cli.invoke(app, ["demo", "generate", "--out", str(out), "--now", naive, "--config", str(cfg)])
    assert r.exit_code == 0, r.output
    run = _runner(out, naive)
    stuck = run(["person", "signals", "--team", "DUN", "--person", "still-starling", "--json"])["stuck"]
    assert [s["level"] for s in stuck] == ["long_and_quiet"]
    rep = run(["plan", "report", "--team", "BOR", "--json"])
    assert next(p for p in rep["projects"] if p["project_id"] == "proj-bor-aurora")["status"] == "off_track"


@pytest.mark.skipif(not os.environ.get("EM_DEMO_SEEDS"), reason="seed sweep: set EM_DEMO_SEEDS=1")
@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_story_signals_hold_across_seeds(tmp_path, seed):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    out = tmp_path / "demo"
    generate(out, seed, NOW, False, cfg, now_arg=now_arg)
    check_signals(_runner(out, now_arg))
