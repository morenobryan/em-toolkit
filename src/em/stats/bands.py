from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from em.yamlio import safe_load

Metric = Literal["deploy_frequency", "lead_time", "change_failure_rate", "recovery_time"]
_ORDER = ("elite", "high", "medium")


@dataclass
class Bands:
    raw: dict[str, Any]


def load_bands(path: Path) -> Bands:
    return Bands(raw=safe_load(Path(path).read_text(encoding="utf-8")))


def _meets(th: dict[str, float], v: float) -> bool:
    if "min" in th and not v >= th["min"]:
        return False
    if "min_exclusive" in th and not v > th["min_exclusive"]:
        return False
    if "max" in th and not v <= th["max"]:
        return False
    if "max_exclusive" in th and not v < th["max_exclusive"]:
        return False
    return True


def band(bands: Bands, metric: Metric, value: float) -> str | None:
    table = bands.raw.get(metric)
    if table is None:
        return None
    for name in _ORDER:
        th = table.get(name)
        if th is not None and _meets(th, value):
            return name
    return "low"
