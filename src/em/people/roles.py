"""Role changes and levels: when a person's allocation or level changed (data repo records)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import ClassVar

from em.config import Person, TeamConfig
from em.model import Record, UtcDatetime


class RoleChange(Record):
    SOURCE: ClassVar[str] = "em"
    ENTITY: ClassVar[str] = "role_changes"

    id: str
    person: str
    on: date
    allocation: float | None = None
    level: str | None = None
    note: str = ""
    recorded_at: UtcDatetime


class LevelEntry(Record):
    SOURCE: ClassVar[str] = "em"
    ENTITY: ClassVar[str] = "levels"

    id: str  # same as identity
    identity: str  # github:<login> or linear:<id>
    level: str
    since: date | None = None


def _history(person_id: str, day: date, changes: list[RoleChange]) -> list[RoleChange]:
    mine = [c for c in changes if c.person == person_id and c.on <= day]
    return sorted(mine, key=lambda c: (c.on, c.recorded_at))


def _person(team: TeamConfig, person_id: str) -> Person | None:
    return next((p for p in team.people if p.id == person_id), None)


def allocation_on(team: TeamConfig, person_id: str, day: date, changes: list[RoleChange]) -> float:
    """Latest recorded allocation on or before `day`, else the team-config value."""
    for c in reversed(_history(person_id, day, changes)):
        if c.allocation is not None:
            return c.allocation
    person = _person(team, person_id)
    return person.allocation if person else 1.0


def level_on(team: TeamConfig, person_id: str, day: date, changes: list[RoleChange]) -> str | None:
    """Latest recorded level on or before `day`, else the team-config value."""
    for c in reversed(_history(person_id, day, changes)):
        if c.level is not None:
            return c.level
    person = _person(team, person_id)
    return person.level if person else None


def ramp_end(person: Person, team: TeamConfig) -> date:
    """First day the ramp weight reaches 1.0 (see em.team.ramp_weight)."""
    ramp = team.ramp
    if ramp.curve == "fitted" and not person.internal_transfer:
        return person.team_start + timedelta(days=30 * len(ramp.fitted))
    days = ramp.transfer_days if person.internal_transfer else ramp.days
    return person.team_start + timedelta(days=days)


def baseline_start(person: Person, team: TeamConfig, changes: list[RoleChange]) -> date:
    """The later of the ramp end and the person's latest role change."""
    start = ramp_end(person, team)
    mine = [c.on for c in changes if c.person == person.id]
    return max([start, *mine])
