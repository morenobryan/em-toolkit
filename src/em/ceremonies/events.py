"""Calendar event shapes as saved by skills from the Calendar connector."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime

from em.config import ConfigModel


class Attendee(ConfigModel):
    email: str
    response: Literal["accepted", "declined", "tentative", "needsAction"] = "accepted"
    is_self: bool = False


class CalendarEvent(ConfigModel):
    id: str
    title: str
    start: AwareDatetime
    end: AwareDatetime
    status: Literal["confirmed", "tentative", "cancelled"] = "confirmed"
    attendees: list[Attendee]
