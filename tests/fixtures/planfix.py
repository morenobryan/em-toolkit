"""Compact EXA planning fixtures: projects, milestones, issues and project moves.

`plan_ctx(projects, now)` builds a store and a `ComputeContext` from specs such as

    {"id": "p1", "name": "Alpha", "status": "started", "target": date | None, "start": date | None,
     "milestones": [{"id": "m1", "name": "MVP", "target": date | None, "sort": 1.0}],
     "issues": [{"id", "key", "title", "project", "milestone", "created_week", "joined_week",
                 "done_week", "canceled_week", "left_week", "points", "sort", "moves"}]}

Weeks are offsets from `now`'s week (team timezone): 0 is the current, open week, -1 the last
closed one. Each offset resolves to Wednesday 12:00 Europe/Berlin of that week.

Issue keys (all optional except "id"):
- "project": the project the issue belongs to; defaults to the enclosing project.
- "created_week": default -1.
- "joined_week": the issue was created outside any project and moved in that week
  (event None -> project). Without it the issue was created in the project.
- "left_week": moved out (event project -> None) that week; the issue ends with no project.
- "moves": extra [(week, from_project, to_project)] project events, applied as given.
- "done_week" / "canceled_week": final state Done / Canceled, stamped that week.
- "points": the raw estimate (fibonacci, points == estimate). "sort": Linear sort order.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from em.compute import build_context
from em.config import load_catalogue
from em.metrics.rows import ComputeContext
from em.model import Issue, IssueEvent, Project, ProjectMilestone
from em.store.jsonl import JsonlStore
from fixtures.synth import CATALOGUE, TEAM_ID, TZ, synth_config


def week_at(now: datetime, offset: int) -> datetime:
    """Wednesday 12:00 (team timezone) of the week `offset` weeks from `now`'s week."""
    local = now.astimezone(ZoneInfo(TZ)).date()
    monday = local - timedelta(days=local.weekday()) + timedelta(weeks=offset)
    return datetime.combine(monday + timedelta(days=2), time(12), tzinfo=ZoneInfo(TZ))


def _issue(spec: dict, project_id: str, now: datetime) -> tuple[Issue, list[IssueEvent]]:
    iid = spec["id"]
    created = week_at(now, spec.get("created_week", -1))
    project = spec.get("project", project_id)
    moves: list[tuple[int, str | None, str | None]] = []
    if spec.get("joined_week") is not None:
        moves.append((spec["joined_week"], None, project))
    if spec.get("left_week") is not None:
        moves.append((spec["left_week"], project, None))
    moves += [tuple(m) for m in spec.get("moves", [])]
    moves.sort(key=lambda m: m[0])
    events = [
        IssueEvent(id=f"{iid}:proj:{n}", issue_id=iid, at=week_at(now, wk) + timedelta(minutes=n),
                   kind="project", from_value=frm, to_value=to)
        for n, (wk, frm, to) in enumerate(moves)
    ]
    current = moves[-1][2] if moves else project
    done = week_at(now, spec["done_week"]) if spec.get("done_week") is not None else None
    canceled = week_at(now, spec["canceled_week"]) if spec.get("canceled_week") is not None else None
    state = "state-done" if done else "state-canceled" if canceled else "state-todo"
    last = max([created, *(e.at for e in events), *(t for t in (done, canceled) if t)])
    issue = Issue(
        id=iid, key=spec.get("key", f"EXA-{iid}"), team_id=TEAM_ID, title=spec.get("title", iid),
        project_id=current, estimate=spec.get("points"), state_id=state, created_at=created,
        started_at=done, completed_at=done, canceled_at=canceled, updated_at=last,
        sort_order=spec.get("sort"), project_milestone_id=spec.get("milestone"),
    )
    return issue, events


def plan_ctx(projects: list[dict], now: datetime, store_root=None) -> tuple[ComputeContext, JsonlStore]:
    """Store + context for the EXA team holding exactly the given projects and issues.
    The store lives in `store_root` (a fresh temp dir when omitted)."""
    root = Path(store_root) if store_root is not None else Path(tempfile.mkdtemp(prefix="planfix-"))
    store = JsonlStore(root)
    records: list = []
    for p in projects:
        records.append(Project(id=p["id"], name=p.get("name", p["id"]), status=p.get("status", "started"),
                               target_date=p.get("target"), start_date=p.get("start")))
        for m in p.get("milestones", []):
            records.append(ProjectMilestone(id=m["id"], project_id=p["id"], name=m.get("name", m["id"]),
                                            target_date=m.get("target"), sort_order=m.get("sort")))
        for spec in p.get("issues", []):
            issue, events = _issue(spec, p["id"], now)
            records += [issue, *events]
    store.upsert(records)
    ctx = build_context(store, synth_config(), load_catalogue(CATALOGUE), now,
                        {"linear": now, "github": now})
    return ctx, store

