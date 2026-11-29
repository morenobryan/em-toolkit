"""Follow-through counts (spec §7.3): overdue action items and stale retro tickets.

Point-in-time snapshots for the week of `today`, written without `extras.open_period` so the
colour engine colours them immediately. Counts only: no item text or owner reaches a row."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Literal

from em.ceremonies.items import ActionItem
from em.calendar import working_days_overdue
from em.config import ConfigModel, TeamConfig
from em.metrics.rows import MetricRow, point_in_time_row

STALE_AFTER_RETROS = 2


class LinearTicket(ConfigModel):
    id: str
    title: str
    status: Literal["open", "done", "canceled"]
    created: date
    label: str
    retros_since_created: int


def followthrough_rows(items: list[ActionItem], tickets: list[LinearTicket], today: date,
                       team: TeamConfig, holidays: Iterable[date],
                       now: datetime | None = None) -> list[MetricRow]:
    now = now or datetime.now(UTC)
    hol = list(holidays)
    overdue = sum(1 for i in items if i.status == "open" and i.due is not None
                  and working_days_overdue(i.due, today, hol) > 0)
    stale = sum(1 for t in tickets if t.status == "open" and t.retros_since_created >= STALE_AFTER_RETROS)
    return [point_in_time_row("followthrough.overdue_items", team, today, overdue, overdue, now),
            point_in_time_row("followthrough.stale_retro_tickets", team, today, stale, stale, now)]
