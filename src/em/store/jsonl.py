"""Deterministic, git-friendly JSONL store: raw/<SOURCE>/<ENTITY>/<partition>.jsonl."""

from __future__ import annotations

import json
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
        groups: dict[tuple[type[Record], str], dict[str, str]] = defaultdict(dict)
        for rec in records:
            groups[(type(rec), rec.partition())][rec.id] = _line(rec)  # last write wins
        changed = 0
        for (cls, part), incoming in sorted(groups.items(), key=lambda kv: (kv[0][0].ENTITY, kv[0][1])):
            path = self._dir(cls) / f"{part}.jsonl"
            current = self._read_lines(path)
            diff = sum(1 for k, v in incoming.items() if current.get(k) != v)
            if diff == 0:
                continue
            current.update(incoming)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(current[k] + "\n" for k in sorted(current)), encoding="utf-8")
            changed += diff
        return changed

    def load(self, model_cls: type[R]) -> list[R]:
        d = self._dir(model_cls)
        if not d.exists():
            return []
        out: list[R] = []
        for path in sorted(d.glob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    out.append(model_cls.model_validate_json(line))
        return out

    def read_state(self, name: str) -> dict:
        path = self.root / "state" / f"{name}.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def write_state(self, name: str, data: dict) -> None:
        path = self.root / "state" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dumps(data) + "\n", encoding="utf-8")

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
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(dumps(records[k]) + "\n" for k in sorted(records)), encoding="utf-8")
