"""`em capacity` commands: time off and team capacity. Output carries no person names except `pto list`."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Annotated, Optional

import typer
from pydantic import TypeAdapter, ValidationError

from em.cliutil import ConfigOpt, DataOpt, JsonOpt, NowOpt, TeamOpt, fail, now_or, pick_team
from em.workweek import load_holidays
from em.plan.capacity import person_days
from em.plan.timeoff import (
    TimeOffEntry,
    active_time_off,
    add_time_off,
    calendar_unreadable,
    import_time_off,
    remove_time_off,
    unreadable_text,
)
from em.store.jsonl import JsonlStore

capacity_app = typer.Typer(help="Team capacity and time off.", no_args_is_help=True)
pto_app = typer.Typer(help="Per-person time off (private data store).", no_args_is_help=True)
capacity_app.add_typer(pto_app, name="pto")


def _date(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        fail(f"invalid date: {raw!r} (expected YYYY-MM-DD)")


def _echo_json(obj) -> None:
    typer.echo(json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, default=str))


@pto_app.command("add")
def pto_add(
    person: Annotated[str, typer.Argument(help="Person id from the team config.")],
    span: Annotated[str, typer.Argument(help="START..END (inclusive), or one date.")],
    half: Annotated[bool, typer.Option("--half", help="Half day.")] = False,
    note: Annotated[str, typer.Option("--note", help="Free-text note.")] = "",
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    now: NowOpt = None,
) -> None:
    """Record time off for one person."""
    start_s, _, end_s = span.partition("..")
    start = _date(start_s)
    end = _date(end_s) if end_s else start
    cfg = pick_team(config, data, team)
    try:
        rec = add_time_off(JsonlStore(data), cfg, person, start, end, half, now_or(now), note)
    except ValueError as exc:
        fail(str(exc))
    typer.echo(f"added: {rec.id}")


@pto_app.command("remove")
def pto_remove(id: Annotated[str, typer.Argument(help="Record id, as shown by `pto list`.")],
               data: DataOpt = Path("data"), now: NowOpt = None) -> None:
    """Remove a time-off record (kept as a tombstone)."""
    if not remove_time_off(JsonlStore(data), id, now_or(now)):
        fail(f"no active time-off record {id!r}")
    typer.echo(f"removed: {id}")


@pto_app.command("list")
def pto_list(data: DataOpt = Path("data"), json_out: JsonOpt = False) -> None:
    """List active time-off records (local use only: shows person ids)."""
    recs = sorted(active_time_off(JsonlStore(data)), key=lambda r: (r.start, r.person, r.id))
    if json_out:
        _echo_json([r.model_dump(mode="json") for r in recs])
        return
    for r in recs:
        typer.echo(f"{r.id}  {r.person}  {r.start}..{r.end}{' half' if r.half_day else ''}  "
                   f"[{r.source}]{'  ' + r.note if r.note else ''}")
    if not recs:
        typer.echo("(no time off recorded)")


@pto_app.command("import")
def pto_import(
    file: Annotated[Path, typer.Option("--file", help="JSON array of {person, start, end, half_day}.")],
    source: Annotated[str, typer.Option("--source", help="calendar | hr")],
    from_: Annotated[str, typer.Option("--from", help="Window start, YYYY-MM-DD.")],
    to: Annotated[str, typer.Option("--to", help="Window end, YYYY-MM-DD.")],
    people: Annotated[Optional[str], typer.Option(
        "--people", help="Comma-separated team-config ids whose calendars were read (required for calendar).")] = None,
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    now: NowOpt = None,
) -> None:
    """Sync calendar or HR time off for a window (never touches manual records). Only the
    `--people` given have their records replaced; the others' are kept."""
    if source not in ("calendar", "hr"):
        fail("source must be calendar or hr")
    if source == "calendar" and people is None:
        fail("--source calendar needs --people: the ids of the members whose calendars were read")
    read = [p.strip() for p in people.split(",") if p.strip()] if people is not None else None
    window = (_date(from_), _date(to))
    cfg = pick_team(config, data, team)
    store = JsonlStore(data)
    try:
        entries = TypeAdapter(list[TimeOffEntry]).validate_json(Path(file).read_text(encoding="utf-8"))
        changed = import_time_off(store, cfg, entries, source, window, now_or(now), read)  # type: ignore[arg-type]
    except (ValidationError, ValueError, OSError) as exc:
        fail(f"invalid input: {exc}")
    typer.echo(f"{changed} records changed")
    if source == "calendar" and (n := calendar_unreadable(store)):
        typer.echo(unreadable_text(n))


@capacity_app.command("show")
def capacity_show(
    from_: Annotated[str, typer.Option("--from", help="Range start, YYYY-MM-DD.")],
    to: Annotated[str, typer.Option("--to", help="Range end (exclusive), YYYY-MM-DD.")],
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False,
) -> None:
    """Show person-days, people out and sources for [from, to). Names never appear."""
    start, end = _date(from_), _date(to)
    cfg = pick_team(config, data, team)
    try:
        holidays = load_holidays(config, data)
    except Exception as exc:  # fail rather than silently planning with no holidays
        fail(f"cannot load holidays: {exc}")
    store = JsonlStore(data)
    cap = person_days(cfg, start, end, holidays, active_time_off(store))
    out = {"from": start.isoformat(), "to": end.isoformat(), "person_days": round(cap.person_days, 2),
           "people_out": cap.people_out, "sources": cap.sources, "no_data": cap.no_data,
           "calendars_not_read": calendar_unreadable(store)}
    if json_out:
        _echo_json(out)
        return
    typer.echo(f"person-days: {out['person_days']}")
    typer.echo(f"people out: {cap.people_out}")
    for s, n in cap.sources.items():
        typer.echo(f"  {s}: {n}")
    if cap.no_data:
        typer.echo("no time off recorded: capacity assumes everyone is available")
    if out["calendars_not_read"]:
        typer.echo(unreadable_text(out["calendars_not_read"]))
