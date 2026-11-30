"""`em ceremonies`, `em meetings` and `em nudges` commands."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated, Optional
from zoneinfo import ZoneInfo

import typer
import yaml
from pydantic import TypeAdapter, ValidationError

from em.ceremonies.capture import CaptureError, validate_capture_detail
from em.ceremonies.classify import classify
from em.ceremonies.config import (
    CAPABILITY_KEYS,
    CeremoniesConfig,
    ceremonies_path,
    load_ceremonies,
    load_effective,
    save_ceremonies,
    writable_ceremonies_path,
)
from em.ceremonies.events import CalendarEvent
from em.ceremonies.items import ActionItem
from em.ceremonies.nudges import select_nudges
from em.pipeline import team_files as _config_team_files
from em.workweek import DATA_CEREMONIES
from em.cliutil import AllTeamsOpt, ConfigOpt, DataOpt, JsonOpt, emit, fail, team_files

ceremonies_app = typer.Typer(help="Ceremonies (1:1s, retros, dailies).", no_args_is_help=True)
meetings_app = typer.Typer(help="Calendar meeting classification.", no_args_is_help=True)
nudges_app = typer.Typer(help="Action item nudge selection.", no_args_is_help=True)


@ceremonies_app.command("show")
def ceremonies_show(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                    as_json: JsonOpt = False) -> None:
    """Print the resolved ceremonies config."""
    import yaml
    path = ceremonies_path(config, data)
    if not path.exists():
        fail(f"no ceremonies config at {path}")
    cfg = load_ceremonies(path)
    emit(cfg.model_dump(mode="json"), as_json,
          lambda d: typer.echo(f"# read {path} ({'example fallback' if path.name == 'ceremonies.example.yaml' else 'data repo'})\n"
                               + yaml.safe_dump(d, sort_keys=False)))


@ceremonies_app.command("set-capability")
def ceremonies_set_capability(key: str, value: str, config: ConfigOpt = Path("config"),
                              data: DataOpt = Path("data")) -> None:
    """Record a connector capability: ok, missing or unknown."""
    if key not in CAPABILITY_KEYS:
        fail(f"unknown capability {key!r}; expected one of {', '.join(CAPABILITY_KEYS)}")
    if value not in ("ok", "missing", "unknown"):
        fail("value must be ok, missing or unknown")
    path = writable_ceremonies_path(config, data)
    cfg = load_ceremonies(path)
    cfg.capabilities[key] = value  # type: ignore[assignment]
    save_ceremonies(cfg, path)
    typer.echo(f"{key}: {value}")


def _edit_ceremonies(config: Path, data: Path, mutate) -> None:
    """Apply mutate(raw_dict) to the data-repo ceremonies.yaml; re-validate against the model before saving."""
    from pydantic import ValidationError as _VE
    path = writable_ceremonies_path(config, data)
    raw = load_ceremonies(path).model_dump(mode="json")
    try:
        if mutate(raw) is False:  # no-op: leave the file untouched
            return
        cfg = CeremoniesConfig.model_validate(raw)
    except (_VE, KeyError, ValueError) as exc:
        fail(f"rejected: {exc}")
    save_ceremonies(cfg, path)


_NOTION_KEYS = ("action_items", "private_notes", "one_on_one_pages", "growth_plans", "retro_summaries",
                "drafts", "captured_meetings", "briefs", "template_id")
_SETTABLE = ("bryan_email", "manager_email", "timezone", "team", "notes.default")


@ceremonies_app.command("set-notion")
def ceremonies_set_notion(key: str, value: str, config: ConfigOpt = Path("config"),
                          data: DataOpt = Path("data")) -> None:
    """Record a Notion database id (or the template id) in the data-repo config."""
    if key not in _NOTION_KEYS:
        fail(f"unknown notion key {key!r}; expected one of {', '.join(_NOTION_KEYS)}")
    _edit_ceremonies(config, data, lambda raw: raw["notion"].__setitem__(key, value))
    typer.echo(f"notion.{key}: {value}")


@ceremonies_app.command("set-parent")
def ceremonies_set_parent(person: str, page_id: str, config: ConfigOpt = Path("config"),
                          data: DataOpt = Path("data")) -> None:
    """Record the Notion parent page of a person's shared 1:1 pages."""
    _edit_ceremonies(config, data, lambda raw: raw["notion"]["person_parent_pages"].__setitem__(person, page_id))
    typer.echo(f"parent page for {person}: {page_id}")


