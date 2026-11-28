"""Per-person weekly availability and whether a week's time off is actually known.

An unrecorded holiday must never look like a slump: a week only counts as known when a time-off
source was read for that person over it (a coverage range) or the person's manual time off touches it.
Weeks are half-open [start, end), like `em.plan.capacity.person_days`.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import TYPE_CHECKING, ClassVar

from em.ceremonies.workdays import is_working_day
from em.config import TeamConfig
from em.model import Record, UtcDatetime
from em.people.roles import RoleChange, allocation_on

if TYPE_CHECKING:
    from em.plan.timeoff import TimeOff


class TimeOffCoverage(Record):
    """A person's time off was read from `source` for start..end (inclusive), so absence of records means none."""

    SOURCE: ClassVar[str] = "em"
    ENTITY: ClassVar[str] = "time_off_coverage"

    id: str  # f"{source}:{person}:{start}:{end}"
    person: str
    source: str
    start: date
    end: date  # inclusive
    recorded_at: UtcDatetime


def _days(week: tuple[date, date]) -> Iterable[date]:
    day = week[0]
    while day < week[1]:
        yield day
        day += timedelta(days=1)


def week_availability(team: TeamConfig, person_id: str, week: tuple[date, date], holidays: Iterable[date],
                      time_off: Iterable[TimeOff], changes: list[RoleChange]) -> float:
    """Working days minus time off, times the allocation in force, over a full-time week's weekdays.

    Half days count 0.5. A week of 5 weekdays with 1 day off at allocation 0.5 gives 0.4."""
    holidays = set(holidays)
    mine = [r for r in time_off if r.person == person_id and not r.removed]
    weekdays = 0
    total = 0.0
    for day in _days(week):
        if day.weekday() >= 5:
            continue
        weekdays += 1
        if not is_working_day(day, holidays):
            continue
        covering = [r for r in mine if r.start <= day <= r.end]
        avail = 1.0 if not covering else (0.5 if all(r.half_day for r in covering) else 0.0)
        total += avail * allocation_on(team, person_id, day, changes)
    return total / weekdays if weekdays else 0.0


def week_known(person_id: str, week: tuple[date, date], coverage: Iterable[TimeOffCoverage],
               time_off: Iterable[TimeOff]) -> bool:
    """True when a coverage range or a manual time-off record covers at least one working day of the week."""
    ranges = [(c.start, c.end) for c in coverage if c.person == person_id]
    ranges += [(r.start, r.end) for r in time_off
               if r.person == person_id and r.source == "manual" and not r.removed]
    return any(lo <= day <= hi for day in _days(week) if day.weekday() < 5 for lo, hi in ranges)
