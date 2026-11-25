"""Capture schema and strict validator: the deterministic gate before anything is written to Notion."""

from __future__ import annotations

from datetime import date
from typing import Literal

from em.ceremonies.config import CeremoniesConfig, MeetingType
from em.ceremonies.items import ActionItem
from em.config import ConfigModel

OwnerKind = Literal["bryan", "report", "manager", "team_member", "other"]


class CaptureError(ValueError):
    """The whole capture is rejected."""


class NewItem(ConfigModel):
    title: str
    owner_kind: OwnerKind
    person_id: str | None = None
    due: date | None = None
    confidence: Literal["high", "low"]
    evidence: str


class ItemUpdate(ConfigModel):
    item_id: str
    status: Literal["done", "dropped", "open"] | None = None
    due: date | None = None
    note: str | None = None
    evidence: str


class RetroPart(ConfigModel):
    went_well: list[str] = []
    didnt: list[str] = []
    themes: list[str] = []


class CaptureResult(ConfigModel):
    event_id: str
    meeting_type: MeetingType
    decisions: list[str] = []
    new_items: list[NewItem] = []
    updates: list[ItemUpdate] = []
    blockers: list[str] = []
    observations: list[str] = []
    growth_mentions: list[str] = []
    retro: RetroPart | None = None


def _norm(title: str) -> str:
    return " ".join(title.lower().split())


def validate_capture(raw: dict, known_items: list[ActionItem],
                     cfg: CeremoniesConfig) -> tuple[CaptureResult, list[str]]:
    """Parse and check a capture. Returns the cleaned result plus questions for Bryan."""
    res = CaptureResult.model_validate(raw)
    mt = res.meeting_type
    limit = cfg.evidence_max_chars

    if res.observations and mt not in ("report_1on1", "manager_1on1"):
        raise CaptureError(f"observations are not allowed for {mt}")
    if res.blockers and mt != "daily":
        raise CaptureError(f"blockers are only allowed for daily, not {mt}")
    if res.growth_mentions and mt != "report_1on1":
        raise CaptureError(f"growth_mentions are only allowed for report_1on1, not {mt}")
    if mt == "retro" and res.retro is None:
        raise CaptureError("retro part is required for a retro")
    if mt != "retro" and res.retro is not None:
        raise CaptureError(f"retro part is not allowed for {mt}")

    def check_evidence(ev: str, what: str) -> None:
        ev = ev.strip()
        if not ev:
            raise CaptureError(f"{what}: evidence is required")
        if len(ev) > limit:
            raise CaptureError(f"{what}: evidence is {len(ev)} characters, max {limit}")

    known = {k.id: k for k in known_items}
    for u in res.updates:
        check_evidence(u.evidence, f"update {u.item_id}")
        if u.item_id not in known:
            raise CaptureError(f"update refers to unknown item {u.item_id}")
    for n in res.new_items:
        check_evidence(n.evidence, f"new item {n.title!r}")
        if n.owner_kind in ("report", "team_member") and not n.person_id:
            raise CaptureError(f"new item {n.title!r}: owner_kind {n.owner_kind} needs a person_id")

    open_by_key = {(_norm(k.title), k.person_id): k for k in known_items if k.status == "open"}
    questions: list[str] = []
    kept: list[NewItem] = []
    for n in res.new_items:
        if n.confidence == "low":
            questions.append(f"Did {n.person_id or n.owner_kind} commit to: {n.title}?")
            continue
        match = open_by_key.get((_norm(n.title), n.person_id))
        if match is not None:
            res.updates.append(ItemUpdate(item_id=match.id, evidence=n.evidence))
            continue
        kept.append(n)
    res.new_items = kept
    return res, questions
