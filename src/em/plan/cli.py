"""`em plan` commands: planning settings (data repo only)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Annotated, Optional
from zoneinfo import ZoneInfo

import typer
import yaml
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
from em.compute import build_context
from em.health.config import load_after_hours
from em.pipeline import data_as_of, load_config, load_holidays
from em.plan.capacity_cli import NowOpt, TeamOpt, _now, _team
from em.plan.forecasts import ProjectForecast, by_date_sim, forecast_json, forecast_project
from em.plan.page import build_planning_model, render_planning_html, render_planning_json
from em.plan.sim import cut_chance
from em.plan.sprint import plan_sprint, sprint_json
from em.plan.timeoff import active_time_off, unreadable_text
from em.plan.track import plan_report, project_flags, record_snapshots, update_due
from em.runlog import last_success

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
    except (OSError, ValueError, yaml.YAMLError) as exc:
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


@plan_app.command("sprint")
def plan_sprint_cmd(
    out_days: Annotated[float, typer.Option("--out-days", help="Extra person-days out this sprint.")] = 0.0,
    candidates: Annotated[Optional[str], typer.Option("--candidates", help="Comma-separated issue keys.")] = None,
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """Recommend next sprint's commitment: a range (P85 to P50 amount), adjusted for time off."""
    team_cfg = _team(config, data, team)
    try:
        _, catalogue, _ = load_config(config, data)
        store = JsonlStore(data)
        ctx = build_context(store, team_cfg, catalogue, _now(now), data_as_of(last_success(store)),
                            load_holidays(config, data), load_after_hours(config))
        keys = [k.strip() for k in candidates.split(",") if k.strip()] if candidates is not None else None
        plan = plan_sprint(ctx, store, load_holidays(config, data), active_time_off(store), out_days, keys)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))
    if json_out:
        typer.echo(json.dumps(sprint_json(plan), sort_keys=True, indent=2, ensure_ascii=False))
        return
    label = f"cycle {plan.cycle_number}" if plan.cycle_number is not None else f"{plan.weeks} weeks"
    typer.echo(f"sprint {plan.start}..{plan.end} ({label}, {plan.unit}: {plan.unit_reason})")
    typer.echo(f"commit {plan.low:g} to {plan.high:g} {plan.unit} (P85 to P50); pulled in {plan.pulled_in:g}: {plan.status}")
    typer.echo(f"capacity {plan.capacity.person_days:g} person-days, ratio {plan.ratio:.2f}")
    cap = plan.capacity
    if cap.no_data:
        typer.echo("time off: no data")
    else:
        srcs = ", ".join(f"{k} {v}" for k, v in cap.sources.items()) or "none in range"
        typer.echo(f"time off: {srcs} ({cap.people_out} out)")
    if plan.calendar_unreadable:
        typer.echo(unreadable_text(plan.calendar_unreadable))
    if plan.adjusted_since:
        typer.echo(f"history not adjusted for time off before {plan.adjusted_since}")
    for c in plan.candidates:
        typer.echo(f"  {c.key} {c.title} ({c.size:g})")


# ------------------------------------------------------------------ project forecasts


def _growth_mult(raw: str) -> float:
    if raw == "learned":
        return 1.0
    if raw == "none":
        return 0.0
    try:
        mult = float(raw)
    except ValueError:
        _fail("--growth must be learned, none or a number")
    if mult < 0:
        _fail("--growth must not be negative")
    return mult


def _date_opt(raw: str | None, name: str) -> date | None:
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        _fail(f"{name} must be a date (YYYY-MM-DD)")


def _forecast(project: str, team: str | None, config: Path, data: Path, now: str | None,
              growth_mult: float = 1.0, out_days: float = 0.0, target: date | None = None
              ) -> ProjectForecast:
    """Forecast a tracked project, loading context, holidays and team as `em plan sprint` does."""
    cfg = _load(config, data)
    tracked = {p.linear_project_id: p for p in cfg.projects}
    try:
        pid = resolve_project(_projects(data), project).id
    except ValueError as exc:
        if project not in tracked:  # a tracked project gone from Linear still forecasts (with a note)
            _fail(str(exc))
        pid = project
    if pid not in tracked:
        _fail(f"project {project!r} is not tracked; run em plan track first")
    team_cfg = _team(config, data, team)
    try:
        _, catalogue, _ = load_config(config, data)
        store = JsonlStore(data)
        holidays = load_holidays(config, data)
        ctx = build_context(store, team_cfg, catalogue, _now(now), data_as_of(last_success(store)),
                            holidays, load_after_hours(config))
        return forecast_project(ctx, store, cfg, tracked[pid], holidays, active_time_off(store),
                                growth_mult, out_days, target)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{x:.0%}"


