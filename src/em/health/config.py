"""Health dashboard config: areas and metric roles (code repo), artifact URL (data repo)."""

from __future__ import annotations

from datetime import time
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, field_validator, model_validator

from em.config import Catalogue, ConfigModel
from em.store.jsonl import atomic_write
from em.yamlio import safe_load

Role = Literal["signal", "band", "threshold", "health_check"]
Direction = Literal["higher_better", "lower_better"]

DATA_DASHBOARD = Path("config") / "dashboard.yaml"
HEALTH_CHECK_PREFIX = "health_check."


def topic_slug(topic: str) -> str:
    return topic.strip().lower().replace(" ", "_")


class MetricRef(ConfigModel):
    id: str
    direction: Direction
    role: Role
    red_above: float | None = None
    yellow_above: float | None = None


class Area(ConfigModel):
    id: str
    name: str
    order: int
    weight: float = 1.0
    metrics: list[MetricRef]


class AfterHours(ConfigModel):
    """Working window [start, end) in the team timezone; events outside it count as after hours."""
    start: str = "08:00"
    end: str = "19:00"

    @field_validator("start", "end")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        try:
            time.fromisoformat(v)
        except ValueError:
            raise ValueError(f"after_hours time must be HH:MM, got {v!r}") from None
        return v

    @model_validator(mode="after")
    def _ordered(self) -> AfterHours:
        if time.fromisoformat(self.start) >= time.fromisoformat(self.end):
            raise ValueError(f"after_hours start {self.start} must be before end {self.end}")
        return self

    def window(self) -> tuple[time, time]:
        return time.fromisoformat(self.start), time.fromisoformat(self.end)


class HealthConfig(ConfigModel):
    areas: list[Area]
    health_check_topics: list[str]
    health_check_max_age_days: int = 45
    slots: list[str] = Field(default_factory=lambda: ["08:07", "10:07", "12:07", "14:07", "16:07", "18:07"])
    stale_missed_slots: int = 2
    after_hours: AfterHours = Field(default_factory=AfterHours)


def load_health(path: Path, catalogue: Catalogue) -> HealthConfig:
    cfg = HealthConfig.model_validate(safe_load(Path(path).read_text(encoding="utf-8")) or {})
    orders = [a.order for a in cfg.areas]
    if len(set(orders)) != len(orders):
        raise ValueError(f"duplicate area order in {path}: {sorted(orders)}")
    if len({a.id for a in cfg.areas}) != len(cfg.areas):
        raise ValueError(f"duplicate area id in {path}")
    slugs = {topic_slug(t) for t in cfg.health_check_topics}
    if len(slugs) != len(cfg.health_check_topics):
        raise ValueError("duplicate health_check_topics")
    known = {m.id for m in catalogue.metrics}
    for area in cfg.areas:
        for m in area.metrics:
            if m.role == "health_check":
                if not m.id.startswith(HEALTH_CHECK_PREFIX) or m.id[len(HEALTH_CHECK_PREFIX):] not in slugs:
                    raise ValueError(f"area {area.id}: {m.id!r} is not health_check.<configured topic slug>")
            elif m.id.startswith(HEALTH_CHECK_PREFIX):
                raise ValueError(f"area {area.id}: {m.id!r} must have role health_check")
            elif m.id not in known:
                raise ValueError(f"area {area.id}: unknown metric {m.id!r}")
            if m.role == "threshold":
                if m.red_above is None and m.yellow_above is None:
                    raise ValueError(f"area {area.id}: threshold metric {m.id!r} needs at least one limit "
                                     "(red_above or yellow_above)")
                if m.direction != "lower_better":
                    raise ValueError(f"area {area.id}: threshold metric {m.id!r} must be lower_better")
    return cfg


def load_health_topics(config_dir: Path) -> list[str] | None:
    """Configured health-check topics from <config>/health.yaml, or None when that file is absent."""
    path = Path(config_dir) / "health.yaml"
    if not path.exists():
        return None
    return HealthConfig.model_validate(safe_load(path.read_text(encoding="utf-8")) or {}).health_check_topics


def load_after_hours(config_dir: Path) -> tuple[time, time]:
    """The working window from <config>/health.yaml `after_hours`; 08:00-19:00 when the file or the
    section is absent. Only that section is read, so the metric pipeline does not depend on the
    dashboard areas being valid; an invalid window still fails loudly."""
    path = Path(config_dir) / "health.yaml"
    raw = (safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    return AfterHours.model_validate(raw.get("after_hours") or {}).window()


class DashboardConfig(ConfigModel):
    artifact_url: str | None = None
    republish: Literal["auto", "manual"] = "auto"


def dashboard_path(config_dir: Path, data_dir: Path) -> Path | None:
    """<data>/config/dashboard.yaml if it exists, else None."""
    real = Path(data_dir) / DATA_DASHBOARD
    return real if real.exists() else None


def writable_dashboard_path(data_dir: Path) -> Path:
    """Always <data>/config/dashboard.yaml, so write commands never touch the code repo."""
    return Path(data_dir) / DATA_DASHBOARD


def load_dashboard(config_dir: Path, data_dir: Path) -> DashboardConfig:
    p = dashboard_path(config_dir, data_dir)
    if p is None:
        return DashboardConfig()
    return DashboardConfig.model_validate(safe_load(p.read_text(encoding="utf-8")) or {})


def save_dashboard(cfg: DashboardConfig, path: Path) -> None:
    atomic_write(Path(path), yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False, allow_unicode=True))
