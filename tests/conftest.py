from datetime import datetime, timezone
from pathlib import Path

from em.model import Issue


def issue(id: str, title: str = "t", created: str = "2026-10-03", **kw) -> Issue:
    ts = datetime.fromisoformat(created).replace(tzinfo=timezone.utc)
    base = dict(
        id=id, key=f"ENG-{id}", team_id="team1", title=title, project_id=None,
        cycle_id=None, estimate=None, priority=None, labels=[], assignee_id=None,
        creator_id=None, parent_id=None, state_id="s1", created_at=ts,
        started_at=None, completed_at=None, canceled_at=None, updated_at=ts,
        relations=[], pr_urls=[],
    )
    base.update(kw)
    return Issue(**base)


def snapshot_bytes(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