def _echo_forecast(fc: ProjectForecast) -> None:
    typer.echo(f"{fc.name or fc.project_id} ({fc.kind}, {fc.unit}: {fc.unit_reason or '-'})")
    if fc.found:
        p50, p85, p95 = (_iso(d) or "beyond 2 years" for d in fc.finish)
        typer.echo(f"finish P50 {p50}, P85 {p85}, P95 {p95}")
        typer.echo(f"remaining {fc.remaining:g} {fc.unit}, expected still to be found {fc.added_expected:.1f}")
        typer.echo(f"basis: done {fc.basis.done}, growth {fc.basis.growth}")
        typer.echo(f"target {_iso(fc.target) or '-'}: chance {_pct(fc.chance)}")
    if fc.mvp is not None and fc.mvp.found:
        typer.echo(f"MVP {fc.mvp.name}: {fc.mvp.remaining:g} {fc.unit} remaining, chance {_pct(fc.mvp.chance)}")
    for note in fc.notes:
        typer.echo(f"note: {note}")


@plan_app.command("project")
def plan_project_cmd(
    project: Annotated[str, typer.Argument(help="Linear project id or exact name (tracked).")],
    growth: Annotated[str, typer.Option("--growth", help="learned | none | a multiplier.")] = "learned",
    out_days: Annotated[float, typer.Option("--out-days", help="Extra person-days out before the target.")] = 0.0,
    target: Annotated[Optional[str], typer.Option("--target", help="Target date override (YYYY-MM-DD).")] = None,
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """When will the project be done? P50/P85/P95 finish and the chance by the target, with scope growth."""
    fc = _forecast(project, team, config, data, now, _growth_mult(growth), out_days, _date_opt(target, "--target"))
    if json_out:
        typer.echo(json.dumps(forecast_json(fc), sort_keys=True, indent=2, ensure_ascii=False))
        return
    _echo_forecast(fc)


@plan_app.command("by-date")
def plan_by_date_cmd(
    project: Annotated[str, typer.Argument(help="Linear project id or exact name (tracked).")],
    on: Annotated[str, typer.Option("--date", help="The date (YYYY-MM-DD).")],
    cut: Annotated[Optional[int], typer.Option("--cut", help="Chance that the top N issues are all done.")] = None,
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """What fits by the date? Each ranked issue's chance and band; optionally a cut's chance."""
    if cut is not None and cut < 0:
        _fail("--cut must not be negative")
    fc = _forecast(project, team, config, data, now, target=_date_opt(on, "--date"))
    cut_value = None
    if cut is not None:
        sim = by_date_sim(fc)
        cut_value = cut_chance(sim, fc.inputs["sizes"], min(cut, len(fc.inputs["sizes"]))) if sim else None
    if json_out:
        out = forecast_json(fc)
        if cut is not None:
            out["cut"], out["cut_chance"] = cut, cut_value
        typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False))
        return
    _echo_forecast(fc)
    for r, c, b in fc.ranked:
        typer.echo(f"  {r.key} {r.title} ({r.size:g}){' [MVP]' if r.mvp else ''}: {c:.0%} {b}")
    if cut is not None:
        typer.echo(f"top {cut}: chance {_pct(cut_value)}")


# ------------------------------------------------------------------ tracking, flags and report


def _context(config: Path, data: Path, team: str | None, now: str | None):
    """(planning config, store, context, holidays), loaded as `em plan sprint` does."""
    cfg = _load(config, data)
    team_cfg = _team(config, data, team)
    try:
        _, catalogue, _ = load_config(config, data)
        store = JsonlStore(data)
        holidays = load_holidays(config, data)
        ctx = build_context(store, team_cfg, catalogue, _now(now), data_as_of(last_success(store)),
                            holidays, load_after_hours(config))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))
    return cfg, store, ctx, holidays


@plan_app.command("snapshot")
def plan_snapshot_cmd(team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                      now: NowOpt = None) -> None:
    """Record today's forecast snapshot per tracked project, the at-risk count and the backtests (idempotent)."""
    cfg, store, ctx, holidays = _context(config, data, team, now)
    try:
        changed = record_snapshots(store, ctx, cfg, holidays, active_time_off(store))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))
    typer.echo(f"{len(cfg.projects)} projects tracked, {changed} rows changed")


