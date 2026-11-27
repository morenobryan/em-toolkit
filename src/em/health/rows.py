"""Read stored metric snapshot rows for the health dashboard."""

from __future__ import annotations

from collections.abc import Iterable

from em.compute import SNAPSHOT_DIR
from em.metrics.rows import MetricRow
from em.store.jsonl import JsonlStore

# The one window metric the dashboard colours: its `items` segment (no XmR on window rows).
WINDOW_ALLOWED = {("forecast.backtest_calibration", "items")}


def _wanted(r: MetricRow) -> bool:
    if (r.metric_id, r.segment) in WINDOW_ALLOWED:
        return True
    return r.period_kind != "window" and r.segment is None


def latest_rows(store: JsonlStore, team: str, metric_ids: Iterable[str]) -> dict[str, list[MetricRow]]:
    """Each metric's stored team-scope rows sorted by period_start, from snapshots/metrics/*.jsonl.

    Window rows and segmented rows are excluded, except forecast.backtest_calibration/items.
    Only the newest method_version of each metric is kept. Every requested id is a key."""
    ids = list(dict.fromkeys(metric_ids))
    wanted = set(ids)
    found: dict[str, list[MetricRow]] = {mid: [] for mid in ids}
    snap = store.root / SNAPSHOT_DIR
    for path in sorted(snap.glob("*.jsonl")) if snap.exists() else []:
        for obj in store.read_partition(f"{SNAPSHOT_DIR}/{path.name}").values():
            if obj.get("metric_id") not in wanted or obj.get("team") != team or obj.get("scope") != "team":
                continue
            r = MetricRow.model_validate({k: v for k, v in obj.items() if k != "id"})
            if _wanted(r):
                found[r.metric_id].append(r)
    out: dict[str, list[MetricRow]] = {}
    for mid, rows in found.items():
        if rows:
            newest = max(r.method_version for r in rows)
            rows = [r for r in rows if r.method_version == newest]
        out[mid] = sorted(rows, key=lambda r: (r.period_start, r.period))
    return out
