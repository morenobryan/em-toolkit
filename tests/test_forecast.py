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
