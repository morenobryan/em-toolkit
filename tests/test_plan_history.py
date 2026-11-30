from datetime import UTC, datetime

import pytest

from em.compute import write_snapshots
from em.config import CatalogueParams
from em.metrics.rows import MetricRow
from em.periods import week_id
from em.plan.history import (
    Basis,
    ProjectSeries,
    choose_unit,
    joined_at,
    pooled_growth_ratio,
    project_series,
    sample_basis,
    size_of,
    team_weekly,
    update_milestone_seen,
)
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx, week_at
from fixtures.synth import TZ

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)  # Tue of 2026-W48 (open)


def wk(offset: int) -> str:
    return week_id(week_at(NOW, offset), TZ)


def test_series_dates_scope_by_join_not_creation(tmp_path):
    ctx, _ = plan_ctx([{"id": "p1", "issues": [
        {"id": "a", "created_week": -10, "joined_week": -3},
        {"id": "b", "created_week": -2, "done_week": -1},
        {"id": "x", "project": "other", "created_week": -5},  # never in p1
    ]}], NOW, tmp_path)
    s = project_series(ctx, "p1", "items")
    assert s.weeks == [wk(-3), wk(-2), wk(-1)]
    assert s.added == [0.0, 1.0, 0.0]  # a is the baseline scope; b is growth
    assert s.done == [0.0, 0.0, 1.0]
    a = next(i for i in ctx.issues if i.id == "a")
    assert week_id(joined_at(a, ctx.events), TZ) == wk(-3)
    b = next(i for i in ctx.issues if i.id == "b")
    assert joined_at(b, ctx.events) == b.created_at


def test_series_leaving_and_canceled_reduce_added(tmp_path):
    ctx, _ = plan_ctx([{"id": "p1", "issues": [
        {"id": "a", "created_week": -4, "points": 1},
        {"id": "b", "created_week": -4, "left_week": -2, "points": 2},
        {"id": "c", "created_week": -4, "canceled_week": -1, "points": 3},
        # R-T5b: in at -3, out at -2, in again at -1.
        {"id": "d", "created_week": -6, "points": 5, "project": None,
         "moves": [(-3, None, "p1"), (-2, "p1", None), (-1, None, "p1")]},
        {"id": "e", "created_week": 0, "points": 8},  # open week: not in the series
        {"id": "f", "created_week": -4, "done_week": -1},  # unestimated: median points
    ]}], NOW, tmp_path)
    items = project_series(ctx, "p1", "items")
    assert items.weeks == [wk(-4), wk(-3), wk(-2), wk(-1)]
    assert items.added == [0.0, 1.0, -2.0, 0.0]  # a, b, c, f are the baseline scope
    assert items.done == [0.0, 0.0, 0.0, 1.0]
    pts = project_series(ctx, "p1", "points")  # median of 1, 2, 3, 5, 8 = 3
    assert pts.added == [0.0, 5.0, -7.0, 2.0]
    assert pts.done == [0.0, 0.0, 0.0, 3.0]
    assert project_series(ctx, "nope", "items") == ProjectSeries(weeks=[], done=[], added=[])


def test_size_of(tmp_path):
    ctx, _ = plan_ctx([{"id": "p1", "issues": [{"id": "a", "points": 5}, {"id": "b"}]}], NOW, tmp_path)
    a, b = ctx.timelines["a"], ctx.timelines["b"]
    assert size_of(a, "items", 3.0) == 1.0
    assert size_of(a, "points", 3.0) == 5.0
    assert size_of(b, "points", 3.0) == 3.0


def _iso(offset: int) -> str:
    return week_at(NOW, offset).date().isoformat()


