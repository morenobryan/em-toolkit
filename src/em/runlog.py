"""Run log: one JSONL line per pipeline run in runs/<YYYY-MM>.jsonl."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Literal

from em.config import ProcessChange
from em.sources import SyncResult
from em.store.jsonl import JsonlStore, dumps

RUNS_DIR = "runs"


@dataclass
class RunRecord:
    run_id: str
    started_at: datetime
    finished_at: datetime
    status: Literal["ok", "partial", "failed"]
    sources: dict[str, SyncResult] = field(default_factory=dict)
    rows_changed: int = 0
    proposals: list[ProcessChange] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "status": self.status,
            "sources": {k: asdict(v) for k, v in sorted(self.sources.items())},
            "rows_changed": self.rows_changed,
            "proposals": [p.model_dump(mode="json") for p in self.proposals],
            "error": self.error,
        }


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def append_run(store: JsonlStore, rec: RunRecord) -> None:
    path = store.root / RUNS_DIR / f"{rec.started_at.astimezone(UTC).strftime('%Y-%m')}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(dumps(rec.to_dict()) + "\n")


def read_runs(store: JsonlStore) -> list[dict]:
    d = store.root / RUNS_DIR
    out: list[dict] = []
    for path in sorted(d.glob("*.jsonl")) if d.exists() else []:
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                out.append(json.loads(line))
    return out


def last_success(store: JsonlStore) -> dict[str, datetime]:
    """Latest finish time of a run in which each source synced successfully."""
    out: dict[str, datetime] = {}
    for run in read_runs(store):
        at = _parse(run["finished_at"])
        for name, res in run["sources"].items():
            if res.get("ok") and (name not in out or at > out[name]):
                out[name] = at
    return out


def last_failed(store: JsonlStore) -> set[str]:
    """Sources whose latest sync (the latest run that synced them) failed. `em compute` treats
    them as failed, as the run that synced them did (M2)."""
    latest: dict[str, tuple[datetime, bool]] = {}
    for run in read_runs(store):
        at = _parse(run["finished_at"])
        for name, res in run["sources"].items():
            if name not in latest or at >= latest[name][0]:  # same time: the later line wins
                latest[name] = (at, bool(res.get("ok")))
    return {name for name, (_, ok) in latest.items() if not ok}
