"""Pydantic config models and YAML loaders for teams, storage and the metric catalogue."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from em.store.jsonl import atomic_write
from em.yamlio import safe_load

ReviewStatus = Literal["detected", "confirmed", "needs_review"]
Category = Literal["backlog", "todo", "active", "waiting", "done", "canceled"]
WorkType = Literal["feature", "defect", "debt", "risk"]


class ConfigModel(BaseModel):
    """Base for every config model: an unknown key (typically a typo) is an error,
    never silently ignored."""

    model_config = ConfigDict(extra="forbid")


class Review(ConfigModel):
    status: ReviewStatus = "detected"
    note: str = ""


class Person(ConfigModel):
    id: str
    name: str
    github: str | None = None
    linear_id: str | None = None
    email: str | None = None
    slack: str | None = None
    company_start: date | None = None
    team_start: date
    team_end: date | None = None
    level: str | None = None
    allocation: float = Field(default=1.0, gt=0, le=1)
    internal_transfer: bool = False
    review: Review = Field(default_factory=Review)


class RepoConfig(ConfigModel):
    name: str  # "owner/repo"
    deploy_source: Literal["deployments", "workflow", "releases"]
    environment: str | None = "production"
    workflow_file: str | None = None
    attribution: Literal["whole_repo", "linked_linear_team", "author", "paths"] = (
        "linked_linear_team"
    )
    paths: list[str] = Field(default_factory=list)
    review: Review = Field(default_factory=Review)


class Estimates(ConfigModel):
    scale: Literal["exponential", "fibonacci", "linear", "tshirt", "none"]
    mapping: dict[str, float] = Field(default_factory=dict)
    review: Review = Field(default_factory=Review)


class Cycles(ConfigModel):
    enabled: bool
    length_weeks: int | None = None
    review: Review = Field(default_factory=Review)


class Workflow(ConfigModel):
    states: dict[str, Category]  # keyed by Linear state id
    names: dict[str, str]
    review: Review = Field(default_factory=Review)


class WorkTypes(ConfigModel):
    labels: dict[str, WorkType]
    default: WorkType | None = "feature"
    review: Review = Field(default_factory=Review)


class Incidents(ConfigModel):
    linear_labels: list[str] = Field(default_factory=lambda: ["incident"])
    use_reverts: bool = True
    hotfix_branch_prefixes: list[str] = Field(default_factory=lambda: ["hotfix/"])
    hotfix_labels: list[str] = Field(default_factory=lambda: ["hotfix"])
    review: Review = Field(default_factory=Review)


class Ramp(ConfigModel):
    start_weight: float = 0.25
    days: int = 90
    transfer_days: int = 30
    curve: Literal["assumed", "fitted"] = "assumed"
    fitted: list[float] = Field(default_factory=list)


class ProcessChange(ConfigModel):
    date: date
    note: str
    metrics: list[str] | Literal["all"] = "all"
    proposed: bool = False


SECTIONS = ("estimates", "cycles", "workflow", "work_types", "incidents", "repos", "people")


class TeamConfig(ConfigModel):
    key: str
    name: str
    linear_team_id: str
    linear_team_key: str
    timezone: str
    timezone_review: Review = Field(default_factory=lambda: Review(status="confirmed"))
    backfill_months: int = 12
    estimates: Estimates
    cycles: Cycles
    workflow: Workflow
    work_types: WorkTypes
    incidents: Incidents
    repos: list[RepoConfig]
    people: list[Person]
    process_changes: list[ProcessChange] = Field(default_factory=list)
    ramp: Ramp = Field(default_factory=Ramp)

    def section_status(self, section: str) -> ReviewStatus:
        if section == "timezone":
            return self.timezone_review.status
        if section not in SECTIONS:
            raise KeyError(f"unknown config section: {section}")
        value = getattr(self, section)
        if isinstance(value, list):
            if any(e.review.status == "needs_review" for e in value):
                return "needs_review"
            if value and all(e.review.status == "confirmed" for e in value):
                return "confirmed"
            return "detected"
        return value.review.status

    @property
    def unestimated(self) -> bool:
        """The team does not estimate (`scale: none`, Ruling S9)."""
        return self.estimates.scale == "none"

    def estimates_ok(self) -> bool:
        """Estimates are usable: the team estimates and the section does not need review."""
        return not self.unestimated and self.section_status("estimates") != "needs_review"


class StorageConfig(ConfigModel):
    owner: str
    repo: str
    branch: str = "claude/data"
    local_path: Path = Path("data")
    sign_commits: bool | None = None  # None: respect git config (Ruling R9)


class MetricDef(ConfigModel):
    id: str
    area: str
    definition: str
    formula: str
    sources: list[Literal["linear", "github"]]
    unit: str
    period_kind: Literal["week", "cycle", "window"]
    min_n: int
    method_version: int
    requires: list[str]
    cross_team_safe: bool = False


class CatalogueParams(ConfigModel):
    mc_trials: int = 10000
    mc_window_weeks: int = 12
    velocity_window: int = 6
    xmr_baseline_max: int = 20
    xmr_min_points: int = 8
    estimation_window_weeks: int = 26
    bootstrap_resamples: int = 2000
    backtest_horizon_weeks: int = 2
    composition_threshold: float = 0.20
    seed: int = 20261124
    plan_band_high: float = 0.85
    plan_band_low: float = 0.40
    plan_min_history_weeks: int = 4
    plan_own_window_weeks: int = 8
    plan_horizon_weeks: int = 104
    plan_sprint_weeks: int = 2
    plan_backtest_trials: int = 1000

    @model_validator(mode="before")
    @classmethod
    def _drop_retired(cls, data):
        """`backfill_months` was never read here (each team's own one is); an older metrics.yaml
        that still has it loads (M7)."""
        if isinstance(data, dict):
            data = {k: v for k, v in data.items() if k != "backfill_months"}
        return data


class Catalogue(ConfigModel):
    params: CatalogueParams = Field(default_factory=CatalogueParams)
    metrics: list[MetricDef] = Field(default_factory=list)

    def get(self, id: str) -> MetricDef:
        for m in self.metrics:
            if m.id == id:
                return m
        raise KeyError(id)


def _read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return safe_load(f) or {}


def load_team(path: Path) -> TeamConfig:
    return TeamConfig.model_validate(_read_yaml(Path(path)))


def load_teams(dir: Path) -> list[TeamConfig]:
    return [load_team(p) for p in sorted(Path(dir).glob("*.yaml"))]


def save_team(cfg: TeamConfig, path: Path) -> None:
    data = cfg.model_dump(mode="json")
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    atomic_write(Path(path), text)


def load_storage(path: Path) -> StorageConfig:
    return StorageConfig.model_validate(_read_yaml(Path(path)))


def load_catalogue(path: Path) -> Catalogue:
    return Catalogue.model_validate(_read_yaml(Path(path)))
