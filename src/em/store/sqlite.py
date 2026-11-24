"""SQLite query cache, always rebuilt from the JSONL store."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from em.model import ALL_RECORDS
from em.store.jsonl import JsonlStore


def _cell(v):
    if isinstance(v, (list, dict)):
        return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if isinstance(v, bool):
        return int(v)
    return v


def rebuild(store: JsonlStore, db_path: Path) -> dict[str, int]:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    counts: dict[str, int] = {}
    try:
        for cls in ALL_RECORDS:
            table = cls.ENTITY
            cols = list(cls.model_fields)
            con.execute(f'DROP TABLE IF EXISTS "{table}"')
            defs = ", ".join(f'"{c}"' + (" PRIMARY KEY" if c == "id" else "") for c in cols)
            con.execute(f'CREATE TABLE "{table}" ({defs})')
            rows = [
                tuple(_cell(v) for v in (rec.model_dump(mode="json")[c] for c in cols))
                for rec in store.load(cls)
            ]
            ph = ", ".join("?" * len(cols))
            con.executemany(f'INSERT INTO "{table}" VALUES ({ph})', rows)
            counts[table] = len(rows)

        con.execute('DROP TABLE IF EXISTS "metric_rows"')
        con.execute('CREATE TABLE "metric_rows" (metric_id, team, period, data)')
        rows = []
        snap = store.root / "snapshots" / "metrics"
        if snap.exists():
            for path in sorted(snap.glob("*.jsonl")):
                for line in path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        obj = json.loads(line)
                        rows.append((obj.get("metric_id"), obj.get("team"), obj.get("period"), line))
        con.executemany('INSERT INTO "metric_rows" VALUES (?, ?, ?, ?)', rows)
        counts["metric_rows"] = len(rows)
        con.commit()
    finally:
        con.close()
    return counts
