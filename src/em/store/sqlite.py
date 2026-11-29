"""SQLite query cache, always rebuilt from the JSONL store."""

from __future__ import annotations

import hashlib
import json
import os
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


META_TABLE = "_cache_meta"
CACHE_VERSION = 1  # bump when the cache layout changes without a record schema change


def fingerprint(store: JsonlStore) -> str:
    """What the cache is built from: each raw and metric-snapshot file (path, size, mtime, inode,
    ctime), the record schemas and CACHE_VERSION. Any write to the store changes it: atomic_write
    renames a new file into place, so even a same-size rewrite within one coarse mtime tick gets a
    new inode and ctime."""
    h = hashlib.sha256()
    h.update(f"version:{CACHE_VERSION}\n".encode())
    for cls in ALL_RECORDS:
        h.update(f"{cls.ENTITY}:{','.join(cls.model_fields)}\n".encode())
    root = store.root
    files = [*(root / "raw").glob("**/*.jsonl"), *(root / "snapshots" / "metrics").glob("*.jsonl")]
    for path in sorted(files):
        st = path.stat()
        h.update(f"{path.relative_to(root).as_posix()}:{st.st_size}:{st.st_mtime_ns}:{st.st_ino}:"
                 f"{st.st_ctime_ns}\n".encode())
    return h.hexdigest()


def _stored_fingerprint(db_path: Path) -> str | None:
    if not db_path.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = con.execute(f'SELECT value FROM "{META_TABLE}" WHERE key = ?', ("fingerprint",)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:  # an older cache without the table, or not a database: rebuild it
        return None
    return row[0] if row else None


def ensure_cache(store: JsonlStore, db_path: Path) -> bool:
    """Rebuild the cache only when the store changed since it was built (I4). True if it rebuilt."""
    db_path = Path(db_path)
    if _stored_fingerprint(db_path) == fingerprint(store):
        return False
    rebuild(store, db_path)
    return True


def rebuild(store: JsonlStore, db_path: Path) -> dict[str, int]:
    """Build the cache into a private temp file, then move it over `db_path`, so concurrent
    rebuilds (several `em query` at once) never share a half-built database (I4)."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    stamp = fingerprint(store)  # taken first: a write during the build makes the next call rebuild
    tmp = db_path.with_name(f"{db_path.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    try:
        counts = _build(store, tmp, stamp)
        os.replace(tmp, db_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return counts


def _build(store: JsonlStore, db_path: Path, stamp: str) -> dict[str, int]:
    con = sqlite3.connect(db_path)
    counts: dict[str, int] = {}
    try:
        for cls in ALL_RECORDS:
            table = cls.ENTITY
            cols = list(cls.model_fields)
            defs = ", ".join(f'"{c}"' + (" PRIMARY KEY" if c == "id" else "") for c in cols)
            con.execute(f'CREATE TABLE "{table}" ({defs})')
            rows = [
                tuple(_cell(v) for v in (rec.model_dump(mode="json")[c] for c in cols))
                for rec in store.load(cls)
            ]
            ph = ", ".join("?" * len(cols))
            con.executemany(f'INSERT INTO "{table}" VALUES ({ph})', rows)
            counts[table] = len(rows)

        con.execute('CREATE TABLE "metric_rows" (metric_id, team, period, data)')
        rows = []
        snap = store.root / "snapshots" / "metrics"
        if snap.exists():
            for path in sorted(snap.glob("*.jsonl")):
                for line in path.read_text(encoding="utf-8").split("\n"):
                    if line.strip():
                        obj = json.loads(line)
                        rows.append((obj.get("metric_id"), obj.get("team"), obj.get("period"), line))
        con.executemany('INSERT INTO "metric_rows" VALUES (?, ?, ?, ?)', rows)
        counts["metric_rows"] = len(rows)
        con.execute(f'CREATE TABLE "{META_TABLE}" (key PRIMARY KEY, value)')
        con.execute(f'INSERT INTO "{META_TABLE}" VALUES (?, ?)', ("fingerprint", stamp))
        con.commit()
    finally:
        con.close()
    return counts
