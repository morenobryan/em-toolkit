"""Team capacity in person-days, net of holidays, ramp-up and time off."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from em.ceremonies.workdays import is_working_day
from em.config import TeamConfig
from em.plan.timeoff import TimeOff
from em.team import members_on, ramp_weight


@dataclass(frozen=True)
class Capacity:
    person_days: float
    people_out: int
    sources: dict[str, int]  # source -> number of people with time off in range
    no_data: bool  # True when there are no time-off records at all


def person_days(team: TeamConfig, start: date, end: date, holidays: Iterable[date],
                time_off: Iterable[TimeOff]) -> Capacity:
    """Capacity over the half-open range [start, end)."""
    records = [r for r in time_off if not r.removed]
    holidays = set(holidays)
    by_person: dict[str, list[TimeOff]] = {}
    for r in records:
        by_person.setdefault(r.person, []).append(r)
    total = 0.0
    day = start
    while day < end:
        if is_working_day(day, holidays):
            for p in members_on(team, day):
                covering = [r for r in by_person.get(p.id, []) if r.start <= day <= r.end]
                avail = 1.0 if not covering else (0.5 if all(r.half_day for r in covering) else 0.0)
                total += p.allocation * ramp_weight(p, day, team.ramp) * avail
        day += timedelta(days=1)
    in_range = [r for r in records if r.start < end and r.end >= start]
    sources: dict[str, set[str]] = {}
    for r in in_range:
        sources.setdefault(r.source, set()).add(r.person)
    return Capacity(person_days=total, people_out=len({r.person for r in in_range}),
                    sources={s: len(ps) for s, ps in sorted(sources.items())}, no_data=not records)


def typical_week(team: TeamConfig, history_weeks: list[tuple[date, date]], holidays: Iterable[date],
                 time_off: Iterable[TimeOff]) -> float:
    """Person-days of the typical (mean) history week; 0.0 without history."""
    records, holidays = list(time_off), list(holidays)
    hist = [person_days(team, s, e, holidays, records).person_days for s, e in history_weeks]
    return sum(hist) / len(hist) if hist else 0.0


def week_ratios(team: TeamConfig, future_weeks: list[tuple[date, date]],
                history_weeks: list[tuple[date, date]], holidays: Iterable[date],
                time_off: Iterable[TimeOff], extra_out_days: list[float] | None = None) -> list[float]:
    """Each future week's capacity relative to the typical history week. Records exist only from
    when they were first entered, so earlier history is naturally at full capacity."""
    records = list(time_off)
    holidays = list(holidays)
    typical = typical_week(team, history_weeks, holidays, records)
    out: list[float] = []
    for i, (s, e) in enumerate(future_weeks):
        if typical == 0:
            out.append(1.0)
            continue
        extra = extra_out_days[i] if extra_out_days else 0.0
        out.append(max(0.0, person_days(team, s, e, holidays, records).person_days - extra) / typical)
    return out


def part_of_week(week_start: date, end: date, holidays: Iterable[date]) -> float:
    """Working days in [week_start, end) over those in the whole week [week_start, week_start + 7):
    the share of a partial final forecast week (Ruling Q14). 1.0 when the week has no working days."""
    hol = set(holidays)
    days = [week_start + timedelta(days=i) for i in range(7)]
    total = sum(1 for d in days if is_working_day(d, hol))
    if total == 0:
        return 1.0
    return sum(1 for d in days if d < end and is_working_day(d, hol)) / total


def adjusted_since(time_off: Iterable[TimeOff]) -> date | None:
    """Earliest start among the records; history before it is treated as full capacity."""
    starts = [r.start for r in time_off]
    return min(starts) if starts else None
