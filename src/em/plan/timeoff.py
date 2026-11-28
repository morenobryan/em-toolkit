"""Per-person time-off records, kept in the private data store (upsert-only, so removal is a tombstone)."""

from __future__ import annotations

from datetime import date, datetime
from typing import ClassVar, Literal

from em.config import ConfigModel, TeamConfig
from em.model import Record, UtcDatetime
from em.people.availability import TimeOffCoverage
from em.store.jsonl import JsonlStore

TimeOffSource = Literal["manual", "calendar", "hr"]
COVERAGE_STATE = "plan_calendar_coverage"


class TimeOff(Record):
    SOURCE: ClassVar[str] = "em"
    ENTITY: ClassVar[str] = "time_off"

    id: str
    person: str
    start: date
    end: date  # inclusive
    half_day: bool = False
    source: TimeOffSource
    note: str = ""
    recorded_at: UtcDatetime
    removed: bool = False


class TimeOffEntry(ConfigModel):
    """One element of an import file; `person` is a team-config id."""

    person: str
    start: date
    end: date
    half_day: bool = False


def _check(team: TeamConfig, person: str, start: date, end: date) -> None:
    if person not in {p.id for p in team.people}:
        raise ValueError(f"unknown person: {person!r}")
    if end < start:
        raise ValueError(f"end {end} is before start {start}")


def _id(source: str, person: str, start: date, end: date) -> str:
    return f"{source}:{person}:{start}:{end}"


def add_time_off(store: JsonlStore, team: TeamConfig, person: str, start: date, end: date,
                 half_day: bool, now: datetime, note: str = "") -> TimeOff:
    _check(team, person, start, end)
    rec = TimeOff(id=_id("manual", person, start, end), person=person, start=start, end=end,
                  half_day=half_day, source="manual", note=note, recorded_at=now)
    store.upsert([rec])
    return rec


def remove_time_off(store: JsonlStore, id: str, now: datetime) -> bool:
    """Tombstone a record. False when it doesn't exist or is already removed."""
    for rec in store.load(TimeOff):
        if rec.id == id and not rec.removed:
            store.upsert([rec.model_copy(update={"removed": True, "recorded_at": now})])
            return True
    return False


def import_time_off(store: JsonlStore, team: TeamConfig, entries: list[TimeOffEntry],
                    source: Literal["calendar", "hr"], window: tuple[date, date], now: datetime,
                    people: list[str] | None = None) -> int:
    """Sync one source's records for a window. Records of the same source that overlap the window
    and are missing from `entries` are tombstoned; manual records are never touched. Returns the
    number of records changed, so a rerun returns 0.

    `people` (Ruling Q17) are the team-config ids whose records were actually read: required for
    the calendar, optional for HR. Only their records are tombstoned, so a calendar that could not
    be read keeps its time off. A calendar import also stores the coverage counts (never ids)."""
    if source == "calendar" and people is None:
        raise ValueError("a calendar import needs --people: the members whose calendars were read")
    known = {p.id for p in team.people}
    read = None if people is None else set(people)
    for pid in sorted((read or set()) - known):
        raise ValueError(f"unknown person: {pid!r}")
    for e in entries:
        _check(team, e.person, e.start, e.end)
        if read is not None and e.person not in read:
            raise ValueError(f"entry for {e.person!r}, who is not in --people")
    existing = {r.id: r for r in store.load(TimeOff) if r.source == source}
    changes: list[TimeOff] = []
    seen: set[str] = set()
    for e in entries:
        rid = _id(source, e.person, e.start, e.end)
        seen.add(rid)
        cur = existing.get(rid)
        if cur is not None and not cur.removed and cur.half_day == e.half_day:
            continue
        changes.append(TimeOff(id=rid, person=e.person, start=e.start, end=e.end,
                               half_day=e.half_day, source=source, recorded_at=now))
    lo, hi = window
    for rid, rec in existing.items():
        if (rid not in seen and not rec.removed and rec.start <= hi and rec.end >= lo
                and (read is None or rec.person in read)):
            changes.append(rec.model_copy(update={"removed": True, "recorded_at": now}))
    store.upsert(changes)
    if read:
        store.upsert([TimeOffCoverage(id=_id(source, pid, lo, hi), person=pid, source=source, start=lo,
                                      end=hi, recorded_at=now) for pid in sorted(read)])
    if source == "calendar":
        active = {p.id for p in team.people if p.team_start <= hi and (p.team_end is None or p.team_end > lo)}
        store.write_state(COVERAGE_STATE, {"as_of": now.date().isoformat(), "read": len(read & active),
                                           "unreadable": len(active - read)})
    return len(changes)


def calendar_unreadable(store: JsonlStore) -> int:
    """Members whose calendar the latest calendar import could not read (a count; 0 before any)."""
    return int(store.read_state(COVERAGE_STATE).get("unreadable", 0))


def unreadable_text(n: int) -> str:
    return f"calendar not readable for {n} member{'' if n == 1 else 's'}"


def active_time_off(store: JsonlStore) -> list[TimeOff]:
    return [r for r in store.load(TimeOff) if not r.removed]
