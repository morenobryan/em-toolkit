"""Option aliases and helpers shared by the `em` command modules (`em.cli`, `em.plan`, `em.people`, `em.compare`)."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Callable, Optional

import typer
import yaml

from em.compute import build_context
from em.config import TeamConfig, load_team
from em.pipeline import data_as_of, load_config, select_team, teams_dir
from em.runlog import last_success
from em.sources.github import GitHubClient
from em.sources.linear import LinearClient
from em.store.jsonl import JsonlStore
from em.workweek import load_after_hours, load_holidays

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
        return select_team(config, data, team)
    except (OSError, ValueError, yaml.YAMLError) as exc:  # TeamSelectionError is a ValueError
        fail(str(exc))


def team_contexts(config: Path, data: Path, now: datetime, team: str | None):
    """(store, [(team, context)]) for the selected teams."""
    _, catalogue, _ = load_config(config, data)
    store = JsonlStore(data)
    freshness = data_as_of(last_success(store))
    holidays = load_holidays(config, data)
    hours = load_after_hours(config)
    return store, [(t, build_context(store, t, catalogue, now, freshness, holidays, hours))
                   for _, t in team_files(config, data, team)]


def add_publish_commands(app: typer.Typer, load: Callable[[Path, Path], Any],
                         save: Callable[[Any, dict, Path], Any], url_doc: str, republish_doc: str) -> None:
    """Register `set-url` and `set-republish` on `app` (the dashboard and plan pages).

    `load(config, data)` returns the feature's config, failing in the feature's own way.
    `save(cfg, updates, data)` writes `updates` (publish-settings keys only) into the data repo.
    `url_doc` and `republish_doc` are the commands' help text.
    """

    def set_url(url: Annotated[str, typer.Argument()],
                config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        save(load(config, data), {"artifact_url": url}, data)
        typer.echo(f"artifact_url: {url}")

    def set_republish(mode: Annotated[str, typer.Argument(help="auto | manual")],
                      config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        if mode not in ("auto", "manual"):
            fail("mode must be auto or manual")
        save(load(config, data), {"republish": mode}, data)
        typer.echo(f"republish: {mode}")

    set_url.__doc__ = url_doc
    set_republish.__doc__ = republish_doc
    app.command("set-url")(set_url)
    app.command("set-republish")(set_republish)
