"""Data sources (Linear, GitHub) and shared sync types."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone


class SourceError(Exception):
    """A source could not be read. What was fully read before it stays stored, and a cursor
    moves only past fully stored data."""


@dataclass
class SyncResult:
    source: str
    ok: bool
    records: dict[str, int] = field(default_factory=dict)
    cursor: str | None = None
    error: str | None = None
    cursors: dict[str, str] = field(default_factory=dict)  # per-repo/per-team cursor keys


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def backfill_since(now: datetime, months: int) -> str:
    """ISO timestamp `months` calendar months before `now` (day clamped)."""
    m = now.year * 12 + (now.month - 1) - months
    y, mo = divmod(m, 12)
    first_next = date(y + (mo + 1) // 12, (mo + 1) % 12 + 1, 1)
    last_day = (first_next - timedelta(days=1)).day
    return iso(now.replace(year=y, month=mo + 1, day=min(now.day, last_day)))
