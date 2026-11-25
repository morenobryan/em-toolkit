"""Action items: the model Notion rows are mapped to, and the [A12] tag linking to-dos back to them."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import Field

from em.config import ConfigModel

_ID = re.compile(r"^A\d+$")
_TAG = re.compile(r"\[(A\d+)\]")


class ActionItem(ConfigModel):
    id: str = Field(pattern=r"^A\d+$")
    title: str
    owner_kind: Literal["bryan", "report", "manager", "team_member", "other"]
    person_id: str | None = None
    source_type: Literal["report_1on1", "manager_1on1", "retro", "daily"]
    source_event: str
    due: date | None = None
    status: Literal["open", "done", "dropped"]
    last_nudged: date | None = None
    created: date


def tag(item_id: str) -> str:
    if not _ID.match(item_id):
        raise ValueError(f"invalid action item id {item_id!r}")
    return f"[{item_id}]"


def parse_tag(text: str) -> str | None:
    """Return the last [A12]-style tag in the text, or None."""
    found = _TAG.findall(text)
    return found[-1] if found else None
