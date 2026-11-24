"""Flow metrics: cycle/lead time, throughput, WIP, aging WIP, efficiency, work-type mix."""

from __future__ import annotations

from datetime import timedelta

from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.metrics.timeline import IssueTimeline
from em.periods import Period
from em.stats.summary import median, p85

DAY = 86400.0
WORK_TYPES = ("feature", "defect", "debt", "risk")
AGING_WINDOW_WEEKS = 12


def done_between(ctx: ComputeContext, start, end) -> list[IssueTimeline]:
    """Timelines whose final completion falls in [start, end)."""
    return [t for t in ctx.timelines.values() if t.done_at is not None and start <= t.done_at < end]


def cycle_days(t: IssueTimeline) -> float | None:
    if t.done_at is None or t.first_active_at is None:
        return None
    return (t.done_at - t.first_active_at).total_seconds() / DAY


def _ratio(num: float, den: float) -> float | None:
    return num / den if den else None


def compute_flow(ctx: ComputeContext) -> list[MetricRow]:
    rows: list[MetricRow] = []
    for wk in ctx.area_weeks("flow"):
        if wk.start > ctx.now:
            continue  # future week
        rows += _week_rows(ctx, wk)
    return rows


def _week_rows(ctx: ComputeContext, wk: Period) -> list[MetricRow]:
    done = done_between(ctx, wk.start, wk.end)
    n_done = len(done)
    out: list[MetricRow] = []

    cts = [c for c in map(cycle_days, done) if c is not None]
    out.append(make_row(ctx, "flow.cycle_time", wk, median(cts), len(cts), _ratio(len(cts), n_done),
                        extras={"p85": p85(cts)}))

    leads = [(t.done_at - t.created_at).total_seconds() / DAY for t in done]
    out.append(make_row(ctx, "flow.lead_time", wk, median(leads), len(leads), _ratio(len(leads), n_done),
                        extras={"p85": p85(leads)}))

    out.append(make_row(ctx, "flow.throughput", wk, float(n_done), n_done, 1.0))

    # Open items at the end of the week (or now, for the in-progress week).
    as_of = min(wk.end, ctx.now)
    wip = [t for t in ctx.timelines.values()
           if t.category_at(as_of) in ("active", "waiting") and t.first_active_at is not None]
    out.append(make_row(ctx, "flow.wip", wk, float(len(wip)), len(wip), 1.0))

    recent = [c for c in map(cycle_days, done_between(ctx, wk.end - timedelta(weeks=AGING_WINDOW_WEEKS), wk.end))
              if c is not None]
    threshold = p85(recent)
    if threshold is None:
        out.append(make_row(ctx, "flow.aging_wip", wk, None, 0, None, extras={"threshold_days": None}))
    else:
        aging = [t for t in wip if (as_of - t.first_active_at).total_seconds() / DAY > threshold]
        out.append(make_row(ctx, "flow.aging_wip", wk, float(len(aging)), len(aging), 1.0,
                            extras={"threshold_days": threshold}))

    started = [t for t in done if t.first_active_at is not None]
    active = sum(t.active_seconds for t in started)
    total = active + sum(t.waiting_seconds for t in started)
    out.append(make_row(ctx, "flow.efficiency", wk, _ratio(active, total), len(started),
                        _ratio(len(started), n_done)))

    for wt in WORK_TYPES:
        count = sum(1 for t in done if t.work_type == wt)
        out.append(make_row(ctx, "flow.distribution", wk, _ratio(count, n_done), n_done, 1.0 if n_done else None,
                            segment=wt))
    return out
