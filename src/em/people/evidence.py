"""Private per-person evidence log for calibration (data repo records).

Entries are found automatically as `suggested`, or stated by Bryan. They never hold quotes from notes:
only a one-line title, a theme and a link. Ids are deterministic (source + source ref + person), so
re-running a finder or an import never duplicates an entry and never changes one Bryan has reviewed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from em.model import Record, UtcDatetime, TimeOffCoverage
from em.plan.timeoff import TimeOff
from em.people.roles import LevelEntry, RoleChange, identity_key
from em.store.jsonl import JsonlStore

Theme = Literal["delivery", "leadership", "collaboration", "growth"]
Status = Literal["suggested", "accepted", "dismissed"]
Source = Literal["linear_project_lead", "milestones", "cross_team_reviews", "incidents", "design_docs", "manual"]
TITLE_MAX = 120

FORGET_WARNING = ("Old versions remain in the data repo's git history; an admin can purge it "
                  "if retention rules require.")

FORGOTTEN_STATE = "evidence_forgotten"  # {person: "YYYY-MM-DD"}: finders skip items dated on or before it
SEARCHED_STATE = "evidence_cross_team_searched"  # {person: [quarters searched]}, so each is searched once

IMPORT_KINDS = {"design_docs": "design_doc", "manual": "impact"}


def _one_line(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("must not be empty")
    if "\n" in v or "\r" in v:
        raise ValueError("must be one line")
    return v


def entry_id(source: str, source_ref: str, person: str) -> str:
    return hashlib.sha1(f"{source}:{source_ref}:{person}".encode()).hexdigest()[:16]


def short_title(text: str) -> str:
    """One line of at most TITLE_MAX characters."""
    text = " ".join(text.split())
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX - 1] + "…"


class EvidenceEntry(Record):
    SOURCE: ClassVar[str] = "em"
    ENTITY: ClassVar[str] = "evidence"
    PARTITION_FIELD: ClassVar[str | None] = "date"

    id: str
    person: str
    date: date
    theme: Theme
    kind: str
    title: str = Field(max_length=TITLE_MAX)
    link: str
    source: Source
    source_ref: str
    status: Status
    note: str = ""
    found_at: UtcDatetime
    reviewed_at: UtcDatetime | None = None
    counts: dict[str, int] = Field(default_factory=dict)  # cross-team reviews: the person's own count per repo

    @field_validator("title")
    @classmethod
    def _title_one_line(cls, v: str) -> str:
        return _one_line(v)


def new_entry(*, person: str, day: date, theme: Theme, kind: str, title: str, link: str, source: Source,
              source_ref: str, now: datetime, status: Status = "suggested", **extra) -> EvidenceEntry:
    return EvidenceEntry(id=entry_id(source, source_ref, person), person=person, date=day, theme=theme, kind=kind,
                         title=title, link=link, source=source, source_ref=source_ref, status=status,
                         found_at=now, **extra)


def upsert_suggestions(store: JsonlStore, entries: Iterable[EvidenceEntry]) -> int:
    """Insert entries whose id is not stored yet; existing entries (any status) are never changed."""
    have = {e.id for e in store.load(EvidenceEntry)}
    new: dict[str, EvidenceEntry] = {}
    for e in entries:
        if e.id not in have and e.id not in new:
            new[e.id] = e
    if new:
        store.upsert(new.values())
    return len(new)


def get(store: JsonlStore, entry_id_: str) -> EvidenceEntry:
    for e in store.load(EvidenceEntry):
        if e.id == entry_id_:
            return e
    raise KeyError(entry_id_)


def set_status(store: JsonlStore, entry_id_: str, status: Status, now: datetime, theme: Theme | None = None,
               note: str | None = None) -> EvidenceEntry:
    """Record Bryan's review of one entry; raises KeyError for an unknown id."""
    current = get(store, entry_id_)
    update: dict = {"status": status, "reviewed_at": now}
    if theme is not None:
        update["theme"] = theme
    if note is not None:
        update["note"] = note
    new = EvidenceEntry.model_validate({**current.model_dump(), **update})
    store.upsert([new])
    return new


def add_manual(store: JsonlStore, person: str, day: date, theme: Theme, title: str, link: str, accepted: bool,
               now: datetime) -> EvidenceEntry:
    """Evidence Bryan states himself. Accepted entries are written as given; otherwise suggested."""
    entry = new_entry(person=person, day=day, theme=theme, kind="impact", title=title, link=link,
                      source="manual", source_ref=f"added:{day.isoformat()}:{title}", now=now,
                      status="accepted" if accepted else "suggested",
                      reviewed_at=now if accepted else None)
    if accepted:
        store.upsert([entry])
    else:
        upsert_suggestions(store, [entry])
    return entry


