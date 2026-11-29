"""`em forecast`, `em ramp` and `em baseline` commands."""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import typer

from em.cliutil import (
    AllTeamsOpt,
    ConfigOpt,
    DataOpt,
    JsonOpt,
    NowOpt,
    emit,
    fail,
    now_or,
    team_contexts,
    team_files,
)
from em.compute import ISSUE_AREAS
from em.config import ProcessChange, load_catalogue, save_team
from em.metrics.forecast import forecast_how_many, forecast_when
from em.periods import week_id
from em.store.jsonl import JsonlStore
from em.team import fit_ramp_curve

forecast_app = typer.Typer(help="Monte Carlo forecasts from weekly throughput.", no_args_is_help=True)
ramp_app = typer.Typer(help="Ramp-up curve.", no_args_is_help=True)
baseline_app = typer.Typer(help="XmR baselines.", no_args_is_help=True)


# ----------------------------------------------------------------- forecast


def _forecast(config, data, now, team, unit, json_out, fn) -> None:
    if unit not in ("items", "points"):
        fail("--unit must be items or points")
    _, ctxs = team_contexts(config, data, now_or(now), team)
    out = {}
    for t, ctx in ctxs:
        try:
            f = fn(ctx)
        except ValueError as e:
            fail(f"{t.key}: cannot forecast ({e})")
        out[t.key] = {"p50": f.p50, "p85": f.p85, "p95": f.p95, "unit": unit}

    def human(o):
        for key, f in o.items():
            typer.echo(f"{key} ({f['unit']}): P50 {f['p50']:g}  P85 {f['p85']:g}  P95 {f['p95']:g}")

    emit(out, json_out, human)


@forecast_app.command("how-many")
def how_many_cmd(
    weeks: Annotated[int, typer.Option("--weeks", help="Horizon in weeks.")],
    unit: Annotated[str, typer.Option("--unit", help="items or points.")],
    team: AllTeamsOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """How much will be done in N weeks (P85 = reached in 85% of trials)."""
    _forecast(config, data, now, team, unit, json_out, lambda ctx: forecast_how_many(ctx, unit, weeks))


@forecast_app.command("when")
def when_cmd(
    target: Annotated[float, typer.Option("--target", help="Amount of work to finish.")],
    unit: Annotated[str, typer.Option("--unit", help="items or points.")],
    team: AllTeamsOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """How many weeks until TARGET is done."""
    _forecast(config, data, now, team, unit, json_out, lambda ctx: forecast_when(ctx, unit, target))


# --------------------------------------------------------------------- ramp


@ramp_app.command("fit")
def ramp_fit(
    team: AllTeamsOpt = None,
    write: Annotated[bool, typer.Option("--write", help="Write ramp.fitted and curve: fitted to the team YAML.")] = False,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False,
    now: NowOpt = None,
) -> None:
    """Fit the ramp-up curve from joiners' completions (needs >= 4 joiners with 6 months of data)."""
    store, ctxs = team_contexts(config, data, now_or(now), team)
    paths = {t.key: p for p, t in team_files(config, data, team)}
    out: dict = {}
    for t, ctx in ctxs:
        by_linear = {p.linear_id: p.id for p in t.people if p.linear_id}
        zone = ZoneInfo(t.timezone)
        completions = [
            (by_linear[tl.assignee_id], tl.done_at.astimezone(zone).date())
            for tl in ctx.timelines.values()
            if tl.done_at is not None and not tl.canceled and tl.assignee_id in by_linear
        ]
        curve = fit_ramp_curve(t, completions)
        out[t.key] = {"fitted": curve, "written": False}
        if curve is not None and write:
            t.ramp.fitted = curve
            t.ramp.curve = "fitted"
            save_team(t, paths[t.key])
            out[t.key]["written"] = True

    def human(o):
        for key, r in o.items():
            if r["fitted"] is None:
                typer.echo(f"{key}: not enough joiners to fit a curve")
            else:
                typer.echo(f"{key}: {', '.join(f'{x:.2f}' for x in r['fitted'])}"
                           + (" (written)" if r["written"] else " (not written; use --write)"))

    emit(out, json_out, human)


# ----------------------------------------------------------------- baseline


@baseline_app.command("reset")
def baseline_reset(
    metric: Annotated[str, typer.Option("--metric", help="Metric id, or all.")],
    from_: Annotated[str, typer.Option("--from", help="First date of the new regime (YYYY-MM-DD).")],
    note: Annotated[str, typer.Option("--note", help="Why the process changed.")],
    team: AllTeamsOpt = None,
    series_start: Annotated[bool, typer.Option(
        "--series-start",
        help="Also move the persisted series start of all areas of the team to the ISO week of "
             "--from, so no rows are emitted before it (Ruling R7); cycles ending after the start "
             "week count.")] = False,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
) -> None:
    """Record a process change so XmR limits restart at --from."""
    try:
        day = date.fromisoformat(from_)
    except ValueError:
        fail(f"--from must be YYYY-MM-DD, got {from_}")
    if metric != "all":
        catalogue = load_catalogue(config / "metrics.yaml")
        try:
            catalogue.get(metric)
        except KeyError:
            fail(f"unknown metric: {metric}")
    store = JsonlStore(data)
    for path, t in team_files(config, data, team):
        t.process_changes.append(ProcessChange(date=day, note=note, metrics="all" if metric == "all" else [metric]))
        save_team(t, path)
        if series_start:
            wk = week_id(datetime.combine(day, time(12), tzinfo=ZoneInfo(t.timezone)), t.timezone)
            state = store.read_state("series_start")
            state[t.key] = {**state.get(t.key, {}), **dict.fromkeys((*ISSUE_AREAS, "pr"), wk)}
            store.write_state("series_start", state)
        typer.echo(f"{t.key}: process change recorded at {day}" + (f", series start {wk}" if series_start else ""))
