"""Data sources (Linear, GitHub) and shared sync types."""

from __future__ import annotations

from dataclasses import dataclass, field


class SourceError(Exception):
    """A source could not be read; nothing from that sync should be stored."""


@dataclass
class SyncResult:
    source: str
    ok: bool
    records: dict[str, int] = field(default_factory=dict)
    cursor: str | None = None
    error: str | None = None
