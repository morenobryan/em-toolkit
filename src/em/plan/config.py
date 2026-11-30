"""Planning config: tracked projects, flag thresholds and update settings (data repo)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, model_validator

from em.config import ConfigModel
from em.model import Project, ProjectMilestone
from em.publish import PublishSettings
from em.store.jsonl import atomic_write
from em.yamlio import safe_load

DATA_PLANNING = Path("config") / "planning.yaml"


class TrackedProject(ConfigModel):
    linear_project_id: str
    kind: Literal["fixed_scope", "fixed_date"]
    target: date | None = None
    mvp_milestone: str | None = None
    share: float | None = Field(None, gt=0, le=1)
    unit: Literal["auto", "items", "points"] = "auto"
    team: str | None = None  # a team key; None: tracked by every team


class PlanFlags(ConfigModel):
    min_chance: float = 0.70
    drop_points: int = Field(20, ge=0)
    drop_days: int = Field(14, ge=1)
    growth_weeks: int = Field(3, ge=1)


class UpdateSettings(ConfigModel):
    channel: Literal["slack", "notion"] = "slack"
    slack_channel_id: str | None = None
    notion_page_id: str | None = None
    weekday: Literal["mon", "tue", "wed", "thu", "fri"] = "thu"
    draft_expiry_working_days: int = Field(2, ge=0)


class _PlanningBody(ConfigModel):
    projects: list[TrackedProject] = Field(default_factory=list)
    flags: PlanFlags = Field(default_factory=PlanFlags)
    update: UpdateSettings = Field(default_factory=UpdateSettings)


# PublishSettings comes first in the bases so the YAML keeps its order: the body, then the publish keys.
class PlanningConfig(PublishSettings, _PlanningBody):

    @model_validator(mode="after")
    def _unique_projects(self) -> PlanningConfig:
        ids = [p.linear_project_id for p in self.projects]
        dups = sorted({i for i in ids if ids.count(i) > 1})
        if dups:
            raise ValueError(f"duplicate linear_project_id: {', '.join(dups)}")
        return self

    def projects_for(self, team: str) -> list[TrackedProject]:
        """The entries this team tracks: untagged ones and those tagged with `team`, in file order."""
        return [p for p in self.projects if p.team is None or p.team == team]


def planning_path(config_dir: Path, data_dir: Path) -> Path | None:
    """<data>/config/planning.yaml if it exists, else None."""
    real = Path(data_dir) / DATA_PLANNING
    return real if real.exists() else None


def writable_planning_path(data_dir: Path) -> Path:
    """Always <data>/config/planning.yaml, so write commands never touch the code repo."""
    return Path(data_dir) / DATA_PLANNING


def load_planning(config_dir: Path, data_dir: Path) -> PlanningConfig:
    p = planning_path(config_dir, data_dir)
    if p is None:
        return PlanningConfig()
    return PlanningConfig.model_validate(safe_load(p.read_text(encoding="utf-8")) or {})


def save_planning(cfg: PlanningConfig, path: Path) -> None:
    atomic_write(Path(path), yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False, allow_unicode=True))


def resolve_project(projects: list[Project], ref: str) -> Project:
    """A Linear project by id, else by exact case-insensitive name."""
    for p in projects:
        if p.id == ref:
            return p
    named = [p for p in projects if p.name.casefold() == ref.strip().casefold()]
    if not named:
        raise ValueError(f"no Linear project matches {ref!r}")
    if len(named) > 1:
        raise ValueError(f"several projects match {ref!r}: " + ", ".join(sorted(p.id for p in named)))
    return named[0]


def resolve_milestone(milestones: list[ProjectMilestone], project_id: str, ref: str | None) -> ProjectMilestone | None:
    """A milestone of the project by id or name; with no ref, the one named "mvp" (if any)."""
    mine = [m for m in milestones if m.project_id == project_id]
    if ref is None:
        return next((m for m in mine if m.name.casefold() == "mvp"), None)
    for m in mine:
        if m.id == ref:
            return m
    named = [m for m in mine if m.name.casefold() == ref.strip().casefold()]
    if not named:
        raise ValueError(f"no milestone matches {ref!r}")
    if len(named) > 1:
        raise ValueError(f"several milestones match {ref!r}")
    return named[0]
