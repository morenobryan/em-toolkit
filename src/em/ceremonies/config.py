"""Ceremonies config: per-person settings live in the data repo, only a synthetic example here."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field

from em.config import ConfigModel
from em.store.jsonl import atomic_write
from em.workweek import DATA_CEREMONIES, EXAMPLE_FILE
from em.yamlio import safe_load

Capability = Literal["ok", "missing", "unknown"]
MeetingType = Literal["report_1on1", "manager_1on1", "retro", "daily"]
Channel = Literal["slack", "email"]

CAPABILITY_KEYS = (
    "notion_create_under_parent",
    "notion_todo_blocks",
    "slack_dm_as_user",
    "gmail_send",
    "granola_search",
    "linear_create_issue",
    "slack_post_channel",
    "notion_write_page",
)


class Rules(ConfigModel):
    retro_title: str = r"(?i)retro"
    daily_title: str = r"(?i)daily|stand-?up|sync"


class NotesSources(ConfigModel):
    default: Literal["granola", "gemini", "manual"] = "granola"
    by_type: dict[MeetingType, str] = Field(default_factory=dict)
    by_person: dict[str, str] = Field(default_factory=dict)


class Capture(ConfigModel):
    first_try_minutes: int = 15


class Nudges(ConfigModel):
    daily_overdue_working_days: int = 2
    nudge_every_working_days: int = 3
    max_nudges_per_person_per_day: int = 2
    draft_expiry_working_days: int = 3
    default_channel: Channel = "slack"
    channel_by_person: dict[str, Channel] = Field(default_factory=dict)


class Notion(ConfigModel):
    action_items: str | None = None
    private_notes: str | None = None
    one_on_one_pages: str | None = None
    growth_plans: str | None = None
    retro_summaries: str | None = None
    drafts: str | None = None
    captured_meetings: str | None = None
    briefs: str | None = None
    person_parent_pages: dict[str, str] = Field(default_factory=dict)
    # Ruling P12: each report's inline "1:1 Pages" database, created inside their parent page.
    person_one_on_one_dbs: dict[str, str] = Field(default_factory=dict)
    template_id: str | None = None


class Retro(ConfigModel):
    label: str = "retro"
    recurring_theme_min: int = 2
    recurring_theme_window: int = 4
    theme_metric_areas: dict[str, str] = Field(default_factory=dict)


class PersonFacts(ConfigModel):
    current_weeks: int = 4
    previous_weeks: int = 8


def _unknown_caps() -> dict[str, Capability]:
    return {k: "unknown" for k in CAPABILITY_KEYS}


class CeremoniesConfig(ConfigModel):
    team: str
    bryan_email: str
    manager_email: str | None = None
    timezone: str
    holidays: list[date] = Field(default_factory=list)
    rules: Rules = Field(default_factory=Rules)
    notes: NotesSources = Field(default_factory=NotesSources)
    capture: Capture = Field(default_factory=Capture)
    nudges: Nudges = Field(default_factory=Nudges)
    notion: Notion = Field(default_factory=Notion)
    retro: Retro = Field(default_factory=Retro)
    person_facts: PersonFacts = Field(default_factory=PersonFacts)
    capabilities: dict[str, Capability] = Field(default_factory=_unknown_caps)
    evidence_max_chars: int = 200
    text_max_chars: int = 300


def ceremonies_path(config_dir: Path, data_dir: Path) -> Path:
    """<data>/config/ceremonies.yaml if present, else the synthetic example in the code repo."""
    real = Path(data_dir) / DATA_CEREMONIES
    return real if real.exists() else Path(config_dir) / EXAMPLE_FILE


def writable_ceremonies_path(config_dir: Path, data_dir: Path) -> Path:
    """Always <data>/config/ceremonies.yaml; seeded from the example if missing, so write
    commands never touch the code repo."""
    real = Path(data_dir) / DATA_CEREMONIES
    if not real.exists():
        atomic_write(real, (Path(config_dir) / EXAMPLE_FILE).read_text())
    return real


def load_ceremonies(path: Path) -> CeremoniesConfig:
    raw = safe_load(Path(path).read_text()) or {}
    return CeremoniesConfig.model_validate(raw)


def load_effective(config_dir: Path, data_dir: Path) -> CeremoniesConfig:
    """The config a command acts on. Without the data repo's own ceremonies.yaml the synthetic example
    is read for its shape only: its holidays are not real, so there are none."""
    path = ceremonies_path(config_dir, data_dir)
    cfg = load_ceremonies(path)
    return cfg if path == Path(data_dir) / DATA_CEREMONIES else cfg.model_copy(update={"holidays": []})


def save_ceremonies(cfg: CeremoniesConfig, path: Path) -> None:
    text = yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
    atomic_write(Path(path), text)