@ceremonies_app.command("set-one-on-one-db")
def ceremonies_set_one_on_one_db(person: str, db_id: str, config: ConfigOpt = Path("config"),
                                 data: DataOpt = Path("data")) -> None:
    """Record a person's inline 1:1 Pages database (created inside their parent page)."""
    _edit_ceremonies(config, data,
                     lambda raw: raw["notion"]["person_one_on_one_dbs"].__setitem__(person, db_id))
    typer.echo(f"1:1 database for {person}: {db_id}")


@ceremonies_app.command("set")
def ceremonies_set(key: str, value: Annotated[Optional[str], typer.Argument()] = None,
                   unset: Annotated[bool, typer.Option("--unset", help="Clear an optional value.")] = False,
                   config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Set bryan_email, manager_email, timezone, team, notes.default, notes.by_type.<type> or notes.by_person.<id>.

    --unset clears manager_email or removes a notes.by_type / notes.by_person entry."""
    parts = key.split(".")
    ok = key in _SETTABLE or (len(parts) == 3 and parts[0] == "notes" and parts[1] in ("by_type", "by_person"))
    if not ok:
        fail(f"unknown key {key!r}; expected one of {', '.join(_SETTABLE)}, notes.by_type.<type>, notes.by_person.<id>")
    if unset == (value is not None):
        fail("give exactly one of VALUE or --unset")
    if unset and not (key == "manager_email" or len(parts) == 3):
        fail(f"{key} is required and cannot be unset")

    def mutate(raw):
        node = raw
        for p in parts[:-1]:
            nxt = node.get(p) if unset else node[p]
            if nxt is None:  # only reachable when unsetting: nothing to remove
                return False
            node = nxt
        if unset:
            if len(parts) == 3:
                if parts[-1] not in node:
                    return False
                node.pop(parts[-1])
            else:
                if node.get(parts[-1]) is None:
                    return False
                node[parts[-1]] = None
            return
        node[parts[-1]] = value
        if parts[:2] == ["notes", "by_type"] and parts[2] not in ("report_1on1", "manager_1on1", "retro", "daily"):
            raise ValueError(f"unknown meeting type {parts[2]!r}")
        if parts[:2] == ["notes", "by_type"] or parts[:2] == ["notes", "by_person"]:
            if value not in ("granola", "gemini", "manual"):
                raise ValueError("notes source must be granola, gemini or manual")

    _edit_ceremonies(config, data, mutate)
    typer.echo(f"{key}: {'(unset)' if unset else value}")


def _load_cer(config: Path, data: Path) -> CeremoniesConfig:
    """The ceremonies config for the date helpers. Without the data repo's own ceremonies.yaml the
    synthetic example is read, but its timezone is never used: the team config's timezone is, or
    the command fails."""
    path = ceremonies_path(config, data)
    if not path.exists():
        fail(f"no ceremonies config at {path}")
    cfg = load_effective(config, data)
    if path != Path(data) / DATA_CEREMONIES:
        try:
            zones = {t.timezone for _, t in _config_team_files(config, data)}
        except (OSError, ValueError, yaml.YAMLError) as exc:
            fail("no ceremonies config in the data repo and no usable team config to take the timezone from "
                 f"({exc}); run em-ceremonies-setup or add the team config")
        if not zones:
            fail("no ceremonies config in the data repo and no usable team config to take the timezone from "
                 "(no team configured); run em-ceremonies-setup or add the team config")
        if len(zones) > 1:
            fail("several teams with different timezones; run em-ceremonies-setup to set the ceremonies timezone")
        (tz,) = zones
        cfg = cfg.model_copy(update={"timezone": tz})
    return cfg


def _aware(text: str, tz: ZoneInfo, what: str) -> datetime:
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        fail(f"invalid {what} {text!r}; expected an ISO datetime")
    return dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)


@ceremonies_app.command("capture-window")
def ceremonies_capture_window(now: Annotated[str, typer.Option("--now", help="ISO datetime.")],
                              config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                              json_out: JsonOpt = False) -> None:
    """Start (00:00 local) of the previous working day before --now: fetch events ended since then."""
    from em.calendar import previous_working_day
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    day = previous_working_day(_aware(now, tz, "--now").date(), cfg.holidays)
    out = {"fetch_since": datetime.combine(day, time(0, 0), tzinfo=tz).isoformat()}
    emit(out, json_out, lambda o: typer.echo(o["fetch_since"]))


@ceremonies_app.command("notes-cutoff")
def ceremonies_notes_cutoff(ended: Annotated[str, typer.Option("--ended", help="ISO datetime the meeting ended.")],
                            config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                            json_out: JsonOpt = False) -> None:
    """first_try_at = ended + capture.first_try_minutes; cutoff = 07:00 local on the next working
    day after the meeting's local end date. Both in the team timezone."""
    from em.calendar import next_working_day as _nwd
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    end = _aware(ended, tz, "--ended")
    day = _nwd(end.date(), cfg.holidays)
    out = {"cutoff": datetime.combine(day, time(7, 0), tzinfo=tz).isoformat(),
           "first_try_at": (end + timedelta(minutes=cfg.capture.first_try_minutes)).isoformat()}
    emit(out, json_out, lambda o: typer.echo(f"first try {o['first_try_at']}, cutoff {o['cutoff']}"))


@ceremonies_app.command("previous-working-day")
def ceremonies_previous_working_day(date_: Annotated[str, typer.Option("--date", help="YYYY-MM-DD.")],
                                    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                                    json_out: JsonOpt = False) -> None:
    """The working day before --date (Monday -> Friday), skipping weekends and configured holidays."""
    from em.calendar import previous_working_day as _pwd
    cfg = _load_cer(config, data)
    try:
        d = date.fromisoformat(date_)
    except ValueError:
        fail(f"invalid --date {date_!r}; expected YYYY-MM-DD")
    emit({"date": _pwd(d, cfg.holidays).isoformat()}, json_out, lambda o: typer.echo(o["date"]))


@ceremonies_app.command("is-past")
def ceremonies_is_past(at: Annotated[str, typer.Option("--at", help="ISO datetime to check.")],
                       now: Annotated[str | None, typer.Option("--now", help="ISO datetime (default: now).")] = None,
                       config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                       json_out: JsonOpt = False) -> None:
    """Whether --at has been reached (now >= at). Naive datetimes are read in the team timezone."""
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    t = _aware(at, tz, "--at")
    n = _aware(now, tz, "--now") if now else datetime.now(tz)
    emit({"past": n >= t}, json_out, lambda o: typer.echo("past" if o["past"] else "not yet"))


@ceremonies_app.command("next-working-day")
def ceremonies_next_working_day(date_: Annotated[str, typer.Option("--date", help="YYYY-MM-DD.")],
                                config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                                json_out: JsonOpt = False) -> None:
    """The next working day after --date, skipping weekends and configured holidays."""
    from em.calendar import next_working_day as _nwd
    cfg = _load_cer(config, data)
    try:
        d = date.fromisoformat(date_)
    except ValueError:
        fail(f"invalid --date {date_!r}; expected YYYY-MM-DD")
    emit({"date": _nwd(d, cfg.holidays).isoformat()}, json_out, lambda o: typer.echo(o["date"]))


@ceremonies_app.command("working-days-between")
def ceremonies_working_days_between(from_: Annotated[str, typer.Option("--from", help="YYYY-MM-DD.")],
                                    to: Annotated[str, typer.Option("--to", help="YYYY-MM-DD.")],
                                    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                                    json_out: JsonOpt = False) -> None:
    """Working days after --from up to and including --to (0 if --to is not later); holidays skipped."""
    from em.calendar import working_days_overdue
    cfg = _load_cer(config, data)
    try:
        a, b = date.fromisoformat(from_), date.fromisoformat(to)
    except ValueError:
        fail("invalid --from/--to; expected YYYY-MM-DD")
    emit({"days": working_days_overdue(a, b, cfg.holidays)}, json_out, lambda o: typer.echo(o["days"]))


@ceremonies_app.command("today")
def ceremonies_today(now: Annotated[str | None, typer.Option("--now", help="ISO datetime (default: now).")] = None,
                     config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                     json_out: JsonOpt = False) -> None:
    """Today's date in the team timezone."""
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    dt = _aware(now, tz, "--now") if now else datetime.now(tz)
    emit({"date": dt.astimezone(tz).date().isoformat()}, json_out, lambda o: typer.echo(o["date"]))


@ceremonies_app.command("local-date")
def ceremonies_local_date(at: Annotated[str, typer.Option("--at", help="ISO datetime, e.g. a Notion created_time.")],
                          config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                          json_out: JsonOpt = False) -> None:
    """The team-local date of a timestamp (UTC timestamps may fall on another local day)."""
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    emit({"date": _aware(at, tz, "--at").astimezone(tz).date().isoformat()}, json_out,
          lambda o: typer.echo(o["date"]))


@ceremonies_app.command("check")
def ceremonies_check(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                     json_out: JsonOpt = False) -> None:
    """Fail if the data repo still holds synthetic seed values (@example.com, team exa)."""
    real = Path(data) / "config" / "ceremonies.yaml"
    problems: list[str] = []
    if not real.exists():
        problems.append(f"{real} does not exist")
    else:
        if load_ceremonies(real).team == "exa":
            problems.append(f"{real}: team is the synthetic 'exa'")
        for f in [real, *sorted((Path(data) / "config").rglob("*.yaml"))]:
            if f.exists() and "@example.com" in f.read_text():
                problems.append(f"{f}: contains an @example.com value")
    emit({"ok": not problems, "problems": sorted(set(problems))}, json_out,
          lambda o: typer.echo("ok" if o["ok"] else "\n".join(o["problems"])))
    if problems:
        raise typer.Exit(1)


@ceremonies_app.command("validate-capture")
def ceremonies_validate_capture(
        file: Annotated[Path, typer.Option("--file", help="CaptureResult JSON.")],
        items: Annotated[Path, typer.Option("--items", help="JSON array of open action items.")],
        config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
        json_out: JsonOpt = False) -> None:
    """Strictly validate an extracted capture before anything is written."""
    path = ceremonies_path(config, data)
    if not path.exists():
        fail(f"no ceremonies config at {path}")
    cfg = load_ceremonies(path)
    try:
        raw = json.loads(Path(file).read_text())
        known = TypeAdapter(list[ActionItem]).validate_json(Path(items).read_text())
        from em.dashboard_config import load_health_topics
        member_ids = [p.id for _, t in team_files(config, data, None) for p in t.people] or None
        result, questions, low = validate_capture_detail(raw, known, cfg, load_health_topics(config), member_ids)
    except CaptureError as exc:
        fail(f"capture rejected: {exc}")
    except (ValidationError, ValueError, OSError) as exc:
        fail(f"invalid capture input: {exc}")
    out = {"result": result.model_dump(mode="json"), "questions": questions,
           "low_confidence": [{"question": q, "item": n.model_dump(mode="json")} for q, n in zip(questions, low)]}
    emit(out, True, lambda d: None)


# ------------------------------------------------------------------ meetings


@meetings_app.command("classify")
def meetings_classify(events: Annotated[Path, typer.Option("--events", help="JSON array of calendar events.")],
                      config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                      team: AllTeamsOpt = None, json_out: JsonOpt = False) -> None:
    """Classify saved calendar events as report 1:1, manager 1:1, retro or daily."""
    path = ceremonies_path(config, data)
    if not path.exists():
        fail(f"no ceremonies config at {path}")
    cfg = load_ceremonies(path)
    teams = team_files(config, data, team)
    if not teams:
        fail("no teams configured")
    if len(teams) > 1:
        fail("several teams configured; pass --team " + " | ".join(t.key for _, t in teams))
    try:
        evs = TypeAdapter(list[CalendarEvent]).validate_json(Path(events).read_text())
    except (ValidationError, OSError) as exc:
        fail(f"invalid events file {events}: {exc}")
    out = [c.model_dump(mode="json") for c in classify(evs, cfg, teams[0][1])]

    def human(rows_):
        for c in rows_:
            typer.echo(f"{c['start']}  {c['type']}  {c['person_id'] or '-'}  {c['event_id']}")

    emit(out, json_out, human)


# ------------------------------------------------------------------- nudges


@nudges_app.command("due")
def nudges_due(items: Annotated[Path, typer.Option("--items", help="JSON array of open action items.")],
               today: Annotated[str, typer.Option("--today", help="Today, YYYY-MM-DD.")],
               config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
               team: AllTeamsOpt = None, json_out: JsonOpt = False) -> None:
    """Decide which overdue action items get a nudge draft and which are only listed for Bryan."""
    path = ceremonies_path(config, data)
    if not path.exists():
        fail(f"no ceremonies config at {path}")
    cfg = load_effective(config, data)
    teams = team_files(config, data, team)
    if not teams:
        fail("no teams configured")
    if len(teams) > 1:
        fail("several teams configured; pass --team " + " | ".join(t.key for _, t in teams))
    try:
        day = date.fromisoformat(today)
    except ValueError:
        fail(f"invalid --today {today!r}; expected YYYY-MM-DD")
    try:
        parsed = TypeAdapter(list[ActionItem]).validate_json(Path(items).read_text())
    except (ValidationError, OSError) as exc:
        fail(f"invalid items file {items}: {exc}")
    drafts, for_bryan = select_nudges(parsed, day, cfg, teams[0][1])
    out = {"drafts": [d.model_dump(mode="json") for d in drafts],
           "for_bryan": [f.model_dump(mode="json") for f in for_bryan]}

    def human(o):
        for d in o["drafts"]:
            typer.echo(f"draft  {d['person_id']}  {d['channel']}  {','.join(d['item_ids'])}")
        for f in o["for_bryan"]:
            typer.echo(f"bryan  {f['item_id']}  {f['reason']}")

    emit(out, json_out, human)
