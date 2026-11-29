"""`em dashboard` commands: the team-health page and its settings."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Annotated, Optional

import typer
import yaml
from pydantic import TypeAdapter, ValidationError

from em.ceremonies.capture import CaptureError
from em.ceremonies.config import ceremonies_path, load_ceremonies
from em.ceremonies.items import ActionItem
from em.cliutil import (
    AllTeamsOpt,
    ConfigOpt,
    DataOpt,
    JsonOpt,
    NowOpt,
    emit,
    fail,
    now_or,
    one_team,
    team_files,
)
from em.compute import write_snapshots
from em.config import load_catalogue
from em.pipeline import load_holidays
from em.store.jsonl import JsonlStore

dashboard_app = typer.Typer(help="Team-health dashboard.", no_args_is_help=True)


@dashboard_app.command("set-url")
def dashboard_set_url(url: str, config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Record the published artifact URL (data repo only)."""
    from em.health.config import load_dashboard, save_dashboard, writable_dashboard_path
    try:
        cfg = load_dashboard(config, data)
    except (OSError, ValueError) as exc:
        fail(str(exc))
    save_dashboard(cfg.model_copy(update={"artifact_url": url}), writable_dashboard_path(data))
    typer.echo(f"artifact_url: {url}")


@dashboard_app.command("set-republish")
def dashboard_set_republish(mode: Annotated[str, typer.Argument(help="auto | manual")],
                            config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Record whether the sync schedule republishes the page (auto) or Bryan does (manual)."""
    from em.health.config import load_dashboard, save_dashboard, writable_dashboard_path
    if mode not in ("auto", "manual"):
        fail("mode must be auto or manual")
    try:
        cfg = load_dashboard(config, data)
    except (OSError, ValueError) as exc:
        fail(str(exc))
    save_dashboard(cfg.model_copy(update={"republish": mode}), writable_dashboard_path(data))
    typer.echo(f"republish: {mode}")


@dashboard_app.command("show-config")
def dashboard_show_config(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                          json_out: JsonOpt = False) -> None:
    """Show the health config and the dashboard settings."""
    from em.health.config import load_dashboard, load_health
    try:
        health = load_health(Path(config) / "health.yaml", load_catalogue(Path(config) / "metrics.yaml"))
        dash = load_dashboard(config, data)
    except (OSError, ValueError) as exc:
        fail(str(exc))
    out = {"health": health.model_dump(mode="json"), "dashboard": dash.model_dump(mode="json")}

    def human(o):
        typer.echo(f"artifact_url: {o['dashboard']['artifact_url'] or '(not set)'}")
        typer.echo(f"republish: {o['dashboard']['republish']}")
        for a in sorted(o["health"]["areas"], key=lambda a: a["order"]):
            typer.echo(f"{a['order']}. {a['name']} (weight {a['weight']}): {', '.join(m['id'] for m in a['metrics'])}")
        typer.echo(f"health-check topics: {', '.join(o['health']['health_check_topics'])}")

    emit(out, json_out, human)


@dashboard_app.command("build")
def dashboard_build(
    out: Annotated[Optional[Path], typer.Option("--out", help="Write the HTML page here.")] = None,
    team: AllTeamsOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """Build the self-contained team-health page (with --json: print the model, write no file)."""
    from em.health.config import load_health
    from em.health.page import build_model, render_html, render_json
    if out is None and not json_out:
        fail("pass --out FILE (or --json)")
    teams = team_files(config, data, team)
    one_team(teams)
    try:
        catalogue = load_catalogue(Path(config) / "metrics.yaml")
        health = load_health(Path(config) / "health.yaml", catalogue)
    except (OSError, ValueError) as exc:
        fail(str(exc))
    from em.compare.report import learning_report
    store, holidays = JsonlStore(data), load_holidays(config, data)
    try:  # None unless cross-team comparison is enabled and approved
        learning = learning_report(store, data, config, teams[0][1], now_or(now), holidays)
    except Exception as exc:  # noqa: BLE001  any compare failure must not break the dashboard (C13, C-1)
        # Fixed text only: a config error message can quote a private label (it reaches unattended runs).
        typer.echo(f"warning: learning view skipped ({type(exc).__name__}); run `em compare status` to check",
                   err=True)
        learning = None
    model = build_model(store, teams[0][1], health, catalogue, now_or(now), holidays, learning=learning)
    if json_out:
        typer.echo(render_json(model), nl=False)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(model), encoding="utf-8")
    typer.echo(f"wrote {out}")


@dashboard_app.command("followthrough")
def dashboard_followthrough(
    items: Annotated[Path, typer.Option("--items", help="JSON array of action items.")],
    tickets: Annotated[Path, typer.Option("--tickets", help="JSON array of retro tickets.")],
    today: Annotated[str, typer.Option("--today", help="Local date, YYYY-MM-DD.")],
    team: AllTeamsOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    now: NowOpt = None,
) -> None:
    """Write the follow-through counts as point-in-time snapshots (idempotent)."""
    from em.health.followthrough import LinearTicket, followthrough_rows
    teams = team_files(config, data, team)
    one_team(teams)
    path = ceremonies_path(config, data)
    if not path.exists():
        fail(f"no ceremonies config at {path} (needed for holidays)")
    try:
        holidays = load_ceremonies(path).holidays
        day = date.fromisoformat(today)
        action_items = TypeAdapter(list[ActionItem]).validate_json(Path(items).read_text())
        linear = TypeAdapter(list[LinearTicket]).validate_json(Path(tickets).read_text())
    except (ValidationError, ValueError, OSError, yaml.YAMLError) as exc:
        fail(f"invalid input: {exc}")
    rows = followthrough_rows(action_items, linear, day, teams[0][1], holidays, now_or(now))
    typer.echo(f"{write_snapshots(JsonlStore(data), rows)} rows changed")


@dashboard_app.command("health-check")
def dashboard_health_check(
    file: Annotated[Path, typer.Option("--file", help="CaptureResult JSON from a retro.")],
    rated_on: Annotated[str, typer.Option("--rated-on", help="Retro date, YYYY-MM-DD.")],
    team: AllTeamsOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    now: NowOpt = None,
) -> None:
    """Validate the retro health check against the configured topics, then write its snapshots."""
    from em.ceremonies.capture import CaptureResult, validate_health_check
    from em.health.config import load_health
    from em.health.healthcheck import health_check_rows
    teams = team_files(config, data, team)
    one_team(teams)
    path = ceremonies_path(config, data)
    if not path.exists():
        fail(f"no ceremonies config at {path}")
    try:
        health = load_health(Path(config) / "health.yaml", load_catalogue(Path(config) / "metrics.yaml"))
        result = CaptureResult.model_validate_json(Path(file).read_text())
        if not result.health_check:
            fail("health check rejected: no health_check entries in the file")
        validate_health_check(result, load_ceremonies(path).evidence_max_chars, health.health_check_topics)
        rows = health_check_rows(result, date.fromisoformat(rated_on), teams[0][1], health, now_or(now))
    except CaptureError as exc:
        fail(f"health check rejected: {exc}")
    except (ValidationError, ValueError, OSError, yaml.YAMLError) as exc:
        fail(f"invalid input: {exc}")
    typer.echo(f"{write_snapshots(JsonlStore(data), rows)} rows changed")