class ImportItem(BaseModel):
    """One imported entry. Extra keys (a quote, a body) are rejected: the text stays in Notion."""

    model_config = ConfigDict(extra="forbid")

    person: str
    date: date
    theme: Theme
    title: str = Field(max_length=TITLE_MAX)
    link: str
    source_ref: str

    @field_validator("person", "title", "link", "source_ref")
    @classmethod
    def _line(cls, v: str) -> str:
        return _one_line(v)


def import_entries(store: JsonlStore, file: Path, source: Literal["design_docs", "manual"], now: datetime,
                   people: Iterable[str] | None = None, members: Iterable[str] | None = None) -> dict[str, int]:
    """Import a JSON list of {person, date, theme, title, link, source_ref} as suggestions.

    The whole file is validated before anything is written. `people` are the team-config ids (an
    unknown person is an error). Entries dated on or before the person's forget date are skipped,
    and design docs are kept only for `members`, today's team members. Returns
    {"imported", "skipped_forgotten", "skipped_not_member", "skipped_existing"}."""
    if source not in IMPORT_KINDS:
        raise ValueError(f"unknown import source: {source!r}")
    try:
        raw = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{file}: {exc}") from exc
    if not isinstance(raw, list):
        raise ValueError("the file must hold a JSON list of {person, date, theme, title, link, source_ref}")
    known = set(people) if people is not None else None
    current = set(members) if members is not None else None
    forgotten = forgotten_on(store)
    entries = []
    seen_rows: set[tuple[str, str, str]] = set()
    stored = store.load(EvidenceEntry) if source == "manual" else []
    # An item already stored is the same item (a re-import never adds it again): the same person,
    # source_ref and title under any id (an older version's id came from source_ref alone), or its
    # own id. A different title from the same meeting is a new item.
    stored_ids = {e.id for e in stored}
    stored_rows = {(e.person, e.source_ref, e.title) for e in stored if e.source == "manual"}
    skipped = {"skipped_forgotten": 0, "skipped_not_member": 0, "skipped_existing": 0}
    for n, obj in enumerate(raw):
        try:
            item = ImportItem.model_validate(obj)
        except ValidationError as exc:
            raise ValueError(f"entry {n}: {exc}") from exc
        if known is not None and item.person not in known:
            raise ValueError(f"entry {n}: unknown person {item.person!r}")
        if source == "manual":
            row = (item.person, item.source_ref, item.title)
            if row in seen_rows:
                raise ValueError(f"entry {n}: duplicate row for {item.person!r}, source_ref {item.source_ref!r} "
                                 f"and title {item.title!r}; give each impact item its own title or source_ref")
            seen_rows.add(row)
        if source == "manual" and (
                (item.person, item.source_ref, item.title) in stored_rows
                or entry_id(source, f"{item.source_ref}:{item.theme}:{item.title}", item.person) in stored_ids):
            skipped["skipped_existing"] += 1
            continue
        if item.person in forgotten and item.date <= forgotten[item.person]:
            skipped["skipped_forgotten"] += 1
            continue
        if source == "design_docs" and current is not None and item.person not in current:
            skipped["skipped_not_member"] += 1
            continue
        entry = new_entry(person=item.person, day=item.date, theme=item.theme, kind=IMPORT_KINDS[source],
                          title=item.title, link=item.link, source=source, source_ref=item.source_ref, now=now)
        if source == "manual":  # several impact items can come from one meeting: tell them apart
            entry.id = entry_id(source, f"{item.source_ref}:{item.theme}:{item.title}", item.person)
        entries.append(entry)
    return {"imported": upsert_suggestions(store, entries), **skipped}


def forgotten_on(store: JsonlStore) -> dict[str, date]:
    """Each forgotten person's forget date."""
    return {p: date.fromisoformat(d) for p, d in store.read_state(FORGOTTEN_STATE).items()}


def forget(store: JsonlStore, person: str, identities: Iterable[str] = (), *, today: date) -> dict:
    """Remove a person's evidence, role changes, time-off coverage, time-off records (notes included,
    removed ones too) and levels (by their identities,
    github:<login> / linear:<id>) from the current data, and record the forget date so finders never
    bring back anything dated on or before it."""
    idents = {identity_key(i) for i in identities}
    counts = {}
    for key, cls in (("evidence", EvidenceEntry), ("role_changes", RoleChange),
                     ("time_off_coverage", TimeOffCoverage), ("time_off", TimeOff)):
        counts[key] = store.delete(cls, [r.id for r in store.load(cls) if r.person == person])
    counts["levels"] = store.delete(LevelEntry, [lv.id for lv in store.load(LevelEntry) if identity_key(lv.identity) in idents])
    searched = store.read_state(SEARCHED_STATE)
    if person in searched:
        del searched[person]
        store.write_state(SEARCHED_STATE, searched)
    marker = store.read_state(FORGOTTEN_STATE)
    if person in marker:  # never move the marker back
        today = max(today, date.fromisoformat(marker[person]))
    marker[person] = today.isoformat()
    store.write_state(FORGOTTEN_STATE, dict(sorted(marker.items())))
    return {"person": person, **counts, "warning": FORGET_WARNING}
