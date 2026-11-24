"""Per-engineer normalization: effective engineers and throughput per effective engineer."""

from __future__ import annotations

from em.metrics.flow import done_between
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.team import effective_engineers, local_dates


def compute_engineers(ctx: ComputeContext) -> list[MetricRow]:
    rows: list[MetricRow] = []
    for wk in ctx.area_weeks("engineers"):
        if wk.start > ctx.now:
            continue  # future week
        start, end = local_dates(wk, ctx.team.timezone)
        eff = effective_engineers(ctx.team, start, end)
        n_people = len(ctx.team.people)
        rows.append(make_row(ctx, "team.effective_engineers", wk, eff, n_people, 1.0,
                             extras={"curve": ctx.team.ramp.curve}))
        done = len(done_between(ctx, wk.start, wk.end))
        value = done / eff if eff > 0 else None
        rows.append(make_row(ctx, "team.throughput_per_engineer", wk, value, done,
                             1.0 if value is not None else None,
                             extras={"effective_engineers": eff}))
    return rows
