"""Wellbeing metrics: share of PR activity outside working hours."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time
from zoneinfo import ZoneInfo

from em.ceremonies.workdays import is_working_day
from em.metrics.attribution import is_bot, same_login, team_prs
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.periods import week_id

DAY_START = time(8, 0)  # working window is [08:00, 19:00) on working days
DAY_END = time(19, 0)


def _is_member(ctx: ComputeContext, login: str) -> bool:
    return any(p.github and same_login(p.github, login) for p in ctx.team.people)


def _after_hours(ts: datetime, tz: ZoneInfo, holidays: set) -> bool:
    local = ts.astimezone(tz)
    return not (is_working_day(local.date(), holidays) and DAY_START <= local.time() < DAY_END)


def _events(ctx: ComputeContext) -> list[datetime]:
    prs = team_prs(ctx)
    ids = {p.id for p in prs}
    out: list[datetime] = []
    for p in prs:
        if not _is_member(ctx, p.author):
            continue
        out.append(p.created_at)
        if p.merged_at is not None:
            out.append(p.merged_at)
    for r in ctx.reviews:
        if r.pr_id in ids and not is_bot(r.author) and _is_member(ctx, r.author):
            out.append(r.submitted_at)
    return out


def compute_wellbeing(ctx: ComputeContext) -> list[MetricRow]:
    tz_name = ctx.team.timezone
    tz = ZoneInfo(tz_name)
    holidays = set(ctx.holidays)
    total: dict[str, int] = defaultdict(int)
    after: dict[str, int] = defaultdict(int)
    for ts in _events(ctx):
        wid = week_id(ts, tz_name)
        total[wid] += 1
        after[wid] += _after_hours(ts, tz, holidays)
    rows: list[MetricRow] = []
    for wk in ctx.area_weeks("pr"):
        if wk.start > ctx.now:
            continue
        n, a = total[wk.id], after[wk.id]
        rows.append(make_row(ctx, "wellbeing.after_hours_share", wk, a / n if n else None, n, 1.0,
                             extras={"after_hours": a}))
    return rows
