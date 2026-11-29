from em.metrics.forecast import compute_forecast_rows, forecast_how_many, forecast_when
from fixtures.synth import synth_ctx


def test_backtest_rows_for_both_units():
    rows = compute_forecast_rows(synth_ctx())
    for mid in ("forecast.backtest_calibration", "forecast.backtest_error"):
        assert {r.segment for r in rows if r.metric_id == mid} == {"items", "points"}


def test_rows_at_latest_closed_week_with_insufficient_history():
    ctx = synth_ctx(weeks=8)
    rows = compute_forecast_rows(ctx)
    closed = [w for w in ctx.weeks if w.end <= ctx.now]
    assert {r.period for r in rows} == {closed[-1].id}
    assert all(r.period_kind == "window" and "open_period" not in r.extras for r in rows)
    # 8 weeks is fewer than window + horizon: no value, n 0
    assert all(r.value is None and r.n == 0 for r in rows)
    assert rows[0].extras == {"window": 12, "horizon": 2}


def test_points_not_configured_when_estimates_need_review():
    ctx = synth_ctx()
    ctx.team.estimates.review.status = "needs_review"
    rows = compute_forecast_rows(ctx)
    assert {r.status for r in rows if r.segment == "points"} == {"not_configured"}
    assert "not_configured" not in {r.status for r in rows if r.segment == "items"}


def test_backtest_values_with_full_history():
    rows = compute_forecast_rows(synth_ctx())
    cal = next(r for r in rows if r.metric_id == "forecast.backtest_calibration" and r.segment == "items")
    assert cal.n == 13 and 0 <= cal.value <= 1 and cal.status == "ok"


def test_forecast_helpers_deterministic():
    ctx = synth_ctx()
    a = forecast_how_many(ctx, "items", 2)
    assert a == forecast_how_many(ctx, "items", 2) and a.p85 <= a.p50
    w = forecast_when(ctx, "items", 10)
    assert w.p50 <= w.p85 <= w.p95


def test_forecasts_ignore_open_week():
    # now falls inside W45, so W45 (6 items done) is open and must not enter the series.
    from em.metrics.flow import compute_flow
    from em.stats.montecarlo import how_many, when_done
    from fixtures.synth import at

    ctx = synth_ctx(now=at(45, 2))
    p = ctx.catalogue.params
    flow = [r for r in compute_flow(ctx) if r.metric_id == "flow.throughput"]
    weekly = [r.value for r in flow if r.period < "2026-W45"]
    closed = weekly[-p.mc_window_weeks:]
    assert forecast_how_many(ctx, "items", 2) == how_many(closed, 2, p.mc_trials, p.seed)
    assert forecast_when(ctx, "items", 10) == when_done(closed, 10, p.mc_trials, p.seed)
    # sanity: including the open week would give a different series and result
    open_wk = next(r.value for r in flow if r.period == "2026-W45")
    assert open_wk > 0
    with_open = [*weekly, open_wk][-p.mc_window_weeks:]
    assert how_many(with_open, 2, p.mc_trials, p.seed) != forecast_how_many(ctx, "items", 2)


def test_points_not_configured_for_an_unestimated_team():
    """Sweep I1 / Ruling S9: a `scale: none` team gets no points calibration."""
    from em.config import Estimates, Review
    from em.metrics.timeline import build_timelines
    from fixtures.synth import NOW
    ctx = synth_ctx()
    ctx.team.estimates = Estimates(scale="none", review=Review(status="detected"))
    ctx.timelines = build_timelines(ctx.issues, ctx.events, ctx.team, now=NOW)
    rows = compute_forecast_rows(ctx)
    pts = [r for r in rows if r.segment == "points"]
    assert pts and all(r.status == "not_configured" and r.value is None for r in pts)
    assert "not_configured" not in {r.status for r in rows if r.segment == "items"}
