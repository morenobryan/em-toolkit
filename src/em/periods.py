"""Time bucketing: ISO weeks in the team's local timezone, and Linear cycles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from em.config import TeamConfig
from em.model import Cycle


@dataclass(frozen=True)
class Period:
    kind: Literal["week", "cycle", "window"]
    id: str
    start: datetime  # tz-aware, inclusive
    end: datetime  # tz-aware, exclusive


def week_id(at: datetime, tz: str) -> str:
    iso = at.astimezone(ZoneInfo(tz)).isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _monday_period(monday: date, tz: str) -> Period:
    zone = ZoneInfo(tz)
    start = datetime.combine(monday, time.min, tzinfo=zone)
    end = datetime.combine(monday + timedelta(days=7), time.min, tzinfo=zone)
    iso = monday.isocalendar()
    return Period("week", f"{iso.year}-W{iso.week:02d}", start.astimezone(UTC), end.astimezone(UTC))


def week_period(week_id: str, tz: str) -> Period:
    year, week = week_id.split("-W")
    return _monday_period(date.fromisocalendar(int(year), int(week), 1), tz)


def weeks_between(start: datetime, end: datetime, tz: str) -> list[Period]:
    """Weeks from the one containing `start` up to those starting before `end`'s local date."""
    zone = ZoneInfo(tz)
    first = start.astimezone(zone).date()
    monday = first - timedelta(days=first.weekday())
    last = end.astimezone(zone).date()
    out: list[Period] = []
    while monday < last:
        out.append(_monday_period(monday, tz))
        monday += timedelta(days=7)
    return out


def cycle_periods(cycles: list[Cycle]) -> list[Period]:
    return [
        Period("cycle", f"cycle-{c.number}", c.starts_at, c.ends_at)
        for c in sorted(cycles, key=lambda c: c.number)
    ]


def team_periods(team: TeamConfig, cycles: list[Cycle], start: datetime, end: datetime) -> list[Period]:
    if team.cycles.enabled:
        return [p for p in cycle_periods(cycles) if p.end > start and p.start < end]
    return weeks_between(start, end, team.timezone)
