"""Classify calendar events into ceremony meetings. Order: report 1:1, manager 1:1, retro, daily."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from em.ceremonies.config import CeremoniesConfig
from em.ceremonies.events import Attendee, CalendarEvent
from em.config import ConfigModel, TeamConfig


class Classified(ConfigModel):
    event_id: str
    type: Literal["report_1on1", "manager_1on1", "retro", "daily"]
    person_id: str | None = None
    start: datetime
    end: datetime


def _is_bryan(a: Attendee, cfg: CeremoniesConfig) -> bool:
    return a.is_self or a.email.lower() == cfg.bryan_email.lower()


def _classify_one(e: CalendarEvent, cfg: CeremoniesConfig, by_email: dict[str, str]) -> Classified | None:
    if e.status == "cancelled":
        return None
    if any(_is_bryan(a, cfg) and a.response == "declined" for a in e.attendees):
        return None
    present = [a for a in e.attendees if a.response != "declined"]
    others = [a.email.lower() for a in present if not _is_bryan(a, cfg)]

    def made(t, pid=None):
        return Classified(event_id=e.id, type=t, person_id=pid, start=e.start, end=e.end)

    two = len(present) == 2 and len(others) == 1
    if two and others[0] in by_email:
        return made("report_1on1", by_email[others[0]])
    if two and cfg.manager_email and others[0] == cfg.manager_email.lower():
        return made("manager_1on1")
    if re.search(cfg.rules.retro_title, e.title) and any(o in by_email for o in others):
        return made("retro")
    if re.search(cfg.rules.daily_title, e.title) and any(o in by_email for o in others):
        return made("daily")
    return None


def classify(events: list[CalendarEvent], cfg: CeremoniesConfig, team: TeamConfig) -> list[Classified]:
    by_email = {p.email.lower(): p.id for p in team.people if p.email}
    out = [(c, e) for e in events if (c := _classify_one(e, cfg, by_email))]
    out.sort(key=lambda ce: (ce[0].start, ce[0].event_id))
    return [c for c, _ in out]
