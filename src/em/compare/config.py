"""Cross-team comparison config and approval gate (data repo)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, field_validator, model_validator

from em.config import ConfigModel
from em.store.jsonl import JsonlStore, atomic_write
from em.yamlio import safe_load

DATA_COMPARE = Path("config") / "compare.yaml"
STORE_DIR = "compare"
KEY_RE = re.compile(r"t[0-9]+")
MAX_FOCUS_LINE = 200
MIN_TEAMS_FLOOR = 5  # Ruling C18: below 5 teams, single values can be recovered


class CompareTeam(ConfigModel):
    key: str
    label: str | None = None  # Bryan's own note; only ever shown by `show-config`
    linear_team_id: str | None = None
    repos: list[str] = Field(default_factory=list)
    shared_repos: list[str] = Field(default_factory=list)  # subset of repos the team doesn't own alone
    confirmed: list[str] = Field(default_factory=list)  # team-config sections Bryan confirmed

    @field_validator("key")
    @classmethod
    def _neutral_key(cls, v: str) -> str:
        if not KEY_RE.fullmatch(v):
            raise ValueError(f"team key must look like t1, t2, ...: {v!r}")
        return v

    @model_validator(mode="after")
    def _shared_subset(self) -> CompareTeam:
        extra = sorted(set(self.shared_repos) - set(self.repos))
        if extra:
            raise ValueError(f"shared_repos must be listed in repos: {', '.join(extra)}")
        return self


class VpPage(ConfigModel):
    artifact_url: str | None = None
    republish: Literal["auto", "manual"] = "auto"
    focus: list[str] = Field(default_factory=list)

    @field_validator("focus")
    @classmethod
    def _focus_length(cls, v: list[str]) -> list[str]:
        if any(len(line) > MAX_FOCUS_LINE for line in v):
            raise ValueError(f"each focus line must be at most {MAX_FOCUS_LINE} characters")
        return v


class CompareConfig(ConfigModel):
    enabled: bool = False
    approved_on: date | None = None
    approval_note: str | None = None
    min_teams: int = Field(MIN_TEAMS_FLOOR, ge=MIN_TEAMS_FLOOR)
    window_weeks: int = Field(12, ge=4)
    min_weeks_with_data: int = 6
    teams: list[CompareTeam] = Field(default_factory=list)
    vp_page: VpPage = Field(default_factory=VpPage)

    @model_validator(mode="after")
    def _approval_required(self) -> CompareConfig:
        if self.enabled and (self.approved_on is None or not (self.approval_note or "").strip()):
            raise ValueError("compare cannot be enabled without approved_on and a non-blank approval_note")
        keys = [t.key for t in self.teams]
        if len(keys) != len(set(keys)):
            raise ValueError("team keys must be unique")
        return self


def compare_path(config_dir: Path, data_dir: Path) -> Path | None:
    """<data>/config/compare.yaml if it exists, else None."""
    real = Path(data_dir) / DATA_COMPARE
    return real if real.exists() else None


def writable_compare_path(data_dir: Path) -> Path:
    """Always <data>/config/compare.yaml, so write commands never touch the code repo."""
    return Path(data_dir) / DATA_COMPARE


def load_compare(config_dir: Path, data_dir: Path) -> CompareConfig:
    p = compare_path(config_dir, data_dir)
    if p is None:
        return CompareConfig()
    try:
        raw = safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"{p}: {exc}") from exc
    return CompareConfig.model_validate(raw)


def save_compare(cfg: CompareConfig, path: Path) -> None:
    atomic_write(Path(path), yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False, allow_unicode=True))


def team_dir(data_dir: Path, key: str) -> Path:
    if not KEY_RE.fullmatch(key):
        raise ValueError(f"team key must look like t1, t2, ...: {key!r}")
    return Path(data_dir) / STORE_DIR / key


def compare_store(data_dir: Path, key: str) -> JsonlStore:
    return JsonlStore(team_dir(data_dir, key))


def team_config_path(data_dir: Path, key: str) -> Path:
    return team_dir(data_dir, key) / "team.yaml"


def is_approved(cfg: CompareConfig) -> bool:
    """The one approval gate: comparison is on and approval is on record."""
    return bool(cfg.enabled and cfg.approved_on and (cfg.approval_note or "").strip())
