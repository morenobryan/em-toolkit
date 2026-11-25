"""Action items: the model Notion rows are mapped to, and the [A12] tag linking to-dos back to them.

Ids come from a Notion Unique ID property with prefix `A` (Ruling P14), which Notion shows as
"A-12". Every id is normalized to the compact "A12" form; tags accept "[A-12]" and "[A12]"."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import field_validator

from em.config import ConfigModel

_ID = re.compile(r"^A-?(\d+)$")
_TAG = re.compile(r"\[A-?(\d+)\]")


def normalize_id(item_id: str) -> str:
    """'A-12' or 'A12' -> 'A12'; anything else raises ValueError."""
    m = _ID.match(item_id.strip()) if isinstance(item_id, str) else None
    if not m:
        raise ValueError(f"invalid action item id {item_id!r}; expected A12 or A-12")
    return f"A{int(m.group(1))}"


class ActionItem(ConfigModel):
    id: str
    title: str
    owner_kind: Literal["bryan", "report", "manager", "team_member", "other"]
    person_id: str | None = None
    source_type: Literal["report_1on1", "manager_1on1", "retro", "daily"]
    source_event: str
    due: date | None = None
    status: Literal["open", "done", "dropped"]
    last_nudged: date | None = None
    created: date

    @field_validator("id", mode="before")
    @classmethod
    def _norm_id(cls, v: str) -> str:
        return normalize_id(v)


def tag(item_id: str) -> str:
    return f"[{normalize_id(item_id)}]"


def parse_tag(text: str) -> str | None:
    """Return the last [A12]- or [A-12]-style tag in the text, normalized to 'A12', or None."""
    found = _TAG.findall(text)
    return f"A{int(found[-1])}" if found else None
