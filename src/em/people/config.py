"""People signals config: thresholds, evidence sources and peer-range approval (data repo)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, field_validator, model_validator

from em.config import ConfigModel
from em.store.jsonl import atomic_write
from em.yamlio import safe_load

DATA_PEOPLE = Path("config") / "people.yaml"

EVIDENCE_SOURCES = ("linear_project_lead", "milestones", "cross_team_reviews", "incidents", "design_docs", "manual")


class StuckConfig(ConfigModel):
    size_percentile: int = Field(85, ge=1, le=99)
    quiet_working_days: int = Field(3, ge=1)
    min_size_samples: int = Field(8, ge=1)
    waiting_states: list[str] = Field(default_factory=list)


class SlippingConfig(ConfigModel):
    min_baseline_weeks: int = Field(12, ge=1)
    window_weeks: int = Field(4, ge=1)
    drop_fraction: float = Field(0.30, gt=0, lt=1)
    min_known_weeks: int = Field(3, ge=1)
    min_availability: float = Field(0.4, ge=0, le=1)


def _default_sources() -> dict[str, Literal["on", "off"]]:
    return {name: "on" for name in EVIDENCE_SOURCES}


class EvidenceConfig(ConfigModel):
    sources: dict[str, Literal["on", "off"]] = Field(default_factory=_default_sources)
    incident_label: str = "incident"
    docs_locations: list[str] = Field(default_factory=list)

    @field_validator("sources", mode="before")
    @classmethod
    def _yaml_booleans(cls, v):
        # YAML 1.1 reads a bare on/off as a boolean.
        if isinstance(v, dict):
            return {k: ("on" if x is True else "off" if x is False else x) for k, x in v.items()}
        return v

    @field_validator("sources")
    @classmethod
    def _known_sources(cls, v):
        unknown = sorted(set(v) - set(EVIDENCE_SOURCES))
        if unknown:
            raise ValueError(f"unknown evidence source: {', '.join(unknown)}")
        return {**_default_sources(), **v}


class PeersConfig(ConfigModel):
    enabled: bool = False
    approved_on: date | None = None
    approval_note: str | None = None
    min_peers: int = Field(5, ge=1)
    window_weeks: int = Field(26, ge=1)
    min_active_weeks: int = Field(8, ge=1)
    linear_team_ids: list[str] = Field(default_factory=list)
    repos: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _approval_required(self) -> PeersConfig:
        if self.enabled and (self.approved_on is None or not (self.approval_note or "").strip()):
            raise ValueError("peers cannot be enabled without approved_on and a non-blank approval_note")
        return self


class PeopleConfig(ConfigModel):
    stuck: StuckConfig = Field(default_factory=StuckConfig)
    slipping: SlippingConfig = Field(default_factory=SlippingConfig)
    evidence: EvidenceConfig = Field(default_factory=EvidenceConfig)
    peers: PeersConfig = Field(default_factory=PeersConfig)


def people_path(config_dir: Path, data_dir: Path) -> Path | None:
    """<data>/config/people.yaml if it exists, else None."""
    real = Path(data_dir) / DATA_PEOPLE
    return real if real.exists() else None


def writable_people_path(data_dir: Path) -> Path:
    """Always <data>/config/people.yaml, so write commands never touch the code repo."""
    return Path(data_dir) / DATA_PEOPLE


def load_people(config_dir: Path, data_dir: Path) -> PeopleConfig:
    p = people_path(config_dir, data_dir)
    if p is None:
        return PeopleConfig()
    try:
        raw = safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"{p}: {exc}") from exc
    return PeopleConfig.model_validate(raw)


def save_people(cfg: PeopleConfig, path: Path) -> None:
    atomic_write(Path(path), yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False, allow_unicode=True))
