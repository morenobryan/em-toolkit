import dataclasses
import json
import time
from datetime import UTC, date, datetime, timedelta

import pytest
from typer.testing import CliRunner

import em.plan.forecasts as fmod
from em.cli import app
from em.compute import write_snapshots
from em.config import save_team
from em.model import Issue
from em.plan.config import PlanningConfig, TrackedProject, save_planning, writable_planning_path
from em.plan.forecasts import backtest_rows, final_week_fraction, forecast_project, weeks_until
from em.plan.sim import chance_within, simulate_scope
from em.plan.history import Basis
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx
from fixtures.synth import CATALOGUE, VETERANS, synth_config

runner = CliRunner()
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)


def _small(ctx, trials=40, horizon=None):
    """Few trials (and optionally a short horizon), veterans only so capacity ratios are 1.0."""
    upd = {"mc_trials": trials}
    if horizon is not None:
        upd["plan_horizon_weeks"] = horizon
    params = ctx.catalogue.params.model_copy(update=upd)
    team = ctx.team.model_copy(update={"people": [p for p in ctx.team.people if p.id in VETERANS]})
    return dataclasses.replace(ctx, catalogue=ctx.catalogue.model_copy(update={"params": params}), team=team)


def _growth_project(pid="p1", done_per_week=4, added_per_week=2, remaining=20, weeks=13, **extra):
    """Created `weeks + 1` weeks ago; each later closed week adds `added_per_week` issues and
    finishes `done_per_week`, leaving `remaining` open now."""
    total_done = done_per_week * weeks
    initial = total_done + remaining - added_per_week * weeks
    specs = [{"id": f"{pid}-i{n}", "created_week": -weeks - 1} for n in range(initial)]
    for w in range(-weeks, 0):
        specs += [{"id": f"{pid}-a{w}-{n}", "created_week": w} for n in range(added_per_week)]
    open_specs = list(specs)
    for w in range(-weeks, 0):
        picked = [s for s in open_specs if s["created_week"] <= w][:done_per_week]
        for s in picked:
            s["done_week"] = w
            open_specs.remove(s)
    for n, s in enumerate(open_specs):
        s["sort"] = float(n)
    return {"id": pid, "name": "Alpha", "status": "started", "issues": specs, **extra}


def _cfg(*tps):
    return PlanningConfig(projects=list(tps))


def test_weeks_until():
    # Ruling Q14: the horizon to a target is ceil(days / 7); 0 days is 0 weeks.
    assert weeks_until(TODAY, TODAY + timedelta(days=20)) == 3
    assert weeks_until(TODAY, TODAY + timedelta(days=14)) == 2
    assert weeks_until(TODAY, TODAY + timedelta(days=1)) == 1
    assert weeks_until(TODAY, TODAY) == 0
    assert weeks_until(TODAY, TODAY - timedelta(days=3)) == 0


def test_final_week_fraction():
    # TODAY is a Tuesday. Working days in [final week start, target] over those in the full week.
    assert final_week_fraction(TODAY, TODAY + timedelta(days=1), []) == 2 / 5  # Tue, Wed
    assert final_week_fraction(TODAY, TODAY + timedelta(days=4), []) == 4 / 5  # Saturday target
    assert final_week_fraction(TODAY, TODAY + timedelta(days=6), []) == 1.0  # Monday: the whole week
    assert final_week_fraction(TODAY, TODAY + timedelta(days=7), []) == 1.0  # a whole week: unchanged
    assert final_week_fraction(TODAY, TODAY + timedelta(days=8), []) == 2 / 5  # second week, Tue-Wed
    assert final_week_fraction(TODAY, TODAY + timedelta(days=1), [TODAY]) == 1 / 4  # a holiday today
    assert final_week_fraction(TODAY, TODAY, []) == 1.0  # no final week


