"""Read-only queries over the SQLite cache and the metric catalogue."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from em.config import Catalogue


def rows(db_path: Path, metric_id: str | None, team: str | None, last: int) -> list[dict]:
    """Metric rows for the last `last` periods of each (metric, team) series, oldest first.
    Segment rows ride along with their period."""
    con = sqlite3.connect(db_path)
    try:
        sql, params = 'SELECT data FROM "metric_rows" WHERE 1=1', []
        if metric_id:
            sql += " AND metric_id = ?"
            params.append(metric_id)
        if team:
            sql += " AND team = ?"
            params.append(team)
        data = [json.loads(r[0]) for r in con.execute(sql, params)]
    finally:
        con.close()
    series: dict[tuple, set[str]] = {}
    for d in data:
        series.setdefault((d["metric_id"], d["team"]), set()).add(d["period_start"])
    keep = {k: set(sorted(v)[-last:]) if last > 0 else set() for k, v in series.items()}
    out = [d for d in data if d["period_start"] in keep[(d["metric_id"], d["team"])]]
    out.sort(key=lambda d: (d["metric_id"], d["team"], d["period_start"], d["segment"] or "", d["scope"]))
    return out


def describe(catalogue: Catalogue, metric_id: str) -> dict:
    m = catalogue.get(metric_id)
    return {
        "id": m.id, "area": m.area, "cross_team_safe": m.cross_team_safe, "definition": m.definition, "formula": m.formula, "unit": m.unit,
        "min_n": m.min_n, "method_version": m.method_version, "requires": list(m.requires),
        "sources": list(m.sources), "period_kind": m.period_kind,
    }
