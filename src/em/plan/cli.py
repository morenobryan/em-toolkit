"""`em plan` commands: planning settings (data repo only)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Annotated, Optional

import typer
from pydantic import ValidationError

from em.model import Project, ProjectMilestone
from em.plan.config import (
    PlanningConfig,
    TrackedProject,
    load_planning,
    resolve_milestone,
    resolve_project,
    save_planning,
    writable_planning_path,
)
from em.store.jsonl import JsonlStore

plan_app = typer.Typer(help="Sprint and project planning.", no_args_is_help=True)

ConfigOpt = Annotated[Path, typer.Option("--config", help="Config directory.")]
DataOpt = Annotated[Path, typer.Option("--data", help="Data directory.")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Machine-readable output (sorted keys).")]


def _fail(msg: str, code: int = 1):
    typer.echo(f"error: {msg}", err=True)
    raise typer.Exit(code)


def _load(config: Path, data: Path) -> PlanningConfig:
    try:
        return load_planning(config, data)
    except (OSError, ValueError) as exc:
        _fail(str(exc))


def _save(cfg: PlanningConfig, updates: dict, data: Path) -> PlanningConfig:
    """Merge updates into the loaded config, validate, then write; a failure leaves the file untouched."""
    try:
        new = PlanningConfig.model_validate({**cfg.model_dump(mode="json"), **updates})
        save_planning(new, writable_planning_path(data))
    except (OSError, ValueError) as exc:  # pydantic's ValidationError is a ValueError
        _fail(str(exc))
    return new


# Linear projects carry no team link in the store, so every synced project is a candidate.
def _projects(data: Path) -> list[Project]:
    return JsonlStore(data).load(Project)


def _dump(projects: list[TrackedProject]) -> list[dict]:
    return [p.model_dump(mode="json") for p in projects]


@plan_app.command("track")
def plan_track(
    project: Annotated[str, typer.Argument(help="Linear project id or exact name.")],
    kind: Annotated[str, typer.Option("--kind", help="fixed_scope | fixed_date")],
    target: Annotated[Optional[str], typer.Option("--target", help="Target date (YYYY-MM-DD).")] = None,
    mvp_milestone: Annotated[Optional[str], typer.Option("--mvp-milestone", help="Milestone id or name.")] = None,
    share: Annotated[Optional[float], typer.Option("--share", help="Team share of the project, (0, 1].")] = None,
    unit: Annotated[str, typer.Option("--unit", help="auto | items | points")] = "auto",
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
) -> None:
    """Track a Linear project for planning; replaces any existing entry for it."""
    cfg = _load(config, data)
    try:
        proj = resolve_project(_projects(data), project)
        milestone = None
        if mvp_milestone is not None:
            milestone = resolve_milestone(JsonlStore(data).load(ProjectMilestone), proj.id, mvp_milestone)
        entry = TrackedProject.model_validate({
            "linear_project_id": proj.id, "kind": kind,
            "target": date.fromisoformat(target) if target else None,
            "mvp_milestone": milestone.id if milestone else None,
            "share": share, "unit": unit})
    except (ValueError, ValidationError) as exc:
        _fail(str(exc))
    kept = [p for p in cfg.projects if p.linear_project_id != proj.id]
    _save(cfg, {"projects": _dump(kept + [entry])}, data)
    typer.echo(f"tracking: {proj.name} ({proj.id}) as {kind}")


@plan_app.command("untrack")
def plan_untrack(project: Annotated[str, typer.Argument(help="Linear project id or exact name.")],
                 config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Stop tracking a project."""
    cfg = _load(config, data)
    try:
        pid = resolve_project(_projects(data), project).id
    except ValueError:
        pid = project  # a project gone from Linear can still be untracked by id
    if pid not in {p.linear_project_id for p in cfg.projects}:
        _fail(f"project {project!r} is not tracked")
    _save(cfg, {"projects": _dump([p for p in cfg.projects if p.linear_project_id != pid])}, data)
    typer.echo(f"untracked: {pid}")


@plan_app.command("set-update")
def plan_set_update(
    channel: Annotated[Optional[str], typer.Option("--channel", help="slack | notion")] = None,
    slack_channel: Annotated[Optional[str], typer.Option("--slack-channel", help="Slack channel id.")] = None,
    notion_page: Annotated[Optional[str], typer.Option("--notion-page", help="Notion page id.")] = None,
    weekday: Annotated[Optional[str], typer.Option("--weekday", help="mon..fri")] = None,
    expiry: Annotated[Optional[int], typer.Option("--expiry", help="Draft expiry in working days.")] = None,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
) -> None:
    """Set the stakeholder-update settings (only the given options change)."""
    cfg = _load(config, data)
    changes = {k: v for k, v in {
        "channel": channel, "slack_channel_id": slack_channel, "notion_page_id": notion_page,
        "weekday": weekday, "draft_expiry_working_days": expiry}.items() if v is not None}
    new = _save(cfg, {"update": {**cfg.update.model_dump(mode="json"), **changes}}, data)
    for k, v in new.update.model_dump(mode="json").items():
        typer.echo(f"update.{k}: {v}")


@plan_app.command("set-url")
def plan_set_url(url: str, config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Record the published artifact URL (data repo only)."""
    _save(_load(config, data), {"artifact_url": url}, data)
    typer.echo(f"artifact_url: {url}")


@plan_app.command("set-republish")
def plan_set_republish(mode: Annotated[str, typer.Argument(help="auto | manual")],
                       config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Record whether the sync schedule republishes the page (auto) or Bryan does (manual)."""
    if mode not in ("auto", "manual"):
        _fail("mode must be auto or manual")
    _save(_load(config, data), {"republish": mode}, data)
    typer.echo(f"republish: {mode}")


@plan_app.command("show-config")
def plan_show_config(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                     json_out: JsonOpt = False) -> None:
    """Show the planning settings."""
    out = _load(config, data).model_dump(mode="json")
    if json_out:
        typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False, default=str))
        return
    typer.echo(f"artifact_url: {out['artifact_url'] or '(not set)'}")
    typer.echo(f"republish: {out['republish']}")
    for k, v in out["flags"].items():
        typer.echo(f"flags.{k}: {v}")
    for k, v in out["update"].items():
        typer.echo(f"update.{k}: {v}")
    for p in out["projects"]:
        typer.echo(f"project {p['linear_project_id']}: {p['kind']} target={p['target'] or '-'} "
                   f"mvp={p['mvp_milestone'] or '-'} share={p['share'] if p['share'] is not None else '-'} "
                   f"unit={p['unit']}")
    if not out["projects"]:
        typer.echo("projects: (none tracked)")
