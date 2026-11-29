"""Sprint commitment: how much to pull into the next sprint, adjusted for time off (spec §7.4).

`low` is the amount reached in 85% of trials, `high` the median; pulling in more than `high` is an
overcommit. Output carries capacity as person-days and source counts only, never person names.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from em.config import CatalogueParams
from em.metrics.rows import ComputeContext
from em.model import Issue
from em.plan.capacity import Capacity, adjusted_since, part_of_week, person_days, typical_week, week_ratios
from em.plan.history import choose_unit, history_weeks, median_points, size_of, team_weekly
from em.plan.sim import amount_percentiles, simulate_by_date
from em.plan.timeoff import TimeOff, calendar_unreadable
from em.store.jsonl import JsonlStore
from em.team import local_dates

Status = Literal["comfortable", "stretch", "over", "no_candidates", "no_history"]
NO_HISTORY = "no history yet"  # Ruling S10: no closed history week has throughput to sample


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
    low: float | None  # None with no history (Ruling S10)
    high: float | None
    pulled_in: float
    status: Status
    capacity: Capacity
    ratio: float
    adjusted_since: date | None
    candidates: list[RankedIssue]
    days_left: int | None = None  # the current cycle's days left (from today) when it is the one planned
    calendar_unreadable: int = 0  # members whose calendar the latest import could not read (Ruling Q17)
    note: str | None = None  # NO_HISTORY when there is no history to simulate from
    # What the planning page needs to rerun the simulation with other days out (not in sprint_json).
    inputs: dict = field(default_factory=dict)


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


def _is_open(ctx: ComputeContext, issue: Issue) -> bool:
    t = ctx.timelines.get(issue.id)
    return t is None or (t.done_at is None and not t.canceled)


def plan_sprint(ctx: ComputeContext, store: JsonlStore, holidays: Iterable[date],
                time_off: Iterable[TimeOff], extra_out_days: float = 0.0,
                candidate_keys: list[str] | None = None) -> SprintPlan:
    params = ctx.catalogue.params
    holidays, records = list(holidays), list(time_off)
    start, end, source, cycle_id = next_sprint(ctx, params)
    today = ctx.now.astimezone(ZoneInfo(ctx.team.timezone)).date()
    days_left: int | None = None
    if start < today:
        # The current cycle (no upcoming one): plan only what is left of it, from today, with a
        # partial final week as for a project target (Ruling Q14).
        start, days_left = today, (end - today).days
    weeks = max(1, -(-days_left // 7)) if days_left is not None else max(1, round((end - start).days / 7))
    final_fraction = part_of_week(start + timedelta(weeks=weeks - 1), end, holidays) if days_left is not None else 1.0
    unit, reason = choose_unit(store, ctx.team.key, "auto", ctx.team.estimates_ok(),
                               unestimated=ctx.team.unestimated)
    samples = team_weekly(ctx, unit)
    future = [(start + timedelta(weeks=i), start + timedelta(weeks=i + 1)) for i in range(weeks)]
    hist = [local_dates(w, ctx.team.timezone) for w in history_weeks(ctx)]
    ratios = week_ratios(ctx.team, future, hist, holidays, records, [extra_out_days / weeks] * weeks)
    ratios[-1] *= final_fraction

    if candidate_keys is not None:
        wanted = set(candidate_keys)
        issues = [i for i in ctx.issues if i.key in wanted]
        unknown = sorted(wanted - {i.key for i in issues})
        if unknown:
            raise ValueError("unknown candidate keys: " + ", ".join(unknown))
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

    low: float | None
    high: float | None
    note: str | None = None
    status: Status
    if not samples:  # Ruling S10: a first run, nothing done yet
        low = high = None
        status, note = "no_history", NO_HISTORY
    else:
        sim = simulate_by_date(pulled, samples, [0.0], ratios, weeks, params.mc_trials, params.seed)
        low, high = amount_percentiles(sim)
        status = ("no_candidates" if not candidates else "over" if pulled > high
                  else "stretch" if pulled > low else "comfortable")

    cycle_number = next((c.number for c in ctx.cycles if c.id == cycle_id), None)
    cap = person_days(ctx.team, start, end, holidays, records)
    return SprintPlan(
        start=start, end=end, weeks=weeks, source=source, cycle_number=cycle_number,
        unit=unit, unit_reason=reason, low=low, high=high, pulled_in=pulled, status=status,
        capacity=cap, ratio=sum(ratios) / len(ratios), adjusted_since=adjusted_since(records),
        candidates=candidates, days_left=days_left, calendar_unreadable=calendar_unreadable(store), note=note,
        inputs={"remaining": pulled, "done_samples": samples, "add_samples": [0.0], "ratios": ratios,
                "weeks": weeks, "final_fraction": final_fraction, "sizes": [c.size for c in candidates], "seed": params.seed,
                "trials": params.mc_trials,
                "week_days": [person_days(ctx.team, s, e, holidays, records).person_days for s, e in future],
                "typical": typical_week(ctx.team, hist, holidays, records)})


def sprint_label(cycle_number: int | None, weeks: int, days_left: int | None) -> str:
    label = f"cycle {cycle_number}" if cycle_number is not None else f"{weeks} weeks"
    return label if days_left is None else f"{label}, current sprint, {days_left} days left"


def range_text(low: float | None, high: float | None, unit: str) -> str:
    """"commit <low> to <high> <unit>", or the no-history note (Ruling S10)."""
    return NO_HISTORY if low is None or high is None else f"commit {low:g} to {high:g} {unit}"


def sprint_json(plan: SprintPlan) -> dict:
    """Sources and counts only: no person names."""
    out = {
        "start": plan.start.isoformat(), "end": plan.end.isoformat(), "weeks": plan.weeks,
        "source": plan.source, "cycle_number": plan.cycle_number, "days_left": plan.days_left,
        "unit": plan.unit, "unit_reason": plan.unit_reason,
        "low": plan.low, "high": plan.high, "pulled_in": plan.pulled_in, "status": plan.status,
        "capacity": {"person_days": plan.capacity.person_days, "people_out": plan.capacity.people_out,
                     "sources": plan.capacity.sources, "no_data": plan.capacity.no_data},
        "calendars_not_read": plan.calendar_unreadable,
        "ratio": plan.ratio,
        "adjusted_since": plan.adjusted_since.isoformat() if plan.adjusted_since else None,
        "candidates": [{"id": c.id, "key": c.key, "title": c.title, "size": c.size, "mvp": c.mvp}
                       for c in plan.candidates],
    }
    if plan.note:  # only when set, so a team with history reports as before
        out["note"] = plan.note
    return out
