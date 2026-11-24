"""Estimation metrics: points next to items, coverage, re-estimation, size vs. cycle time."""

from __future__ import annotations

from datetime import timedelta

from em.metrics.flow import cycle_days, done_between
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.periods import Period
from em.stats.spearman import spearman_ci
from em.stats.summary import iqr, median, p85


def _ratio(num: float, den: float) -> float | None:
    return num / den if den else None


def compute_estimation(ctx: ComputeContext) -> list[MetricRow]:
    rows: list[MetricRow] = []
    window_weeks = ctx.catalogue.params.estimation_window_weeks
    for wk in ctx.area_weeks("estimation"):
        if wk.start > ctx.now:
            continue  # future week
        rows += _week_rows(ctx, wk)
        rows += _window_rows(ctx, wk, window_weeks)
    return rows


def _week_rows(ctx: ComputeContext, wk: Period) -> list[MetricRow]:
    done = done_between(ctx, wk.start, wk.end)
    n = len(done)
    est = [t for t in done if t.points is not None]
    pts = sum(t.points for t in est)
    return [
        make_row(ctx, "estimation.items_completed", wk, float(n), n, 1.0),
        make_row(ctx, "estimation.points_completed", wk, float(pts), len(est), _ratio(len(est), n)),
        make_row(ctx, "estimation.points_per_item", wk, _ratio(pts, len(est)), len(est), _ratio(len(est), n)),
        make_row(ctx, "estimation.coverage", wk, _ratio(len(est), n), n, 1.0 if n else None),
        make_row(ctx, "estimation.reestimation_rate", wk, _ratio(sum(t.reestimated for t in done), n), n,
                 1.0 if n else None),
    ]


def _window_rows(ctx: ComputeContext, wk: Period, weeks: int) -> list[MetricRow]:
    # Trailing window ending at this week's end, never reaching before the first computed week.
    start = max(wk.end - timedelta(weeks=weeks), ctx.area_weeks("estimation")[0].start)
    win = Period(kind="window", id=wk.id, start=start, end=wk.end)
    pairs = [(t.points, cycle_days(t)) for t in done_between(ctx, win.start, win.end)]
    pairs = [(p, c) for p, c in pairs if p is not None and c is not None]
    total_done = len(done_between(ctx, win.start, win.end))
    coverage = _ratio(len(pairs), total_done)

    out: list[MetricRow] = []
    for size in sorted({p for p, _ in pairs}):
        cts = [c for p, c in pairs if p == size]
        out.append(make_row(ctx, "estimation.cycle_time_by_size", win, median(cts), len(cts), coverage,
                            segment=f"{size:g}", extras={"p85": p85(cts), "iqr": iqr(cts)}))

    rho, lo, hi = spearman_ci([p for p, _ in pairs], [c for _, c in pairs],
                              ctx.catalogue.params.bootstrap_resamples, ctx.catalogue.params.seed)
    out.append(make_row(ctx, "estimation.signal_strength", win, rho, len(pairs), coverage,
                        extras={"ci_low": lo, "ci_high": hi}))
    return out