def _steady_project(done_counts, remaining=1):
    """Closed weeks finishing `done_counts[i]` issues each (oldest first), `remaining` open, no growth."""
    n = len(done_counts)
    specs = []
    for w, k in zip(range(-n, 0), done_counts):
        specs += [{"id": f"d{w}-{j}", "created_week": -n - 1, "done_week": w} for j in range(k)]
    specs += [{"id": f"o{j}", "created_week": -n - 1, "sort": float(j)} for j in range(remaining)]
    return {"id": "p1", "name": "Alpha", "status": "started", "issues": specs}


def test_target_in_the_last_days_is_not_zero():
    # Ruling Q14: 1 item left at about 4 a week; a target 1-6 days out has a chance above 0 that
    # rises with the days (it used to be 0 for every target under 7 days away).
    ctx, store = plan_ctx([_steady_project([2, 6, 3, 5, 2, 6, 3, 5, 4, 4, 4, 4])], NOW)
    ctx = _small(ctx, trials=400)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope")
    chances = [forecast_project(ctx, store, _cfg(tp), tp, [], [], target_override=TODAY + timedelta(days=d)).chance
               for d in range(1, 7)]
    assert all(c > 0 for c in chances), chances
    assert chances == sorted(chances) and chances[-1] > chances[0], chances
    one = forecast_project(ctx, store, _cfg(tp), tp, [], [], target_override=TODAY + timedelta(days=1))
    assert one.inputs["weeks_to_target"] == 1 and one.inputs["ratios"] == [2 / 5]
    assert one.ranked and one.ranked[0][1] > 0  # the by-date bands use the same partial week


def test_target_whole_weeks_out_is_unchanged():
    ctx, store = plan_ctx([_steady_project([2, 6, 3, 5, 2, 6, 3, 5, 4, 4, 4, 4], remaining=6)], NOW)
    ctx = _small(ctx, trials=400)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope")
    for weeks in (1, 2):
        fc = forecast_project(ctx, store, _cfg(tp), tp, [], [], target_override=TODAY + timedelta(weeks=weeks))
        assert fc.inputs["weeks_to_target"] == weeks and fc.inputs["ratios"] == [1.0] * weeks
        sim = simulate_scope(fc.remaining, fc.inputs["done_samples"], fc.inputs["add_samples"], [1.0] * weeks,
                             400, fc.inputs["seed"], fc.inputs["horizon"])
        assert fc.chance == chance_within(sim, weeks)


def test_fixed_scope_growth_vs_no_growth():
    ctx, store = plan_ctx([_growth_project()], NOW)
    ctx = _small(ctx)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope")
    fc = forecast_project(ctx, store, _cfg(tp), tp, [], [])
    assert fc.found and fc.remaining == 20 and fc.unit == "items"
    assert fc.basis.done == "own" and fc.basis.growth == "own"
    assert fc.finish == (TODAY + timedelta(weeks=10),) * 3
    assert fc.added_expected == 20  # 10 weeks of 2
    assert fc.chance is None  # no target
    none = forecast_project(ctx, store, _cfg(tp), tp, [], [], growth_mult=0.0)
    assert none.finish == (TODAY + timedelta(weeks=5),) * 3
    # A target: the chance of finishing by it.
    fc = forecast_project(ctx, store, _cfg(tp), tp, [], [], target_override=TODAY + timedelta(weeks=10))
    assert fc.chance == 1.0
    fc = forecast_project(ctx, store, _cfg(tp), tp, [], [], target_override=TODAY + timedelta(weeks=9))
    assert fc.chance == 0.0
    assert set(fc.inputs) == {"remaining", "done_samples", "add_samples", "ratios", "weeks_to_target",
                              "final_fraction", "sizes", "mvp_flags", "seed", "trials", "horizon"}
    assert fc.inputs["weeks_to_target"] == 9 and len(fc.inputs["ratios"]) == 9


def test_extra_out_days_spread_over_weeks_to_target():
    ctx, store = plan_ctx([_growth_project()], NOW)
    ctx = _small(ctx)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope", target=TODAY + timedelta(weeks=4))
    fc = forecast_project(ctx, store, _cfg(tp), tp, [], [], extra_out_days=8.0)
    assert fc.inputs["ratios"] == [0.9] * 4  # (20 - 2) / 20 person-days a week


