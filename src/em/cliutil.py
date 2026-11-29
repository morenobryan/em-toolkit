"""Option aliases and helpers shared by the `em` command modules (`em.cli`, `em.plan`, `em.people`, `em.compare`)."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Optional

import typer
import yaml

from em.compute import build_context
from em.config import TeamConfig, load_team
from em.health.config import load_after_hours
from em.pipeline import data_as_of, load_config, load_holidays, teams_dir
from em.runlog import last_success
from em.sources.github import GitHubClient
from em.sources.linear import LinearClient
from em.store.jsonl import JsonlStore

ConfigOpt = Annotated[Path, typer.Option("--config", help="Config directory.")]
DataOpt = Annotated[Path, typer.Option("--data", help="Data directory.")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Machine-readable output (sorted keys).")]
NowOpt = Annotated[Optional[str], typer.Option("--now", help="Override the current time (ISO 8601); for tests.")]
TeamOpt = Annotated[Optional[str], typer.Option("--team", help="Team key (required with several teams).")]
AllTeamsOpt = Annotated[Optional[str], typer.Option("--team", help="Team key (default: every team).")]


def emit(obj, as_json: bool, human) -> None:
    if as_json:
        typer.echo(json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, default=str))
    else:
        human(obj)


def fail(msg: str, code: int = 1):
    typer.echo(f"error: {msg}", err=True)
    raise typer.Exit(code)


def now_or(raw: str | None) -> datetime:
    if raw is None:
        return datetime.now(UTC)
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def parse_date(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        fail(f"not a date (YYYY-MM-DD): {raw!r}")


def team_files(config: Path, data: Path, team: str | None = None) -> list[tuple[Path, TeamConfig]]:
    """(path, config) of each team file, from <data>/config/teams when it exists (Ruling R10),
    else <config>/teams. Commands that change a team write back to the same path."""
    out = [(p, load_team(p)) for p in sorted(teams_dir(config, data).glob("*.yaml"))]
    if team is not None:
        out = [(p, t) for p, t in out if t.key == team]
        if not out:
            fail(f"unknown team: {team}")
    return out


def tokens(sources: set[str]):
    linear = os.environ.get("LINEAR_API_KEY")
    github = os.environ.get("GITHUB_TOKEN")
    return (LinearClient(linear) if linear and "linear" in sources else None,
            GitHubClient(github) if github and "github" in sources else None)


def one_team(teams: list[tuple[Path, TeamConfig]]) -> None:
    """Dashboard commands work on exactly one team."""
    if not teams:
        fail("no team configured: add a team with em-setup first")
    if len(teams) > 1:
        fail("several teams configured; pass --team " + " | ".join(t.key for _, t in teams))


def pick_team(config: Path, data: Path, team: str | None) -> TeamConfig:
    try:
        teams = [load_team(p) for p in sorted(teams_dir(config, data).glob("*.yaml"))]
    except (OSError, ValueError, yaml.YAMLError) as exc:
        fail(str(exc))
    if team is not None:
        teams = [t for t in teams if t.key == team]
        if not teams:
            fail(f"unknown team: {team}")
    if not teams:
        fail("no team configured: add a team with em-setup first")
    if len(teams) > 1:
        fail("several teams configured; pass --team " + " | ".join(t.key for t in teams))
    return teams[0]


def team_contexts(config: Path, data: Path, now: datetime, team: str | None):
    """(store, [(team, context)]) for the selected teams."""
    _, catalogue, _ = load_config(config, data)
    store = JsonlStore(data)
    freshness = data_as_of(last_success(store))
    holidays = load_holidays(config, data)
    hours = load_after_hours(config)
    return store, [(t, build_context(store, t, catalogue, now, freshness, holidays, hours))
                   for _, t in team_files(config, data, team)]
