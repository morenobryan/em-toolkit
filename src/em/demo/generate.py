"""Build the demo sandbox: config/, data/ and TOUR.md."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from em.demo.comparison import write_comparison
from em.demo.history import write_history, write_today
from em.demo.private import write_private
from em.demo.safety import prepare_target
from em.demo.sandbox import (
    write_config_dir, write_data_configs, write_records, write_team_configs,
)
from em.demo.stories import DEMO_TZ, OWN_TEAMS
from em.demo.tour import TourStep, render_tour, tour_steps
from em.demo.world import build_team


@dataclass(frozen=True)
class GenerateResult:
    out: Path
    config: Path
    data: Path
    tour: Path
    teams: tuple[str, ...]
    steps: tuple[TourStep, ...]


def generate(out: Path, seed: int, now: datetime, force: bool, config_dir: Path,
             now_arg: str | None = None) -> GenerateResult:
    root = prepare_target(out, force, config_dir)
    config, data = root / "config", root / "data"
    data.mkdir()
    write_config_dir(config)
    worlds = [build_team(s, seed, now) for s in OWN_TEAMS]
    write_team_configs(data, worlds)
    write_data_configs(data, worlds)
    write_records(data, worlds)
    files = write_private(config, data, worlds, seed, now)
    write_comparison(data, seed, now)
    write_history(config, data, worlds, now)
    write_today(config, data, worlds, now)
    today = now.astimezone(ZoneInfo(DEMO_TZ)).date()
    steps = tour_steps(worlds, files, today)
    tour = root / "TOUR.md"
    tour.write_text(render_tour(steps, str(out), now_arg, today))
    return GenerateResult(out=root, config=config, data=data, tour=tour,
                          teams=tuple(s.key for s in OWN_TEAMS), steps=tuple(steps))
