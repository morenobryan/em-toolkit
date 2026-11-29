"""The planning context (config, store, compute context, holidays) the plan commands and the shareable
report build from. Raises `ValueError`, `OSError` or `yaml.YAMLError`; the CLI turns them into messages."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from em.compute import build_context
from em.health.config import load_after_hours
from em.metrics.rows import ComputeContext
from em.pipeline import data_as_of, load_config, load_holidays, select_team
from em.plan.config import PlanningConfig, load_planning
from em.runlog import last_success
from em.store.jsonl import JsonlStore


def plan_context(config: Path, data: Path, team: str | None, now: datetime | Callable[[], datetime]
                 ) -> tuple[PlanningConfig, JsonlStore, ComputeContext, list]:
    """(planning config, store, context, holidays), loaded as `em plan sprint` does. `now` may be a callable,
    called after the config and team load, so a bad config or team is reported before a bad --now."""
    cfg = load_planning(config, data)
    team_cfg = select_team(config, data, team)
    _, catalogue, _ = load_config(config, data)
    store = JsonlStore(data)
    holidays = load_holidays(config, data)
    ctx = build_context(store, team_cfg, catalogue, now() if callable(now) else now, data_as_of(last_success(store)), holidays,
                        load_after_hours(config))
    return cfg, store, ctx, holidays
