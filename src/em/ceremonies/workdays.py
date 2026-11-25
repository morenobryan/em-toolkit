"""Working-day arithmetic: Monday-Friday minus an explicit holiday set. Pure date math, no timezones."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

_WEEKEND = (5, 6)  # Saturday, Sunday


def is_working_day(d: date, holidays: Iterable[date]) -> bool:
    return d.weekday() not in _WEEKEND and d not in set(holidays)


def add_working_days(d: date, n: int, holidays: Iterable[date]) -> date:
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    off = set(holidays)
    current = d
    added = 0
    while added < n:
        current += timedelta(days=1)
        if current.weekday() not in _WEEKEND and current not in off:
            added += 1
    return current


def working_days_overdue(due: date, today: date, holidays: Iterable[date]) -> int:
    if today <= due:
        return 0
    off = set(holidays)
    count = 0
    current = due
    while current < today:
        current += timedelta(days=1)
        if current.weekday() not in _WEEKEND and current not in off:
            count += 1
    return count


def next_working_day(d: date, holidays: Iterable[date]) -> date:
    return add_working_days(d, 1, holidays)


def previous_working_day(d: date, holidays: Iterable[date]) -> date:
    off = set(holidays)
    current = d - timedelta(days=1)
    while current.weekday() in _WEEKEND or current in off:
        current -= timedelta(days=1)
    return current