def _mvp_project(milestone=True):
    done = [{"id": f"d{w}-{n}", "created_week": -11, "done_week": w} for w in range(-10, 0) for n in range(2)]
    open_ = [{"id": f"o{n}", "key": f"EXA-o{n}", "created_week": -11, "sort": float(n),
              "milestone": "m1" if milestone and n < 3 else None} for n in range(8)]
    return {"id": "p1", "name": "Alpha", "status": "started", "issues": done + open_,
            "milestones": [{"id": "m1", "name": "MVP", "target": TODAY + timedelta(weeks=3)}] if milestone else []}


def test_fixed_date_mvp_chance_drives_and_bands():
    ctx, store = plan_ctx([_mvp_project()], NOW)
    ctx = _small(ctx)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date")
    fc = forecast_project(ctx, store, _cfg(tp), tp, [], [])
    assert fc.target == TODAY + timedelta(weeks=3)  # from the MVP milestone
    assert fc.mvp is not None and fc.mvp.found and fc.mvp.milestone_id == "m1" and fc.mvp.name == "MVP"
    assert fc.mvp.remaining == 3
    assert fc.mvp.chance == 1.0  # 6 done in 3 weeks covers the 3 MVP issues
    assert fc.chance == 0.0 < fc.mvp.chance  # all 8 issues need 4 weeks
    assert [r.key for r, _, _ in fc.ranked] == [f"EXA-o{n}" for n in range(8)]
    assert [r.mvp for r, _, _ in fc.ranked] == [True] * 3 + [False] * 5
    assert fc.ranked[0][1:] == (1.0, "will")
    assert fc.ranked[-1][1:] == (0.0, "wont")
    assert fc.inputs["mvp_flags"] == [True] * 3 + [False] * 5 and fc.inputs["sizes"] == [1.0] * 8
    assert "No MVP milestone set" not in fc.notes


def test_missing_project_notes_not_crash():
    ctx, store = plan_ctx([_mvp_project()], NOW)
    tp = TrackedProject(linear_project_id="gone", kind="fixed_date")
    fc = forecast_project(_small(ctx), store, _cfg(tp), tp, [], [])
    assert fc.found is False
    assert "Project not found in Linear data" in fc.notes
    assert fc.chance is None and fc.ranked == []


