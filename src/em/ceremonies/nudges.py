"""Deterministic nudge selection: which overdue action items get a draft, which are just listed for Bryan."""

from __future__ import annotations

from datetime import date
from typing import Literal

from em.ceremonies.config import CeremoniesConfig, Channel
from em.ceremonies.items import ActionItem
from em.ceremonies.workdays import working_days_overdue
from em.config import ConfigModel, TeamConfig


class NudgeDraft(ConfigModel):
    person_id: str
    item_ids: list[str]
    channel: Channel
    reasons: dict[str, str]


class ForBryan(ConfigModel):
    item_id: str
    reason: Literal["bryan_owned", "manager_owned", "other_owner", "no_contact", "from_manager_1on1"]


def _num(item_id: str) -> int:
    return int(item_id[1:])


def select_nudges(items: list[ActionItem], today: date, cfg: CeremoniesConfig,
                  team: TeamConfig) -> tuple[list[NudgeDraft], list[ForBryan]]:
    """Decide nudge drafts and items to list for Bryan.

    At most one merged draft per person per run, containing every qualifying item sorted by numeric id.
    `max_nudges_per_person_per_day` is enforced across runs by Bryan approving once per day; within a
    single run merging makes it 1. Nothing is persisted here.
    """
    n, hol = cfg.nudges, cfg.holidays
    people = {p.id: p for p in team.people}
    per_person: dict[str, dict[str, str]] = {}
    for_bryan: list[ForBryan] = []
    for it in items:
        if it.status != "open" or it.due is None:
            continue
        over = working_days_overdue(it.due, today, hol)
        if over <= 0:
            continue
        if it.owner_kind == "bryan":
            for_bryan.append(ForBryan(item_id=it.id, reason="bryan_owned"))
            continue
        elif it.owner_kind == "manager":
            for_bryan.append(ForBryan(item_id=it.id, reason="manager_owned"))
            continue
        elif it.owner_kind == "other":
            for_bryan.append(ForBryan(item_id=it.id, reason="other_owner"))
            continue
        elif it.source_type == "retro":
            continue
        elif it.source_type == "manager_1on1":
            for_bryan.append(ForBryan(item_id=it.id, reason="from_manager_1on1"))
            continue
        elif it.source_type == "report_1on1":
            reason = "overdue_1on1"
        elif it.source_type == "daily" and over > n.daily_overdue_working_days:
            reason = "overdue_daily"
        else:
            continue
        if it.last_nudged is not None and \
                working_days_overdue(it.last_nudged, today, hol) < n.nudge_every_working_days:
            continue
        person = people.get(it.person_id) if it.person_id else None
        channel = n.channel_by_person.get(it.person_id, n.default_channel) if it.person_id else n.default_channel
        contact = None if person is None else (person.slack if channel == "slack" else person.email)
        if not contact:
            for_bryan.append(ForBryan(item_id=it.id, reason="no_contact"))
            continue
        per_person.setdefault(it.person_id, {})[it.id] = reason
    drafts = []
    for pid in sorted(per_person):
        reasons = per_person[pid]
        ids = sorted(reasons, key=_num)
        channel = n.channel_by_person.get(pid, n.default_channel)
        drafts.append(NudgeDraft(person_id=pid, item_ids=ids, channel=channel, reasons=reasons))
    for_bryan.sort(key=lambda f: _num(f.item_id))
    return drafts, for_bryan
