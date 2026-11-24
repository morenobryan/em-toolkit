"""Team membership and ramp-up weighting for normalizing per-engineer metrics."""

from __future__ import annotations

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from em.config import Person, ProcessChange, Ramp, TeamConfig
from em.periods import Period


def members_on(team: TeamConfig, day: date) -> list[Person]:
    return [
        p for p in team.people
        if p.team_start <= day and (p.team_end is None or day < p.team_end)
    ]


def _is_member(person: Person, day: date) -> bool:
    return person.team_start <= day and (person.team_end is None or day < person.team_end)


def ramp_weight(person: Person, day: date, ramp: Ramp) -> float:
    if not _is_member(person, day):
        return 0.0
    days_in = (day - person.team_start).days
    if ramp.curve == "fitted" and not person.internal_transfer:
        idx = days_in // 30
        return ramp.fitted[idx] if idx < len(ramp.fitted) else 1.0
    ramp_days = ramp.transfer_days if person.internal_transfer else ramp.days
    return ramp.start_weight + (1 - ramp.start_weight) * min(days_in / ramp_days, 1)


def effective_engineers(team: TeamConfig, start: date, end: date) -> float:
    """Mean over calendar days in [start, end) of sum(allocation * ramp_weight)."""
    n = (end - start).days
    if n <= 0:
        return 0.0
    total = 0.0
    for i in range(n):
        day = start + timedelta(days=i)
        total += sum(p.allocation * ramp_weight(p, day, team.ramp) for p in team.people)
    return total / n


def local_dates(period: Period, tz: str) -> tuple[date, date]:
    """Local calendar dates [start, end) of a tz-aware period in the given timezone."""
    zone = ZoneInfo(tz)
    return period.start.astimezone(zone).date(), period.end.astimezone(zone).date()


def composition_proposals(
    team: TeamConfig, periods: list[Period], threshold: float
) -> list[ProcessChange]:
    out: list[ProcessChange] = []
    bounds = [local_dates(p, team.timezone) for p in periods]
    effs = [effective_engineers(team, s, e) for s, e in bounds]
    for i in range(1, len(periods)):
        prev, curr = effs[i - 1], effs[i]
        if prev > 0 and abs(curr - prev) / prev >= threshold:
            out.append(ProcessChange(
                date=bounds[i][0],
                note=f"effective engineers {prev:.2f} → {curr:.2f}",
                proposed=True,
            ))
    return out