def test_milestone_series_uses_seen_dates(tmp_path):
    ctx, _ = plan_ctx([{"id": "p1", "milestones": [{"id": "m1", "name": "MVP"}], "issues": [
        {"id": "x", "created_week": -5, "milestone": "m1", "done_week": -1},
        {"id": "y", "created_week": -6, "joined_week": -4, "milestone": "m1"},
        {"id": "z", "created_week": -6},  # in the project, not the milestone
    ]}], NOW, tmp_path)
    # Milestone baseline: end of the first-seen week (y, -3); x was seen later, so it is growth.
    seen = {"y": f"m1@{_iso(-3)}", "x": f"m1@{_iso(-2)}"}
    s = project_series(ctx, "p1", "items", milestone_id="m1", milestone_seen=seen)
    assert s.weeks == [wk(-5), wk(-4), wk(-3), wk(-2), wk(-1)]  # from x's project join
    assert s.added == [0.0, 0.0, 0.0, 1.0, 0.0]
    assert s.done == [0.0, 0.0, 0.0, 0.0, 1.0]
    # A seen entry for another milestone is ignored: x falls back to its project join (-5),
    # which is before the milestone baseline, so it is baseline scope.
    stale = {"y": f"m1@{_iso(-3)}", "x": f"m9@{_iso(-2)}"}
    s2 = project_series(ctx, "p1", "items", milestone_id="m1", milestone_seen=stale)
    assert s2.weeks[0] == wk(-5) and s2.added == [0.0] * 5


def test_milestone_rollout_keeps_done_history_without_growth_spike(tmp_path):
    ctx, _ = plan_ctx([{"id": "p1", "milestones": [{"id": "m1"}], "issues": [
        {"id": "a", "created_week": -6, "milestone": "m1", "done_week": -4},
        {"id": "b", "created_week": -6, "milestone": "m1", "done_week": -3},
        {"id": "c", "created_week": -6, "milestone": "m1"},
    ]}], NOW, tmp_path)
    seen = {i: f"m1@{_iso(-1)}" for i in ("a", "b", "c")}  # the first update_milestone_seen run
    s = project_series(ctx, "p1", "items", milestone_id="m1", milestone_seen=seen)
    assert s.weeks == [wk(n) for n in range(-6, 0)]
    assert s.done == [0.0, 0.0, 1.0, 1.0, 0.0, 0.0]
    assert s.added == [0.0] * 6


def test_update_milestone_seen_first_seen_and_reset_on_move(tmp_path):
    ctx, store = plan_ctx([{"id": "p1", "issues": [
        {"id": "a", "milestone": "m1"}, {"id": "b", "milestone": "m1"}, {"id": "c"}]}], NOW, tmp_path)
    d1, d2, d3 = (datetime(2026, 11, d).date() for d in (20, 21, 22))
    assert update_milestone_seen(store, ctx.issues, d1) == {"a": "m1@2026-11-20", "b": "m1@2026-11-20"}
    a, b, c = sorted(ctx.issues, key=lambda i: i.id)
    moved = [a, b.model_copy(update={"project_milestone_id": "m2"}),
             c.model_copy(update={"project_milestone_id": "m1"})]
    got = update_milestone_seen(store, moved, d2)
    assert got == {"a": "m1@2026-11-20", "b": "m2@2026-11-21", "c": "m1@2026-11-21"}
    assert store.read_state("plan_milestone_seen") == got
    out = update_milestone_seen(store, [a, b.model_copy(update={"project_milestone_id": None}), moved[2]], d3)
    assert out == {"a": "m1@2026-11-20", "c": "m1@2026-11-21"}


def test_basis_own_assumed_borrowed_unknown():
    p = CatalogueParams()
    young = ProjectSeries(weeks=["W1", "W2", "W3"], done=[1.0, 0.0, 2.0], added=[3.0, 1.0, 0.0])
    done, add, basis = sample_basis(young, [4.0, 6.0], 0.5, 0.6, p)
    assert done == [2.0, 3.0] and add == pytest.approx([1.2, 1.8])
    assert basis == Basis("assumed", "borrowed")

    done, add, basis = sample_basis(young, [4.0, 6.0], 0.5, None, p)
    assert (done, add, basis) == ([2.0, 3.0], [0.0], Basis("assumed", "unknown"))

    weeks = [f"W{n}" for n in range(1, 15)]
    own = ProjectSeries(weeks=weeks, done=[float(n) for n in range(14)], added=[float(-n) for n in range(14)])
    done, add, basis = sample_basis(own, [4.0, 6.0], 0.5, 0.6, p)
    assert done == [float(n) for n in range(6, 14)]  # last 8
    assert add == [float(-n) for n in range(2, 14)]  # last 12
    assert basis == Basis("own", "own")

    idle = ProjectSeries(weeks=weeks[:5], done=[0.0] * 5, added=[2.0, 0.0, 1.0, 0.0, 0.0])
    done, add, basis = sample_basis(idle, [4.0, 6.0], 0.5, 0.6, p)
    assert (done, add, basis) == ([2.0, 3.0], [2.0, 0.0, 1.0, 0.0, 0.0], Basis("assumed", "own"))


