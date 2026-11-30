"""Build the demo sandbox. Later tasks fill config/ and data/; this one prepares the folder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from em.demo.safety import prepare_target


@dataclass(frozen=True)
class GenerateResult:
    out: Path
    config: Path
    data: Path
    tour: Path
    teams: tuple[str, ...]


def generate(out: Path, seed: int, now: datetime, force: bool, config_dir: Path,
             now_arg: str | None = None) -> GenerateResult:
    root = prepare_target(out, force, config_dir)
    config, data = root / "config", root / "data"
    config.mkdir()
    data.mkdir()
    return GenerateResult(out=root, config=config, data=data, tour=root / "TOUR.md", teams=())
