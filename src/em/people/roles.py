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


def normalize_identity(raw: str) -> str:
    """The one stored form of an identity: `github:<login>` (login lower-cased) or `linear:<id>`.

    The kind prefix is accepted in any case. Raises ValueError for anything else."""
    kind, _, ref = raw.strip().partition(":")
    kind, ref = kind.strip().lower(), ref.strip()
    if kind not in ("github", "linear") or not ref:
        raise ValueError(f"identity must be github:<login> or linear:<id>: {raw!r}")
    return f"github:{ref.lower()}" if kind == "github" else f"linear:{ref}"


def identity_key(raw: str) -> str:
    """normalize_identity, or the text unchanged when it is not an identity (nothing to match)."""
    try:
        return normalize_identity(raw)
    except ValueError:
        return raw


def normalised_levels(store) -> list[LevelEntry]:
    """Every level entry with its identity in normal form, computed in memory: nothing is written.

    Entries that collapse onto the same identity keep the one with the latest `since`; an entry with
    no date counts as oldest, and on equal `since` the one stored later wins (a deliberate tie rule:
    the latest write is the newest statement)."""
    best: dict[str, LevelEntry] = {}
    for e in store.load(LevelEntry):
        key = identity_key(e.identity)
        cur = best.get(key)
        if cur is None or (e.since or date.min) >= (cur.since or date.min):
            best[key] = e
    return [LevelEntry(id=k, identity=k, level=e.level, since=e.since) for k, e in best.items()]


def repair_levels(store) -> list[LevelEntry]:
    """Rewrite stored level entries in normal form (used by the levels commands that already write).

    The fixed entries are written first, then only the old ids that are no longer wanted are deleted,
    so a crash in between leaves duplicates (repaired on the next run), never lost levels."""
    stored = store.load(LevelEntry)
    fixed = normalised_levels(store)
    if sorted((e.id, e.identity, e.level, e.since) for e in stored) == sorted(
            (e.id, e.identity, e.level, e.since) for e in fixed):
        return fixed
    store.upsert(fixed)
    keep = {e.id for e in fixed}
    store.delete(LevelEntry, [e.id for e in stored if e.id not in keep])
    return fixed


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