def test_pooled_growth_ratio_and_team_weekly(tmp_path):
    ctx, store = plan_ctx([
        {"id": "old", "status": "completed", "issues": [
            {"id": f"o{n}", "created_week": -8, "done_week": -7 + n} for n in range(4)] + [
            {"id": "o9", "created_week": -6, "done_week": -2}]},  # growth 1, done 5 over 8 weeks
        {"id": "short", "status": "completed", "issues": [
            {"id": "s1", "created_week": -2, "done_week": -1}]},  # 2 weeks: too little history
        {"id": "live", "issues": [{"id": "l1", "created_week": -9}]},  # not completed
    ], NOW, tmp_path)
    assert pooled_growth_ratio(ctx, store, "items") == pytest.approx(1 / 5)  # only o9 is growth
    weekly = team_weekly(ctx, "items")
    assert len(weekly) <= ctx.catalogue.params.mc_window_weeks and sum(weekly) == 6.0
    empty_ctx, empty_store = plan_ctx([{"id": "live", "issues": [{"id": "l1"}]}], NOW, tmp_path / "e")
    assert pooled_growth_ratio(empty_ctx, empty_store, "items") is None


def test_pooled_ratio_zero_without_growth(tmp_path):
    ctx, store = plan_ctx([{"id": "p", "status": "completed", "issues": [
        {"id": f"i{n}", "created_week": -6, "done_week": -5 + n % 4} for n in range(6)]}], NOW, tmp_path)
    assert pooled_growth_ratio(ctx, store, "items") == 0.0


def test_pooled_ratio_counts_only_scope_joined_after_baseline(tmp_path):
    ctx, store = plan_ctx([{"id": "p", "status": "completed", "issues": [
        *({"id": f"b{n}", "created_week": -6, "done_week": -5 + n % 4} for n in range(6)),
        *({"id": f"g{n}", "created_week": -8, "joined_week": -4} for n in range(3)),
    ]}], NOW, tmp_path)
    assert pooled_growth_ratio(ctx, store, "items") == pytest.approx(3 / 6)


