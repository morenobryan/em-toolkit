"""Weekly past plan snapshots, each seeing only the world as it stood then, and the snapshots at `now`."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from em.compare.report import write_snapshot
from em.compute import build_context
from em.demo.sandbox import compute_now, log_run
from em.demo.world import TeamWorld, world_as_of
from em.model import Record
from em.pipeline import load_config
from em.plan.config import load_planning
from em.plan.track import record_snapshots
from em.store.jsonl import JsonlStore
from em.plan.timeoff import TimeOff, active_time_off
from em.workweek import load_after_hours, load_holidays

SNAPSHOT_WEEKS = 6


class AsOfStore(JsonlStore):
    """A store whose `load()` returns the given views for source classes (Linear, GitHub, TimeOff) and
    delegates everything else, and every write, to the real store at `root`."""

    def __init__(self, root: Path, views: dict[type[Record], list[Record]]):
        super().__init__(root)
        self.views = views

    def load(self, model_cls):
        if model_cls in self.views:
            return list(self.views[model_cls])
        return super().load(model_cls)


def snapshot_times(now: datetime) -> list[datetime]:
    return [now - timedelta(weeks=k) for k in range(SNAPSHOT_WEEKS, 0, -1)]


def write_history(config: Path, data: Path, worlds: list[TeamWorld], now: datetime) -> None:
    teams, catalogue, _ = load_config(config, data)
    holidays, after_hours = load_holidays(config, data), load_after_hours(config)
    cfg = load_planning(config, data)
    real = JsonlStore(data)
    all_off = real.load(TimeOff)
    for t in snapshot_times(now):
        log_run(data, t, worlds)
        views = world_as_of(worlds, t)
        views[TimeOff] = [r for r in all_off if r.recorded_at <= t]
        store = AsOfStore(data, views)
        off = [r for r in views[TimeOff] if not r.removed]
        for team in teams:
            ctx = build_context(store, team, catalogue, t, {"linear": t, "github": t}, holidays, after_hours)
            record_snapshots(store, ctx, cfg, holidays, off)


def write_today(config: Path, data: Path, worlds: list[TeamWorld], now: datetime) -> None:
    log_run(data, now, worlds)
    compute_now(config, data, now)
    teams, catalogue, _ = load_config(config, data)
    holidays, after_hours = load_holidays(config, data), load_after_hours(config)
    cfg = load_planning(config, data)
    store = JsonlStore(data)
    off = active_time_off(store)
    for team in teams:
        ctx = build_context(store, team, catalogue, now, {"linear": now, "github": now}, holidays, after_hours)
        record_snapshots(store, ctx, cfg, holidays, off)
    for team in teams:
        write_snapshot(store, data, config, team, now, holidays)
