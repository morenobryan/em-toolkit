"""Six anonymous comparison teams in the sandbox's comparison stores, with a DEMO ONLY approval.

Records go through the real `compare_keep`, so the stores hold what a real `compare sync` would
keep (HMAC ids, no titles or names). The HMAC secret is derived from the seed: the per-install
secret file is never read or created."""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from em.compare.config import (
    CompareConfig, CompareTeam, compare_store, save_compare, team_config_path, writable_compare_path,
)
from em.compare.sync import LAST_SUCCESS_STATE, compare_keep
from em.config import SECTIONS, save_team
from em.demo.stories import COMPARISON_TEAMS, DEMO_TZ
from em.demo.world import build_team

DEMO_APPROVAL_NOTE = "DEMO ONLY: synthetic sandbox, not a real approval"


def demo_secret(seed: int) -> bytes:
    return hashlib.sha256(f"em-demo-compare:{seed}".encode()).digest()


def write_comparison(data: Path, seed: int, now: datetime) -> list[str]:
    data = Path(data)
    entries: list[CompareTeam] = []
    today = now.astimezone(ZoneInfo(DEMO_TZ)).date()
    for story in COMPARISON_TEAMS:
        w = build_team(story, seed, now)
        key = story.key
        team = w.team
        save_team(team.model_copy(update={"people": []}), team_config_path(data, key))
        entry = CompareTeam(key=key, linear_team_id=story.team_id, repos=[story.repo], confirmed=list(SECTIONS))
        keep = compare_keep(entry, team.incidents.hotfix_branch_prefixes, team.incidents.hotfix_labels,
                            [*team.work_types.labels, *team.incidents.linear_labels], secret=demo_secret(seed))
        store = compare_store(data, key)
        store.upsert([k for r in w.records() if (k := keep(r)) is not None])
        store.write_state(LAST_SUCCESS_STATE, {"linear": now.isoformat(), "github": now.isoformat()})
        entries.append(entry)
    save_compare(CompareConfig(enabled=True, approved_on=today, approval_note=DEMO_APPROVAL_NOTE, teams=entries),
                 writable_compare_path(data))
    return [e.key for e in entries]