def test_start_date_sets_the_baseline(tmp_path):
    start = week_at(NOW, -4).date()
    ctx, store = plan_ctx([{"id": "p", "start": start, "status": "completed", "issues": [
        {"id": "a", "created_week": -6, "done_week": -2},
        {"id": "b", "created_week": -5, "done_week": -2},
        {"id": "c", "created_week": -3, "done_week": -1},
    ]}], NOW, tmp_path)
    s = project_series(ctx, "p", "items", start_date=start)
    assert s.weeks[0] == wk(-6) and s.added == [0.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    assert project_series(ctx, "p", "items").added == [0.0, 1.0, 0.0, 1.0, 0.0, 0.0]
    assert pooled_growth_ratio(ctx, store, "items") == pytest.approx(1 / 3)  # uses start_date


def _cal(segment: str, value: float | None, period: str = "2026-W47", day: int = 16) -> MetricRow:
    at = datetime(2026, 11, day, tzinfo=UTC)
    return MetricRow(metric_id="forecast.backtest_calibration", team="EXA", segment=segment,
                     period_kind="window", period=period, period_start=at, value=value, n=6,
                     coverage=1.0, method_version=1, data_as_of=at, computed_at=at,
                     status="ok" if value is not None else "insufficient_data")


def test_choose_unit_rule(tmp_path):
    store = JsonlStore(tmp_path / "a")
    write_snapshots(store, [_cal("items", 0.5, "2026-W46", 9), _cal("points", 0.2, "2026-W46", 9),
                            _cal("items", 0.71), _cal("points", 0.83)])
    unit, why = choose_unit(store, "EXA", "auto", True)
    assert (unit, why) == ("points", "points: better calibrated (83% vs 71%)")
    unit, why = choose_unit(store, "EXA", "auto", False)
    assert unit == "items" and "estimates" in why
    assert choose_unit(store, "EXA", "items", True)[0] == "items"

    close = JsonlStore(tmp_path / "b")
    write_snapshots(close, [_cal("items", 0.80), _cal("points", 0.84)])
    unit, why = choose_unit(close, "EXA", "auto", True)
    assert unit == "items" and "84%" in why and "80%" in why

    empty = JsonlStore(tmp_path / "c")
    assert choose_unit(empty, "EXA", "auto", True) == ("items", "items: not enough backtests")
    only_items = JsonlStore(tmp_path / "d")
    write_snapshots(only_items, [_cal("items", 0.71), _cal("points", None)])
    assert choose_unit(only_items, "EXA", "auto", True) == ("items", "items: not enough backtests")
    assert choose_unit(empty, "EXA", "points", False)[0] == "points"


def test_growth_counts_only_post_baseline_weeks():
    # Ruling Q15: weeks up to the baseline are not growth history.
    p = CatalogueParams()
    weeks = [f"W{n}" for n in range(1, 15)]
    s = ProjectSeries(weeks=weeks, done=[2.0] * 14, added=[0.0] * 12 + [1.0, 3.0], growth_from=12)
    done, add, basis = sample_basis(s, [4.0], 0.5, 0.5, p)
    assert basis == Basis("own", "borrowed") and add == [1.0] * 8  # done x the borrowed ratio
    assert sample_basis(s, [4.0], 0.5, None, p)[2] == Basis("own", "unknown")
    s = ProjectSeries(weeks=weeks, done=[2.0] * 14, added=[0.0] * 9 + [1.0] * 5, growth_from=9)
    done, add, basis = sample_basis(s, [4.0], 0.5, None, p)
    assert basis == Basis("own", "own") and add == [1.0] * 5  # only the post-baseline weeks


def test_series_exposes_the_baseline_week():
    ctx, _ = plan_ctx([{"id": "p1", "issues": [{"id": "a", "created_week": -6, "milestone": "m1"},
                                               {"id": "b", "created_week": -3}]}], NOW)
    s = project_series(ctx, "p1", "items")
    assert len(s.weeks) == 6 and s.growth_from == 1  # the first join's week is the baseline week
    seen = {"a": f"m1@{NOW.date().isoformat()}"}  # first seen in the milestone this (open) week
    m = project_series(ctx, "p1", "items", milestone_id="m1", milestone_seen=seen)
    assert len(m.weeks) == 6 and m.growth_from == 6  # no closed week after the baseline yet


def test_choose_unit_never_points_for_an_unestimated_team(tmp_path):
    """Sweep I1 / Ruling S9: `scale: none` plans in items, even when points look calibrated."""
    store = JsonlStore(tmp_path)
    write_snapshots(store, [_cal("items", 0.6), _cal("points", 0.85)])
    for requested in ("auto", "points"):
        unit, why = choose_unit(store, "EXA", requested, False, unestimated=True)
        assert unit == "items" and "estimate" in why


def test_paused_project_falls_back_to_the_team_not_zero():
    """Sweep I3: work in old weeks, but nothing in the sampled 8 weeks, is "assumed", not all zeros."""
    p = CatalogueParams()
    weeks = [f"W{n:02d}" for n in range(1, 17)]
    paused = ProjectSeries(weeks=weeks, done=[3.0] * 8 + [0.0] * 8, added=[0.0] * 16)
    done, _, basis = sample_basis(paused, [6.0, 5.0], 0.5, None, p)
    assert done == [3.0, 2.5] and basis.done == "assumed"