def test_no_remaining_scope():
    done = [{"id": f"d{n}", "created_week": -6, "done_week": -1} for n in range(3)]
    ctx, store = plan_ctx([{"id": "p1", "issues": done}], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope", target=TODAY + timedelta(weeks=2))
    fc = forecast_project(_small(ctx), store, _cfg(tp), tp, [], [])
    assert fc.remaining == 0 and fc.chance == 1.0
    assert "No remaining scope" in fc.notes
    assert fc.finish == (TODAY, TODAY, TODAY)


def test_target_in_past_is_zero():
    ctx, store = plan_ctx([_growth_project()], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope", target=TODAY - timedelta(days=1))
    fc = forecast_project(_small(ctx), store, _cfg(tp), tp, [], [])
    assert fc.chance == 0.0
    assert "Target date has passed" in fc.notes


def test_no_mvp_milestone_note():
    ctx, store = plan_ctx([_mvp_project(milestone=False)], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date", target=TODAY + timedelta(weeks=3))
    fc = forecast_project(_small(ctx), store, _cfg(tp), tp, [], [])
    assert fc.mvp is not None and fc.mvp.found is False and fc.mvp.chance is None
    assert "No MVP milestone set" in fc.notes
    assert not any(r.mvp for r, _, _ in fc.ranked)
    # Fixed scope has no MVP.
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope")
    assert forecast_project(_small(ctx), store, _cfg(tp), tp, [], []).mvp is None


def test_finish_beyond_horizon_is_none():
    ctx, store = plan_ctx([_growth_project(done_per_week=1, added_per_week=3, remaining=10)], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope", target=TODAY + timedelta(weeks=4))
    fc = forecast_project(_small(ctx, horizon=12), store, _cfg(tp), tp, [], [])
    assert fc.finish == (None, None, None)
    assert fc.chance == 0.0


def test_share_defaults_to_active_tracked_projects():
    # Too little own history: team throughput x share, marked assumed.
    young = {"id": "p2", "name": "Beta", "issues": [{"id": f"y{n}", "created_week": -1} for n in range(5)]}
    done = {"id": "p3", "name": "Gamma", "status": "completed",
            "issues": [{"id": f"g{n}", "created_week": -12, "done_week": -(n % 12) - 1} for n in range(24)]}
    ctx, store = plan_ctx([_growth_project(), young, done], NOW)
    ctx = _small(ctx)
    tracked = [TrackedProject(linear_project_id=p, kind="fixed_scope") for p in ("p1", "p2", "p3")]
    fc = forecast_project(ctx, store, _cfg(*tracked), tracked[1], [], [])
    assert fc.basis.done == "assumed"
    team = forecast_project(ctx, store, _cfg(*tracked), tracked[1].model_copy(update={"share": 1.0}), [], [])
    # p3 is completed, so two active tracked projects: share 1/2.
    assert fc.inputs["done_samples"] == [x / 2 for x in team.inputs["done_samples"]]


def test_backtest_rows_segments():
    done = _growth_project(pid="c1", done_per_week=3, added_per_week=1, remaining=0, weeks=20, status="completed")
    ctx, store = plan_ctx([done], NOW)
    rows = backtest_rows(_small(ctx), store, "items")
    by_seg = {r.segment: r for r in rows}
    assert set(by_seg) == {"items:growth", "items:no_growth"}
    for r in rows:
        assert r.metric_id == "plan.backtest_calibration" and r.period_kind == "window"
        assert r.n > 0 and 0.0 <= r.value <= 1.0
        assert r.extras["unit"] == "items"
    # Steady growth: modelling it meets P85; ignoring it is too optimistic.
    assert by_seg["items:growth"].value == 1.0 > by_seg["items:no_growth"].value


def test_backtest_rows_for_both_units_write_together(tmp_path):
    # Ruling Q18: items and points rows must not share a row key, or one snapshot write fails.
    done = _growth_project(pid="c1", done_per_week=3, added_per_week=1, remaining=0, weeks=20, status="completed")
    ctx, store = plan_ctx([done], NOW, store_root=tmp_path / "d")
    rows = backtest_rows(_small(ctx), store, "items") + backtest_rows(_small(ctx), store, "points")
    assert len({r.key() for r in rows}) == 4
    assert write_snapshots(store, rows) == 4


def _cli_data(tmp_path, tps):
    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    team = synth_config().model_copy(update={"people": [p for p in synth_config().people if p.id in VETERANS]})
    save_team(team, data / "config" / "teams" / "exa.yaml")
    save_planning(_cfg(*tps), writable_planning_path(data))
    return data


def test_project_json_has_no_assignees(tmp_path):
    data = tmp_path / "data"
    proj = _mvp_project()
    for s in proj["issues"]:
        s["title"] = f"Ticket {s['id']}"
    plan_ctx([proj], NOW, store_root=data)
    store = JsonlStore(data)
    store.upsert([i.model_copy(update={"assignee_id": "ada"}) for i in store.load(Issue)])
    data = _cli_data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_date")])
    base = ["--config", str(CATALOGUE.parent), "--data", str(data), "--now", NOW.isoformat(), "--json"]
    r = runner.invoke(app, ["plan", "project", "Alpha", *base])
    assert r.exit_code == 0, r.output
    assert "ada" not in r.output.lower()
    out = json.loads(r.output)
    assert out["found"] is True and out["mvp"]["found"] is True
    assert set(out["finish"]) == {"p50", "p85", "p95"}
    assert all("assignee" not in json.dumps(i) for i in out["ranked"])
    r = runner.invoke(app, ["plan", "by-date", "p1", "--date", (TODAY + timedelta(weeks=3)).isoformat(),
                            "--cut", "3", *base])
    assert r.exit_code == 0, r.output
    assert "ada" not in r.output.lower()
    out = json.loads(r.output)
    assert out["cut_chance"] == out["mvp"]["chance"] == 1.0


def test_project_cli_growth_option(tmp_path):
    data = tmp_path / "data"
    plan_ctx([_growth_project()], NOW, store_root=data)
    data = _cli_data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_scope")])
    base = ["--config", str(CATALOGUE.parent), "--data", str(data), "--now", NOW.isoformat()]
    r = runner.invoke(app, ["plan", "project", "p1", "--growth", "none", "--json", *base])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["finish"]["p50"] == (TODAY + timedelta(weeks=5)).isoformat()
    r = runner.invoke(app, ["plan", "project", "p1", *base])
    assert r.exit_code == 0, r.output
    assert "P50 " + (TODAY + timedelta(weeks=10)).isoformat() in r.output
    r = runner.invoke(app, ["plan", "project", "p1", "--growth", "bogus", *base])
    assert r.exit_code != 0


# ------------------------------------------------------------------ fix round (Rulings Q8, Q9)


def _count_sims(monkeypatch):
    calls = []
    real = fmod.simulate_scope

    def counting(*a, **kw):
        calls.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(fmod, "simulate_scope", counting)
    return calls


def _completed(pid="c1", weeks=20):
    return _growth_project(pid=pid, done_per_week=3, added_per_week=1, remaining=0, weeks=weeks,
                           status="completed")


def test_backtest_cache_skips_recompute(monkeypatch):
    ctx, store = plan_ctx([_completed()], NOW)
    ctx = _small(ctx)
    calls = _count_sims(monkeypatch)
    first = backtest_rows(ctx, store, "items")
    assert calls and store.read_state("plan_backtest_cache")
    calls.clear()
    second = backtest_rows(ctx, store, "items")
    assert calls == []
    assert [(r.segment, r.value, r.n) for r in second] == [(r.segment, r.value, r.n) for r in first]


def test_backtest_cache_key_change_recomputes(monkeypatch):
    ctx, store = plan_ctx([_completed()], NOW)
    ctx = _small(ctx)
    calls = _count_sims(monkeypatch)
    backtest_rows(ctx, store, "items")
    for update in ({"plan_backtest_trials": 50}, {"plan_horizon_weeks": 60}, {"plan_own_window_weeks": 6}):
        calls.clear()
        params = ctx.catalogue.params.model_copy(update=update)
        changed = dataclasses.replace(ctx, catalogue=ctx.catalogue.model_copy(update={"params": params}))
        backtest_rows(changed, store, "items")
        assert calls, update
    calls.clear()
    backtest_rows(ctx, store, "points")  # the unit is part of the key too
    assert calls


def test_backtest_reestimate_recomputes(monkeypatch, tmp_path):
    proj = _completed()
    for s in proj["issues"]:
        s["points"] = 3
    ctx, store = plan_ctx([proj], NOW, store_root=tmp_path)
    calls = _count_sims(monkeypatch)
    backtest_rows(_small(ctx), store, "points")
    calls.clear()
    backtest_rows(_small(ctx), store, "points")
    assert calls == []
    next(s for s in proj["issues"] if s.get("done_week") == -3)["points"] = 5  # re-estimated
    ctx, store = plan_ctx([proj], NOW, store_root=tmp_path)
    backtest_rows(_small(ctx), store, "points")
    assert calls


def _late_project(shift=0, cancel_late=False):
    """Done 2 a week in weeks -12..-3; issue x stays open, or is canceled in week -1 (after the
    last done week). `shift` moves every offset back so the same dates sit under a later `now`."""
    issues = [{"id": f"l{w}-{n}", "created_week": -21 - shift, "done_week": w - shift}
              for w in range(-12, -2) for n in range(2)]
    x = {"id": "x", "created_week": -21 - shift}
    if cancel_late:
        x["canceled_week"] = -1 - shift
    return {"id": "c1", "status": "completed", "issues": issues + [x]}


def test_backtest_late_cancel_recomputes_but_empty_weeks_dont(monkeypatch, tmp_path):
    ctx, store = plan_ctx([_late_project()], NOW, store_root=tmp_path)
    calls = _count_sims(monkeypatch)
    before = backtest_rows(_small(ctx), store, "items")
    # A week later with no changes: one more empty closed week keeps the cache entry.
    calls.clear()
    ctx, store = plan_ctx([_late_project(shift=1)], NOW + timedelta(weeks=1), store_root=tmp_path)
    backtest_rows(_small(ctx), store, "items")
    assert calls == []
    # An issue canceled after the last done week changes remaining, so the entry is recomputed.
    ctx, store = plan_ctx([_late_project(cancel_late=True)], NOW, store_root=tmp_path)
    after = backtest_rows(_small(ctx), store, "items")
    assert calls
    assert {r.n for r in after} == {r.n for r in before} == {9}


def test_backtest_cache_pruned_to_this_run(tmp_path):
    keep, drop = _completed("c1"), _completed("c2")
    ctx, store = plan_ctx([keep, drop], NOW, store_root=tmp_path)
    backtest_rows(_small(ctx), store, "items")
    state = store.read_state("plan_backtest_cache")
    assert {k.split("|")[0] for k in state} == {"c1", "c2"}
    stale = {"c1|items|v0|old": {"growth": 0, "no_growth": 0, "n": 1},
             "c1|points|v1|other-unit": {"growth": 0, "no_growth": 0, "n": 1}}
    store.write_state("plan_backtest_cache", {**state, **stale})
    drop["status"] = "started"  # reopened: no longer completed
    ctx, store = plan_ctx([keep, drop], NOW, store_root=tmp_path)
    backtest_rows(_small(ctx), store, "items")
    after = store.read_state("plan_backtest_cache")
    items = [k for k in after if k.split("|")[1] == "items"]
    assert len(items) == 1 and items[0].startswith("c1|") and items[0] in state
    assert "c1|points|v1|other-unit" in after  # other units' entries are left alone


def test_backtest_skips_ramp_windows_without_done():
    # Created 21 weeks ago, nothing done for the first 11 weeks, then 2 a week.
    issues = [{"id": f"r{w}-{n}", "created_week": -21, "done_week": w} for w in range(-10, 0) for n in range(2)]
    ctx, store = plan_ctx([{"id": "c1", "status": "completed", "issues": issues}], NOW)
    rows = backtest_rows(_small(ctx), store, "items")
    # Series weeks 0..20 with done from index 11: only k = 12..19 have own done history.
    assert {r.n for r in rows} == {8}


@pytest.mark.timing
def test_backtest_default_params_is_quick():
    projects = [_completed(pid=f"c{i}", weeks=40) for i in range(5)]
    ctx, store = plan_ctx(projects, NOW)
    started = time.perf_counter()
    rows = backtest_rows(ctx, store, "items")
    assert time.perf_counter() - started < 10.0  # generous: first run, nothing cached
    assert all(r.n > 0 for r in rows)


def test_remaining_zero_with_past_target_is_certain():
    done = [{"id": f"d{n}", "created_week": -6, "done_week": -1} for n in range(3)]
    ctx, store = plan_ctx([{"id": "p1", "issues": done}], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_scope", target=TODAY - timedelta(weeks=1))
    fc = forecast_project(_small(ctx), store, _cfg(tp), tp, [], [])
    assert fc.chance == 1.0
    assert "No remaining scope" in fc.notes and "Target date has passed" not in fc.notes


def test_mvp_borrowed_growth_from_project():
    # The project has 13 weeks of own growth; the MVP issues joined last week, so the milestone
    # has no history and borrows the project's ratio (no completed projects, so no pooled ratio).
    proj = _growth_project(milestones=[{"id": "m1", "name": "MVP"}])
    proj["issues"] += [{"id": f"mvp{n}", "created_week": -1, "sort": -10.0 + n, "milestone": "m1"}
                       for n in range(3)]
    ctx, store = plan_ctx([proj], NOW)
    ctx = _small(ctx)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date", target=TODAY + timedelta(weeks=1))
    fc = forecast_project(ctx, store, _cfg(tp), tp, [], [])
    assert fc.mvp.basis == Basis("own", "borrowed")
    assert fc.mvp.remaining == 3
    # 4 done a week minus ~2.2 borrowed growth can't clear 3 in one week; without growth it can.
    assert fc.mvp.chance == 0.0
    assert forecast_project(ctx, store, _cfg(tp), tp, [], [], growth_mult=0.0).mvp.chance == 1.0


def test_mvp_basis_none_when_missing_and_points_coverage_note():
    ctx, store = plan_ctx([_mvp_project(milestone=False)], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date", target=TODAY + timedelta(weeks=3))
    assert forecast_project(_small(ctx), store, _cfg(tp), tp, [], []).mvp.basis is None
    proj = _mvp_project()
    for s in proj["issues"]:
        if s["id"] in ("o0", "o1"):
            s["points"] = 3
    ctx, store = plan_ctx([proj], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date", unit="points")
    fc = forecast_project(_small(ctx), store, _cfg(tp), tp, [], [])
    assert fc.unit == "points"
    assert "estimate coverage 25%" in fc.notes  # 2 of 8 remaining issues estimated


def _flag_kinds_and_thin(ctx, store, fc):
    from em.model import Project
    from em.plan.config import PlanFlags
    from em.plan.track import flags_for, snapshot_of, tracked_series

    series = tracked_series(ctx, {p.id: p for p in store.load(Project)}, "p1", fc.unit)
    flags = flags_for([snapshot_of(fc, series, "EXA")], series, PlanFlags(), TODAY, [])
    return [f for f in flags if f.kind == "thin_data"]


def test_mvp_rollout_growth_is_borrowed_not_own_zeros():
    # Ruling Q15: a milestone carved out of an existing backlog this week has no growth history of
    # its own yet: it borrows the growing project's ratio instead of an "own" run of zeros.
    from em.plan.history import update_milestone_seen

    proj = _growth_project(milestones=[{"id": "m1", "name": "MVP", "target": TODAY + timedelta(weeks=6)}])
    for s in [s for s in proj["issues"] if s.get("done_week") is None][:5]:
        s["milestone"] = "m1"
    ctx, store = plan_ctx([proj], NOW)
    ctx = _small(ctx)
    update_milestone_seen(store, ctx.issues, TODAY)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date")
    fc = forecast_project(ctx, store, _cfg(tp), tp, [], [])
    assert fc.basis.growth == "own"
    assert fc.mvp.basis.growth == "borrowed"
    assert any(a > 0 for a in fc.mvp.add_samples)
    assert _flag_kinds_and_thin(ctx, store, fc) == []

    # Too young for a ratio of its own and no completed projects: unknown, so thin data.
    young = {"id": "p1", "name": "Alpha",
             "milestones": [{"id": "m1", "name": "MVP", "target": TODAY + timedelta(weeks=6)}],
             "issues": [{"id": f"y{n}", "created_week": -2, "milestone": "m1", "sort": float(n)} for n in range(4)]}
    ctx, store = plan_ctx([young], NOW)
    ctx = _small(ctx)
    update_milestone_seen(store, ctx.issues, TODAY)
    fc = forecast_project(ctx, store, _cfg(tp), tp, [], [])
    assert fc.mvp.basis.growth == "unknown"
    thin = _flag_kinds_and_thin(ctx, store, fc)
    assert thin and "MVP scope growth unknown" in thin[0].text
