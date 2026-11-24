"""Monte Carlo forecasts and backtest-quality rows from weekly throughput."""

from __future__ import annotations

from typing import Literal

from em.metrics.flow import done_between
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.periods import Period
from em.stats.montecarlo import Forecast, backtest, how_many, when_done

Unit = Literal["items", "points"]


def _closed_weeks(ctx: ComputeContext) -> list[Period]:
    return [w for w in ctx.area_weeks("forecast") if w.end <= ctx.now]  # R5: open weeks excluded


def weekly_series(ctx: ComputeContext, unit: Unit, weeks: list[Period] | None = None) -> list[float]:
    out: list[float] = []
    for wk in weeks if weeks is not None else _closed_weeks(ctx):
        done = done_between(ctx, wk.start, wk.end)
        if unit == "items":
            out.append(float(len(done)))
        else:
            out.append(float(sum(t.points for t in done if t.points is not None)))
    return out


def _window_series(ctx: ComputeContext, unit: Unit) -> list[float]:
    return weekly_series(ctx, unit)[-ctx.catalogue.params.mc_window_weeks:]


def forecast_how_many(ctx: ComputeContext, unit: Unit, weeks: int) -> Forecast:
    p = ctx.catalogue.params
    return how_many(_window_series(ctx, unit), weeks, p.mc_trials, p.seed)


def forecast_when(ctx: ComputeContext, unit: Unit, target: float) -> Forecast:
    p = ctx.catalogue.params
    return when_done(_window_series(ctx, unit), target, p.mc_trials, p.seed)


def compute_forecast_rows(ctx: ComputeContext) -> list[MetricRow]:
    closed = _closed_weeks(ctx)
    if not closed:
        return []
    p = ctx.catalogue.params
    latest = closed[-1]
    period = Period(kind="window", id=latest.id, start=latest.start, end=latest.end)
    rows: list[MetricRow] = []
    for unit in ("items", "points"):
        series = weekly_series(ctx, unit, closed)
        if len(series) >= p.mc_window_weeks + p.backtest_horizon_weeks:
            res = backtest(series, p.mc_window_weeks, p.backtest_horizon_weeks, p.mc_trials, p.seed)
            n, cal, err = res.n_windows, res.calibration_p85, res.median_ape_p50
        else:
            n, cal, err = 0, None, None
        extras = {"window": p.mc_window_weeks, "horizon": p.backtest_horizon_weeks}
        for mid, value in (("forecast.backtest_calibration", cal), ("forecast.backtest_error", err)):
            row = make_row(ctx, mid, period, value, n, 1.0 if n else None, segment=unit, extras=extras)
            if unit == "points" and ctx.team.section_status("estimates") == "needs_review":
                row = row.model_copy(update={"status": "not_configured", "value": None})
            rows.append(row)
    return rows
