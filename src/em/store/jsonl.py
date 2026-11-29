"""Deterministic, git-friendly JSONL store: raw/<SOURCE>/<ENTITY>/<partition>.jsonl."""

from __future__ import annotations

import json
import os
import tempfile
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import TypeVar

from em.model import Record

R = TypeVar("R", bound=Record)


def dumps(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _line(rec: Record) -> str:
    return dumps(rec.model_dump(mode="json"))


def atomic_write(path: Path, text: str) -> None:
    """Write `text` to a temp file in the same directory, then rename it over `path`, so a
    crash never leaves a truncated partition or state file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class JsonlStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _dir(self, cls: type[Record]) -> Path:
        return self.root / "raw" / cls.SOURCE / cls.ENTITY

    def _read_lines(self, path: Path) -> dict[str, str]:
        """Map record id -> serialized line for one partition file."""
        if not path.exists():
            return {}
        out: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                out[json.loads(line)["id"]] = line
        return out

    def upsert(self, records: Iterable[Record]) -> int:
        """Insert or replace records by id. A record whose partition field changed (e.g. a
        rescheduled cycle) is removed from its old partition, so an id lives in one file."""
        groups: dict[tuple[type[Record], str], dict[str, str]] = defaultdict(dict)
        home: dict[type[Record], dict[str, str]] = defaultdict(dict)  # id -> partition
        for rec in records:
            cls, part = type(rec), rec.partition()
            prev = home[cls].get(rec.id)
            if prev is not None and prev != part:
                del groups[(cls, prev)][rec.id]
            home[cls][rec.id] = part
            groups[(cls, part)][rec.id] = _line(rec)  # last write wins
        # Each partition being written: its current lines, and the ids it holds whose incoming
        # copy lives in another partition (moved). Partitions receiving moved records are written
        # first; a rewrite strips a moved id once its new partition is written (two partitions
        # swapping records leave the rest to _drop_moved). So a crash never leaves an id in no
        # file, and the newest file never holds a stale copy.
        current = {key: self._read_lines(self._dir(key[0]) / f"{key[1]}.jsonl") for key in groups}
        moved = {key: [k for k in lines if home[key[0]].get(k, key[1]) != key[1]] for key, lines in current.items()}
        receiving = {(key[0], home[key[0]][k]) for key, ids in moved.items() for k in ids}
        changed = 0
        written: set[tuple[type[Record], str]] = set()
        for key in sorted(groups, key=lambda kv: (kv not in receiving, kv[0].ENTITY, kv[1])):
            cls, part = key
            incoming, lines = groups[key], current[key]
            strip = [k for k in moved[key] if (cls, home[cls][k]) in written]
            diff = sum(1 for k, v in incoming.items() if lines.get(k) != v)
            written.add(key)
            if diff == 0 and not strip:
                continue
            for k in strip:
                del lines[k]
            lines.update(incoming)
            atomic_write(self._dir(cls) / f"{part}.jsonl", "".join(lines[k] + "\n" for k in sorted(lines)))
            changed += diff
        # Only once the new partitions are written (M7): a failure in between leaves a moved record
        # in its old partition rather than in none.
        for cls in sorted((c for c in home if c.PARTITION_FIELD is not None), key=lambda c: c.ENTITY):
            self._drop_moved(cls, home[cls])
        return changed

    def _drop_moved(self, cls: type[Record], home: dict[str, str]) -> None:
        """Remove ids from partitions other than their incoming one; drop emptied files."""
        d = self._dir(cls)
        if not d.exists():
            return
        for path in sorted(d.glob("*.jsonl")):
            current = self._read_lines(path)
            stale = [k for k in current if k in home and home[k] != path.stem]
            if not stale:
                continue
            for k in stale:
                del current[k]
            if current:
                atomic_write(path, "".join(current[k] + "\n" for k in sorted(current)))
            else:
                path.unlink()

    def delete(self, cls: type[Record], ids: Iterable[str]) -> int:
        """Remove records of one type by id from every partition; emptied files are dropped.
        Returns the number of records removed."""
        wanted = set(ids)
        d = self._dir(cls)
        if not wanted or not d.exists():
            return 0
        removed = 0
        for path in sorted(d.glob("*.jsonl")):
            current = self._read_lines(path)
            gone = [k for k in current if k in wanted]
            if not gone:
                continue
            for k in gone:
                del current[k]
            removed += len(gone)
            if current:
                atomic_write(path, "".join(current[k] + "\n" for k in sorted(current)))
            else:
                path.unlink()
        return removed

    def load(self, model_cls: type[R]) -> list[R]:
        """All records of a type. Ids are unique: should an id appear in several partitions (a crash
        between writing a moved record and dropping its old copy, or a store written before
        partition moves were handled), the copy in the most recently written file wins."""
        d = self._dir(model_cls)
        if not d.exists():
            return []
        out: dict[str, R] = {}
        written: dict[str, int] = {}  # id -> mtime of the file its kept copy came from
        for path in sorted(d.glob("*.jsonl")):  # name order, so the result order stays stable
            mtime = path.stat().st_mtime_ns
            for line in path.read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    rec = model_cls.model_validate_json(line)
                    if written.get(rec.id, -1) <= mtime:
                        out[rec.id], written[rec.id] = rec, mtime
        return list(out.values())

    def get(self, model_cls: type[R], rec_id: str, partition: str) -> R | None:
        """One record by id from one partition (`model_cls.partition_key(...)`), or None. A malformed
        line raises (ValueError for bad JSON or a failed validation, KeyError for a line with no id)."""
        line = self._read_lines(self._dir(model_cls) / f"{partition}.jsonl").get(rec_id)
        return model_cls.model_validate_json(line) if line is not None else None

    def read_state(self, name: str) -> dict:
        path = self.root / "state" / f"{name}.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def write_state(self, name: str, data: dict) -> None:
        path = self.root / "state" / f"{name}.json"
        atomic_write(path, dumps(data) + "\n")

    def clear_state(self, name: str) -> None:
        (self.root / "state" / f"{name}.json").unlink(missing_ok=True)

    # ---------------------------------------------------------- derived snapshots

    def read_partition(self, rel: str) -> dict[str, dict]:
        """Records of one derived JSONL partition (path relative to the root), keyed by id."""
        path = self.root / rel
        if not path.exists():
            return {}
        out: dict[str, dict] = {}
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                obj = json.loads(line)
                out[obj["id"]] = obj
        return out

    def write_partition(self, rel: str, records: dict[str, dict]) -> None:
        """Write a derived partition deterministically: sorted by id, one record per line."""
        path = self.root / rel
        atomic_write(path, "".join(dumps(records[k]) + "\n" for k in sorted(records)))
