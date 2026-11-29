"""Capture schema and strict validator: the deterministic gate before anything is written to Notion."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Literal

from em.ceremonies.config import CeremoniesConfig, MeetingType
from pydantic import field_validator

from em.ceremonies.items import ActionItem, normalize_id
from em.config import ConfigModel
from em.dashboard_config import topic_slug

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

    @field_validator("item_id", mode="before")
    @classmethod
    def _norm_id(cls, v: str) -> str:
        return normalize_id(v)


class RetroPart(ConfigModel):
    went_well: list[str] = []
    didnt: list[str] = []
    themes: list[str] = []


class HealthCheckEntry(ConfigModel):
    topic: str
    rating: Literal["green", "yellow", "red"]
    trend: Literal["up", "flat", "down"]
    evidence: str


class ImpactItem(ConfigModel):
    person_id: str
    theme: Literal["delivery", "leadership", "collaboration", "growth"]
    title: str
    evidence: str
    private_note_link: str | None = None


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
    health_check: list[HealthCheckEntry] = []
    impact: list[ImpactItem] = []


def _norm(title: str) -> str:
    return " ".join(title.lower().split())


def validate_health_check(res: CaptureResult, evidence_max: int, health_topics: list[str] | None) -> None:
    """Check (and clean in place) the health_check entries: retro only, configured topics only,
    no duplicates, evidence present and at most `evidence_max` characters."""
    if not res.health_check:
        return
    if res.meeting_type != "retro":
        raise CaptureError(f"health_check is only allowed for retro, not {res.meeting_type}")
    if not health_topics:
        raise CaptureError("health_check given but no health topics are configured")
    canonical = {topic_slug(t): t for t in health_topics}
    seen: set[str] = set()
    for e in res.health_check:
        slug = topic_slug(e.topic)
        if slug not in canonical:
            raise CaptureError(f"health_check: unknown topic {e.topic!r}")
        if slug in seen:
            raise CaptureError(f"health_check: duplicate topic {canonical[slug]!r}")
        seen.add(slug)
        e.topic = canonical[slug]
        e.evidence = e.evidence.strip()
        if not e.evidence:
            raise CaptureError(f"health_check {e.topic} evidence: value is required")
        if len(e.evidence) > evidence_max:
            raise CaptureError(f"health_check {e.topic} evidence: {len(e.evidence)} characters, max {evidence_max}")


IMPACT_TITLE_MAX = 120


def validate_impact(res: CaptureResult, evidence_max: int, members: Iterable[str] | None) -> None:
    """Check (and clean in place) the impact entries: report 1:1s and retros only, team members only,
    a short title and a non-empty evidence quote of at most `evidence_max` characters."""
    if not res.impact:
        return
    if res.meeting_type not in ("report_1on1", "retro"):
        raise CaptureError(f"impact is only allowed for report_1on1 and retro, not {res.meeting_type}")
    if members is None:
        raise CaptureError("impact given but no team members are known")
    known = set(members)
    for i in res.impact:
        if i.person_id not in known:
            raise CaptureError(f"impact: {i.person_id!r} is not a team member")
        i.title = i.title.strip()
        i.evidence = i.evidence.strip()
        if not i.title:
            raise CaptureError(f"impact {i.person_id} title: value is required")
        if len(i.title) > IMPACT_TITLE_MAX:
            raise CaptureError(f"impact {i.person_id} title: {len(i.title)} characters, max {IMPACT_TITLE_MAX}")
        if not i.evidence:
            raise CaptureError(f"impact {i.person_id} evidence: value is required")
        if len(i.evidence) > evidence_max:
            raise CaptureError(f"impact {i.person_id} evidence: {len(i.evidence)} characters, max {evidence_max}")


def validate_capture(raw: dict, known_items: list[ActionItem], cfg: CeremoniesConfig,
                     health_topics: list[str] | None = None,
                     members: Iterable[str] | None = None) -> tuple[CaptureResult, list[str]]:
    """Parse and check a capture. Returns the cleaned result plus questions for Bryan."""
    res, questions, _ = validate_capture_detail(raw, known_items, cfg, health_topics, members)
    return res, questions


def validate_capture_detail(raw: dict, known_items: list[ActionItem], cfg: CeremoniesConfig,
                            health_topics: list[str] | None = None,
                            members: Iterable[str] | None = None
                            ) -> tuple[CaptureResult, list[str], list[NewItem]]:
    """As validate_capture, plus the cleaned low-confidence items, aligned with the questions."""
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

    text_limit = cfg.text_max_chars

    def clean(v: str, what: str, limit: int, required: bool = False) -> str:
        v = v.strip()
        if required and not v:
            raise CaptureError(f"{what}: value is required")
        if len(v) > limit:
            raise CaptureError(f"{what}: {len(v)} characters, max {limit}")
        return v

    def clean_list(vals: list[str], what: str) -> list[str]:
        return [clean(v, f"{what}[{i}]", text_limit) for i, v in enumerate(vals)]

    res.decisions = clean_list(res.decisions, "decisions")
    res.blockers = clean_list(res.blockers, "blockers")
    res.observations = clean_list(res.observations, "observations")
    res.growth_mentions = clean_list(res.growth_mentions, "growth_mentions")
    if res.retro is not None:
        res.retro.went_well = clean_list(res.retro.went_well, "retro.went_well")
        res.retro.didnt = clean_list(res.retro.didnt, "retro.didnt")
        res.retro.themes = clean_list(res.retro.themes, "retro.themes")

    validate_health_check(res, limit, health_topics)
    validate_impact(res, limit, members)

    known = {k.id: k for k in known_items}
    for u in res.updates:
        u.evidence = clean(u.evidence, f"update {u.item_id} evidence", limit, required=True)
        if u.note is not None:
            u.note = clean(u.note, f"update {u.item_id} note", text_limit)
        if u.item_id not in known:
            raise CaptureError(f"update refers to unknown item {u.item_id}")
        if known[u.item_id].status != "open":
            raise CaptureError(f"update targets {u.item_id}, which is {known[u.item_id].status}, not open")
    for n in res.new_items:
        n.title = clean(n.title, "new item title", text_limit, required=True)
        n.evidence = clean(n.evidence, f"new item {n.title!r} evidence", limit, required=True)
        if n.owner_kind in ("report", "team_member") and not n.person_id:
            raise CaptureError(f"new item {n.title!r}: owner_kind {n.owner_kind} needs a person_id")

    open_by_key = {(_norm(k.title), k.person_id, k.owner_kind): k for k in known_items if k.status == "open"}
    questions: list[str] = []
    low: list[NewItem] = []
    kept: list[NewItem] = []
    for n in res.new_items:
        if n.confidence == "low":
            questions.append(f"Did {n.person_id or n.owner_kind} commit to: {n.title}?")
            low.append(n)
            continue
        match = open_by_key.get((_norm(n.title), n.person_id, n.owner_kind))
        if match is not None:
            res.updates.append(ItemUpdate(item_id=match.id, evidence=n.evidence))
            continue
        kept.append(n)
    res.new_items = kept
    seen: set[str] = set()
    for u in res.updates:
        if u.item_id in seen:
            raise CaptureError(f"more than one update for {u.item_id} (restated items count as updates)")
        seen.add(u.item_id)
    return res, questions, low
