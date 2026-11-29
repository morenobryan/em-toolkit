"""Velocity (points done per period) and commitment (say/do, scope change, carryover)."""

from __future__ import annotations

from datetime import datetime, timedelta
from statistics import mean, stdev

from em.metrics.flow import done_between
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.metrics.timeline import IssueTimeline
from em.periods import Period

COMMITMENT_IDS = (
    "commitment.say_do",
    "commitment.scope_added",
    "commitment.scope_removed",
    "commitment.carryover_points",
    "commitment.carryover_items",
)
EPS = timedelta(microseconds=1)


def _pts(v: float | None) -> float:
    return v or 0.0


def _ratio(num: float, den: float) -> float | None:
    return num / den if den else None


def compute_velocity(ctx: ComputeContext) -> list[MetricRow]:
    periods = ctx.area_cycles("velocity") if ctx.team.cycles.enabled else ctx.area_weeks("velocity")
    rows: list[MetricRow] = []
    series: list[float] = []
    window = ctx.catalogue.params.velocity_window
    cycle_ids = {f"cycle-{c.number}": c.id for c in ctx.cycles}

    for p in periods:
        if p.start > ctx.now:
            continue  # future period: nothing to report
        open_period = p.end > ctx.now
        if p.kind == "cycle":
            cid = cycle_ids[p.id]
            done = [t for t in ctx.timelines.values()
                    if t.done_at is not None and t.cycle_at(t.done_at) == cid]
        else:
            done = done_between(ctx, p.start, p.end)
        est = [t for t in done if t.points is not None]
        total = float(sum(t.points for t in est))
        if not open_period:  # Ruling R5: open periods stay out of rolling windows
            series.append(total)
        rows.append(make_row(ctx, "velocity.points", p, total, len(done), _ratio(len(est), len(done))))

        win = series[-window:]
        m = mean(win) if win else None
        rows.append(make_row(ctx, "velocity.rolling_mean", p, m, len(win), 1.0 if win else None))
        cv = stdev(win) / m if len(win) >= 2 and m else None
        rows.append(make_row(ctx, "velocity.cv", p, cv, len(win), 1.0))

        if p.kind == "cycle":
            rows += _commitment_rows(ctx, p, cycle_ids[p.id])
        else:
            rows += _not_configured(ctx, p)
    return rows


def _not_configured(ctx: ComputeContext, p: Period) -> list[MetricRow]:
    out = []
    for mid in COMMITMENT_IDS:
        row = make_row(ctx, mid, p, None, 0, None)
        out.append(row.model_copy(update={"status": "not_configured", "value": None}))
    return out


def _membership(t: IssueTimeline, cid: str, start: datetime, end: datetime):
    """(in cycle at start, time it joined after start, time it left before end)."""
    at_start = t.cycle_at(start) == cid
    member = at_start
    joined: datetime | None = None
    left: datetime | None = None
    for when, _ in t.cycles:
        if not (start < when < end):
            continue
        now_in = t.cycle_at(when) == cid
        if now_in and not member:
            member = True
            left = None
            if not at_start and joined is None:
                joined = when
        elif member and not now_in:
            member = False
            left = when
    return at_start, joined, left


def _commitment_rows(ctx: ComputeContext, p: Period, cid: str) -> list[MetricRow]:
    committed: list[IssueTimeline] = []
    added: list[tuple[IssueTimeline, datetime]] = []
    removed: list[tuple[IssueTimeline, datetime]] = []
    carry: list[IssueTimeline] = []
    for t in ctx.timelines.values():
        at_start, joined, left = _membership(t, cid, p.start, p.end)
        if at_start:
            committed.append(t)
        if joined is not None:
            added.append((t, joined))
        if left is not None and not (t.done_at is not None and t.done_at < left):
            removed.append((t, left))
        if (t.cycle_at(p.end - EPS) == cid and not (t.done_at is not None and t.done_at < p.end)
                and t.category_at(p.end - EPS) != "canceled"):  # a canceled item carries nothing over (I5)
            carry.append(t)

    c_pts = sum(_pts(t.points_at(p.start)) for t in committed)
    done_c = sum(_pts(t.points_at(p.start)) for t in committed if t.done_at is not None and t.done_at < p.end)
    est_c = sum(1 for t in committed if t.points_at(p.start) is not None)
    n_c = len(committed)
    add_pts = sum(_pts(t.points_at(when)) for t, when in added)
    rem_pts = sum(_pts(t.points_at(when)) for t, when in removed)
    carry_pts = sum(_pts(t.points) for t in carry)

    rows = [
        make_row(ctx, "commitment.say_do", p, _ratio(done_c, c_pts), n_c, _ratio(est_c, n_c),
                 extras={"committed_points": c_pts, "completed_committed_points": done_c}),
        make_row(ctx, "commitment.scope_added", p, float(add_pts), len(added), 1.0),
        make_row(ctx, "commitment.scope_removed", p, float(rem_pts), len(removed), 1.0),
        make_row(ctx, "commitment.carryover_points", p, float(carry_pts), len(carry), 1.0),
        make_row(ctx, "commitment.carryover_items", p, float(len(carry)), len(carry), 1.0),
    ]
    if p.end > ctx.now:  # end-dependent metrics are undefined until the cycle ends (R5)
        end_dependent = {"commitment.say_do", "commitment.scope_removed",
                         "commitment.carryover_points", "commitment.carryover_items"}
        rows = [r.model_copy(update={"status": "insufficient_data", "value": None})
                if r.metric_id in end_dependent and r.status != "not_configured" else r
                for r in rows]
    return rows