@plan_app.command("flags")
def plan_flags_cmd(team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                   json_out: JsonOpt = False, now: NowOpt = None) -> None:
    """Early-warning flags and status per tracked project, from the stored snapshots."""
    cfg, store, ctx, holidays = _context(config, data, team, now)
    try:
        projects = project_flags(store, ctx, cfg, holidays)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))
    if json_out:
        typer.echo(json.dumps({"projects": projects}, sort_keys=True, indent=2, ensure_ascii=False))
        return
    if not projects:
        typer.echo("projects: (none tracked)")
    for p in projects:
        typer.echo(f"{p['name'] or p['project_id']} ({p['status']}, snapshot {p['snapshot_day'] or 'none'})")
        for f in p["flags"]:
            typer.echo(f"  {f['kind']}: {f['text']}")
        if not p["flags"]:
            typer.echo("  no flags")


@plan_app.command("report")
def plan_report_cmd(team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                    json_out: JsonOpt = False, now: NowOpt = None) -> None:
    """Facts for the weekly stakeholder update: status, range or MVP, changes, flags and the sprint."""
    cfg, store, ctx, holidays = _context(config, data, team, now)
    try:
        today = ctx.now.astimezone(ZoneInfo(ctx.team.timezone)).date()
        out = plan_report(store, ctx, cfg, today, holidays, active_time_off(store))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))
    if json_out:
        typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False))
        return
    typer.echo(f"data as of {out['data_as_of'] or '-'}")
    for p in out["projects"]:
        typer.echo(f"{p['name'] or p['project_id']} ({p['kind']}): {p['status']}, target {p['target'] or '-'}")
        f = p["finish"]
        typer.echo(f"  finish P50 {f['p50'] or '-'}, P85 {f['p85'] or '-'}, P95 {f['p95'] or '-'}")
        if p["mvp"] is not None:
            typer.echo(f"  MVP {p['mvp']['name'] or '-'}: chance {_pct(p['mvp']['chance'])}, "
                       f"{len(p['mvp']['will'])} MVP issues will make it, {len(p['mvp']['at_risk'])} at risk")
        c = p["changes"]
        if c is None:
            typer.echo(f"  {p['changes_note']}")
        else:
            typer.echo(f"  since {c['since']}: chance {_pct(c['chance_then'])} -> {_pct(c['chance_now'])}, "
                       f"remaining {c['remaining_then']:g} -> {c['remaining_now']:g}, added {c['scope_added']:g}")
        for fl in p["flags"]:
            typer.echo(f"  flag: {fl['text']}")
    s = out["sprint"]
    typer.echo(f"sprint {s['start']}..{s['end']}: commit {s['low']:g} to {s['high']:g} {s['unit']}, {s['status']}")
    if s["calendars_not_read"]:
        typer.echo(f"  {unreadable_text(s['calendars_not_read'])}")


@plan_app.command("update-due")
def plan_update_due_cmd(team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                        json_out: JsonOpt = False, now: NowOpt = None) -> None:
    """Is the weekly stakeholder update due today (team-local)? Also the ISO week id for replacing drafts."""
    cfg = _load(config, data)
    team_cfg = _team(config, data, team)
    try:
        today = _now(now).astimezone(ZoneInfo(team_cfg.timezone)).date()
        out = update_due(today, cfg.update.weekday, load_holidays(config, data))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))
    if json_out:
        typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False))
        return
    typer.echo(f"update {'due' if out['due'] else 'not due'} today ({out['weekday']}, week {out['week']})")


# ------------------------------------------------------------------ the planning page


@plan_app.command("build")
def plan_build_cmd(
    out: Annotated[Optional[Path], typer.Option("--out", help="Write the HTML page here.")] = None,
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """Build the self-contained planning page (with --json: print the model, write no file)."""
    if out is None and not json_out:
        _fail("pass --out FILE (or --json)")
    team_cfg = _team(config, data, team)
    _load(config, data)  # a broken planning.yaml fails here with a clear message
    try:
        model = build_planning_model(JsonlStore(data), config, data, team_cfg, _now(now))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))
    if json_out:
        typer.echo(render_planning_json(model), nl=False)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_planning_html(model), encoding="utf-8")
    typer.echo(f"wrote {out}")
