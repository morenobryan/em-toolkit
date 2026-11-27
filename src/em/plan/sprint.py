"""Sprint commitment: how much to pull into the next sprint, adjusted for time off (spec §7.4).

`low` is the amount reached in 85% of trials, `high` the median; pulling in more than `high` is an
overcommit. Output carries capacity as person-days and source counts only, never person names.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from em.config import CatalogueParams
from em.metrics.rows import ComputeContext
from em.model import Issue
from em.plan.capacity import Capacity, adjusted_since, person_days, week_ratios
from em.plan.history import choose_unit, median_points, size_of, team_weekly
from em.plan.sim import amount_percentiles, simulate_by_date
from em.plan.timeoff import TimeOff
from em.store.jsonl import JsonlStore
from em.team import local_dates

Status = Literal["comfortable", "stretch", "over", "no_candidates"]


@dataclass(frozen=True)
class RankedIssue:
    id: str
    key: str
    title: str
    size: float
    mvp: bool


@dataclass
class SprintPlan:
    start: date
    end: date
    weeks: int
    source: Literal["cycle", "weeks"]
    cycle_number: int | None
    unit: str
    unit_reason: str
    low: float
    high: float
    pulled_in: float
    status: Status
    capacity: Capacity
    ratio: float
    adjusted_since: date | None
    candidates: list[RankedIssue]


def rank_issues(issues: Iterable[Issue]) -> list[Issue]:
    """Linear sort order first (unset last), then priority 1-4 (none or 0 last), then creation."""
    def key(i: Issue):
        return (i.sort_order is None, i.sort_order or 0.0,
                not i.priority, i.priority or 0, i.created_at)
    return sorted(issues, key=key)


def next_sprint(ctx: ComputeContext, params: CatalogueParams
                ) -> tuple[date, date, Literal["cycle", "weeks"], str | None]:
    """The first cycle starting after now, else the cycle containing now; without cycles (or
    with none to use) the next Monday plus `plan_sprint_weeks` weeks."""
    tz = ctx.team.timezone
    if ctx.team.cycles.enabled:
        upcoming = sorted((c for c in ctx.cycles if c.starts_at > ctx.now), key=lambda c: c.starts_at)
        current = [c for c in ctx.cycles if c.starts_at <= ctx.now < c.ends_at]
        chosen = upcoming[0] if upcoming else (current[0] if current else None)
        if chosen is not None:
            zone = ZoneInfo(tz)
            return (chosen.starts_at.astimezone(zone).date(), chosen.ends_at.astimezone(zone).date(),
                    "cycle", chosen.id)
    today = ctx.now.astimezone(ZoneInfo(tz)).date()
    start = today + timedelta(days=7 - today.weekday())
    return start, start + timedelta(weeks=params.plan_sprint_weeks), "weeks", None


def _history_weeks(ctx: ComputeContext) -> list[tuple[date, date]]:
    """The closed weeks `team_weekly` samples, as local [start, end) dates."""
    closed = [w for w in ctx.area_weeks("forecast") if w.end <= ctx.now]
    return [local_dates(w, ctx.team.timezone) for w in closed[-ctx.catalogue.params.mc_window_weeks:]]


def _is_open(ctx: ComputeContext, issue: Issue) -> bool:
    t = ctx.timelines.get(issue.id)
    return t is None or (t.done_at is None and not t.canceled)


def plan_sprint(ctx: ComputeContext, store: JsonlStore, holidays: Iterable[date],
                time_off: Iterable[TimeOff], extra_out_days: float = 0.0,
                candidate_keys: list[str] | None = None) -> SprintPlan:
    params = ctx.catalogue.params
    holidays, records = list(holidays), list(time_off)
    start, end, source, cycle_id = next_sprint(ctx, params)
    weeks = max(1, round((end - start).days / 7))
    unit, reason = choose_unit(store, ctx.team.key, "auto",
                               ctx.team.section_status("estimates") != "needs_review")
    samples = team_weekly(ctx, unit)
    future = [(start + timedelta(weeks=i), start + timedelta(weeks=i + 1)) for i in range(weeks)]
    ratios = week_ratios(ctx.team, future, _history_weeks(ctx), holidays, records,
                         [extra_out_days / weeks] * weeks)

    if candidate_keys is not None:
        wanted = set(candidate_keys)
        issues = [i for i in ctx.issues if i.key in wanted]
    elif cycle_id is not None:
        issues = [i for i in ctx.issues if i.cycle_id == cycle_id and _is_open(ctx, i)]
    else:
        issues = []
    med = median_points(ctx)
    candidates = [
        RankedIssue(id=i.id, key=i.key, title=i.title, mvp=False,
                    size=size_of(ctx.timelines[i.id], unit, med) if i.id in ctx.timelines
                    else (1.0 if unit == "items" else med))
        for i in rank_issues(issues)]
    pulled = sum(c.size for c in candidates)

    sim = simulate_by_date(pulled, samples, [0.0], ratios, weeks, params.mc_trials, params.seed)
    low, high = amount_percentiles(sim)
    status: Status = ("no_candidates" if not candidates else "over" if pulled > high
                      else "stretch" if pulled > low else "comfortable")

    cycle_number = next((c.number for c in ctx.cycles if c.id == cycle_id), None)
    cap = person_days(ctx.team, start, end, holidays, records)
    return SprintPlan(
        start=start, end=end, weeks=weeks, source=source, cycle_number=cycle_number,
        unit=unit, unit_reason=reason, low=low, high=high, pulled_in=pulled, status=status,
        capacity=cap, ratio=sum(ratios) / len(ratios), adjusted_since=adjusted_since(records),
        candidates=candidates)
