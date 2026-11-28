"""The `em` command line. Human-readable output by default, `--json` (sorted keys) for skills."""

import json
import os
import subprocess
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated, Optional
from zoneinfo import ZoneInfo

import typer
import yaml
from pydantic import TypeAdapter, ValidationError

from em.ceremonies.capture import CaptureError, validate_capture_detail
from em.ceremonies.classify import classify
from em.ceremonies.events import CalendarEvent
from em.ceremonies.items import ActionItem
from em.ceremonies.nudges import select_nudges
from em.ceremonies.config import CAPABILITY_KEYS, CeremoniesConfig, ceremonies_path, load_ceremonies, save_ceremonies, writable_ceremonies_path
from em.compute import ISSUE_AREAS, build_context, compute_all, write_snapshots
from em.config import (
    SECTIONS, ProcessChange, TeamConfig, load_catalogue, load_storage, load_team, save_team,
)
from em.datarepo import DataRepoError, pull, push
from em.health.config import load_after_hours
from em.metrics.forecast import forecast_how_many, forecast_when
from em.metrics.person import person_facts
from em.periods import week_id
from em.people.cli import register as register_people
from em.plan.capacity_cli import capacity_app
from em.compare.cli import compare_app
from em.plan.cli import plan_app
from em.pipeline import DATA_TEAMS, SOURCES, data_as_of, load_config, load_holidays, run, teams_dir
from em.query import describe, rows
from em.runlog import RunRecord, last_success
from em.sources.github import GitHubClient
from em.sources.linear import LinearClient
from em.store.jsonl import JsonlStore
from em.store.sqlite import rebuild
from em.team import fit_ramp_curve

app = typer.Typer(help="Engineering-manager toolkit: sync GitHub/Linear, compute metrics.",
                  no_args_is_help=True, add_completion=False)
data_app = typer.Typer(help="Sync the data directory with its git data branch.", no_args_is_help=True)
forecast_app = typer.Typer(help="Monte Carlo forecasts from weekly throughput.", no_args_is_help=True)
ramp_app = typer.Typer(help="Ramp-up curve.", no_args_is_help=True)
baseline_app = typer.Typer(help="XmR baselines.", no_args_is_help=True)
config_app = typer.Typer(help="Team configuration review status.", no_args_is_help=True)
app.add_typer(data_app, name="data")
app.add_typer(forecast_app, name="forecast")
app.add_typer(ramp_app, name="ramp")
app.add_typer(baseline_app, name="baseline")
app.add_typer(config_app, name="config")
ceremonies_app = typer.Typer(help="Ceremonies (1:1s, retros, dailies).", no_args_is_help=True)
app.add_typer(ceremonies_app, name="ceremonies")
meetings_app = typer.Typer(help="Calendar meeting classification.", no_args_is_help=True)
app.add_typer(meetings_app, name="meetings")
nudges_app = typer.Typer(help="Action item nudge selection.", no_args_is_help=True)
app.add_typer(nudges_app, name="nudges")
person_app = typer.Typer(help="Plain per-person facts for 1:1 prep.", no_args_is_help=True)
app.add_typer(person_app, name="person")
register_people(person_app)
app.add_typer(plan_app, name="plan")
app.add_typer(capacity_app, name="capacity")
app.add_typer(compare_app, name="compare")

ConfigOpt = Annotated[Path, typer.Option("--config", help="Config directory.")]
DataOpt = Annotated[Path, typer.Option("--data", help="Data directory.")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Machine-readable output (sorted keys).")]
NowOpt = Annotated[Optional[str], typer.Option("--now", help="Override the current time (ISO 8601); for tests.")]
TeamOpt = Annotated[Optional[str], typer.Option("--team", help="Team key (default: every team).")]


# ------------------------------------------------------------------ helpers


def _emit(obj, as_json: bool, human) -> None:
    if as_json:
        typer.echo(json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, default=str))
    else:
        human(obj)


def _fail(msg: str, code: int = 1):
    typer.echo(f"error: {msg}", err=True)
    raise typer.Exit(code)


def _now(raw: str | None) -> datetime:
    if raw is None:
        return datetime.now(UTC)
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _team_files(config: Path, data: Path, team: str | None = None) -> list[tuple[Path, TeamConfig]]:
    """(path, config) of each team file, from <data>/config/teams when it exists (Ruling R10),
    else <config>/teams. Commands that change a team write back to the same path."""
    out = [(p, load_team(p)) for p in sorted(teams_dir(config, data).glob("*.yaml"))]
    if team is not None:
        out = [(p, t) for p, t in out if t.key == team]
        if not out:
            _fail(f"unknown team: {team}")
    return out


def _tokens(sources: set[str]):
    linear = os.environ.get("LINEAR_API_KEY")
    github = os.environ.get("GITHUB_TOKEN")
    return (LinearClient(linear) if linear and "linear" in sources else None,
            GitHubClient(github) if github and "github" in sources else None)


def _contexts(config: Path, data: Path, now: datetime, team: str | None):
    _, catalogue, _ = load_config(config, data)
    store = JsonlStore(data)
    freshness = data_as_of(last_success(store))
    holidays = load_holidays(config, data)
    hours = load_after_hours(config)
    return store, [(t, build_context(store, t, catalogue, now, freshness, holidays, hours))
                   for _, t in _team_files(config, data, team)]


def _record_dict(rec: RunRecord) -> dict:
    return rec.to_dict()


def _print_run(rec: dict) -> None:
    typer.echo(f"run {rec['run_id']}: {rec['status']} (rows changed: {rec['rows_changed']})")
    for name, res in rec["sources"].items():
        detail = ", ".join(f"{k}={v}" for k, v in sorted(res["records"].items())) if res["ok"] else res["error"]
        typer.echo(f"  {name}: {'ok' if res['ok'] else 'FAILED'}" + (f" ({detail})" if detail else ""))
    for p in rec["proposals"]:
        typer.echo(f"  proposed process change {p['date']}: {p['note']}")


# --------------------------------------------------------------------- data


def _storage(config: Path, data: Path):
    return load_storage(config / "storage.yaml").model_copy(update={"local_path": data})


@data_app.command("pull")
def data_pull(config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Clone or update the data branch into the data directory."""
    try:
        # EM_DATA_REMOTE overrides the remote URL (tests use a local bare repo).
        path = pull(_storage(config, data), remote_url=os.environ.get("EM_DATA_REMOTE"))
    except (subprocess.CalledProcessError, DataRepoError) as e:
        _fail(f"data pull failed: {getattr(e, 'stderr', None) or e}")
    typer.echo(f"data branch ready at {path}")


@data_app.command("push")
def data_push(
    message: Annotated[str, typer.Option("-m", "--message", help="Commit message.")],
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
) -> None:
    """Commit everything in the data directory and push it."""
    try:
        pushed = push(_storage(config, data), message)
    except (subprocess.CalledProcessError, DataRepoError) as e:
        _fail(f"data push failed: {e}")
    typer.echo("pushed" if pushed else "nothing to push")


# ------------------------------------------------------------ sync / compute / run


@app.command()
def sync(
    source: Annotated[Optional[str], typer.Option("--source", help="linear or github (default: both).")] = None,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False,
    now: NowOpt = None,
    full_history: Annotated[bool, typer.Option(
        "--full-history", help="Re-fetch Linear from the backfill window, ignoring the cursor (once, after upgrading).")] = False,
) -> None:
    """Sync sources only (no compute). Exit code: 0 ok, 2 partial, 1 failed."""
    if source is not None and source not in SOURCES:
        _fail(f"unknown source: {source} (expected one of {', '.join(SOURCES)})")
    wanted = {source} if source else set(SOURCES)
    linear, github = _tokens(wanted)
    rec = run(config, data, _now(now), linear, github, wanted, compute=False, full_history=full_history)
    _emit(_record_dict(rec), json_out, _print_run)
    raise typer.Exit({"ok": 0, "partial": 2, "failed": 1}[rec.status])


@app.command()
def compute(
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False,
    now: NowOpt = None,
) -> None:
    """Compute metrics from the stored data and rebuild the query cache."""
    teams, catalogue, bands = load_config(config, data)
    store = JsonlStore(data)
    last = last_success(store)
    res = compute_all(store, teams, catalogue, _now(now), data_as_of(last), set(), last, bands,
                      load_holidays(config, data), after_hours=load_after_hours(config))
    rebuild(store, data / "cache.sqlite")
    out = {"rows_changed": res.rows_changed, "proposals": [p.model_dump(mode="json") for p in res.proposals]}

    def human(o):
        typer.echo(f"rows changed: {o['rows_changed']}")
        for p in o["proposals"]:
            typer.echo(f"proposed process change {p['date']}: {p['note']}")

    _emit(out, json_out, human)


@app.command("run")
def run_cmd(
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False,
    now: NowOpt = None,
) -> None:
    """Sync, compute, rebuild the cache and log the run. Exit code: 0 ok, 2 partial, 1 failed."""
    linear, github = _tokens(set(SOURCES))
    rec = run(config, data, _now(now), linear, github)
    _emit(_record_dict(rec), json_out, _print_run)
    raise typer.Exit({"ok": 0, "partial": 2, "failed": 1}[rec.status])


# -------------------------------------------------------------------- query


@app.command()
def query(
    metric: Annotated[Optional[str], typer.Argument(help="Metric id, e.g. flow.throughput.")] = None,
    team: TeamOpt = None,
    last: Annotated[int, typer.Option("--last", help="Number of most recent periods.")] = 12,
    describe_: Annotated[bool, typer.Option("--describe", help="Show the metric's definition.")] = False,
    list_: Annotated[bool, typer.Option("--list", help="List catalogue metrics.")] = False,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False,
) -> None:
    """Query computed metric rows, or describe/list catalogue metrics."""
    catalogue = load_catalogue(config / "metrics.yaml")
    if list_:
        items = [{"id": m.id, "area": m.area, "unit": m.unit, "period_kind": m.period_kind,
                  "cross_team_safe": m.cross_team_safe}
                 for m in catalogue.metrics]
        _emit(items, json_out, lambda xs: [typer.echo(f"{x['id']:40s} {x['unit']:10s} {x['period_kind']}")
                                           for x in xs])
        return
    if describe_:
        if not metric:
            _fail("--describe needs a METRIC")
        try:
            info = describe(catalogue, metric)
        except KeyError:
            _fail(f"unknown metric: {metric}")
        _emit(info, json_out, lambda d: [typer.echo(f"{k}: {v}") for k, v in sorted(d.items())])
        return
    store = JsonlStore(data)
    db = data / "cache.sqlite"
    rebuild(store, db)
    result = rows(db, metric, team, last)

    def human(rs):
        for r in rs:
            seg = f" [{r['segment']}]" if r["segment"] else ""
            typer.echo(f"{r['metric_id']} {r['team']} {r['period']}{seg} value={r['value']} "
                       f"n={r['n']} status={r['status']}")

    _emit(result, json_out, human)


# ----------------------------------------------------------------- forecast


def _forecast(config, data, now, team, unit, json_out, fn) -> None:
    if unit not in ("items", "points"):
        _fail("--unit must be items or points")
    _, ctxs = _contexts(config, data, _now(now), team)
    out = {}
    for t, ctx in ctxs:
        try:
            f = fn(ctx)
        except ValueError as e:
            _fail(f"{t.key}: cannot forecast ({e})")
        out[t.key] = {"p50": f.p50, "p85": f.p85, "p95": f.p95, "unit": unit}

    def human(o):
        for key, f in o.items():
            typer.echo(f"{key} ({f['unit']}): P50 {f['p50']:g}  P85 {f['p85']:g}  P95 {f['p95']:g}")

    _emit(out, json_out, human)


@forecast_app.command("how-many")
def how_many_cmd(
    weeks: Annotated[int, typer.Option("--weeks", help="Horizon in weeks.")],
    unit: Annotated[str, typer.Option("--unit", help="items or points.")],
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """How much will be done in N weeks (P85 = reached in 85% of trials)."""
    _forecast(config, data, now, team, unit, json_out, lambda ctx: forecast_how_many(ctx, unit, weeks))


@forecast_app.command("when")
def when_cmd(
    target: Annotated[float, typer.Option("--target", help="Amount of work to finish.")],
    unit: Annotated[str, typer.Option("--unit", help="items or points.")],
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """How many weeks until TARGET is done."""
    _forecast(config, data, now, team, unit, json_out, lambda ctx: forecast_when(ctx, unit, target))


# --------------------------------------------------------------------- ramp


@ramp_app.command("fit")
def ramp_fit(
    team: TeamOpt = None,
    write: Annotated[bool, typer.Option("--write", help="Write ramp.fitted and curve: fitted to the team YAML.")] = False,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False,
    now: NowOpt = None,
) -> None:
    """Fit the ramp-up curve from joiners' completions (needs >= 4 joiners with 6 months of data)."""
    store, ctxs = _contexts(config, data, _now(now), team)
    paths = {t.key: p for p, t in _team_files(config, data, team)}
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

    _emit(out, json_out, human)


# ----------------------------------------------------------------- baseline


@baseline_app.command("reset")
def baseline_reset(
    metric: Annotated[str, typer.Option("--metric", help="Metric id, or all.")],
    from_: Annotated[str, typer.Option("--from", help="First date of the new regime (YYYY-MM-DD).")],
    note: Annotated[str, typer.Option("--note", help="Why the process changed.")],
    team: TeamOpt = None,
    series_start: Annotated[bool, typer.Option(
        "--series-start",
        help="Also move the persisted series start of all areas of the team to the ISO week of "
             "--from, so no rows are emitted before it (Ruling R7).")] = False,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
) -> None:
    """Record a process change so XmR limits restart at --from."""
    try:
        day = date.fromisoformat(from_)
    except ValueError:
        _fail(f"--from must be YYYY-MM-DD, got {from_}")
    if metric != "all":
        catalogue = load_catalogue(config / "metrics.yaml")
        try:
            catalogue.get(metric)
        except KeyError:
            _fail(f"unknown metric: {metric}")
    store = JsonlStore(data)
    for path, t in _team_files(config, data, team):
        t.process_changes.append(ProcessChange(date=day, note=note, metrics="all" if metric == "all" else [metric]))
        save_team(t, path)
        if series_start:
            wk = week_id(datetime.combine(day, time(12), tzinfo=ZoneInfo(t.timezone)), t.timezone)
            state = store.read_state("series_start")
            state[t.key] = {**state.get(t.key, {}), **dict.fromkeys((*ISSUE_AREAS, "pr"), wk)}
            store.write_state("series_start", state)
        typer.echo(f"{t.key}: process change recorded at {day}" + (f", series start {wk}" if series_start else ""))


# ------------------------------------------------------------------- config


@config_app.command("status")
def config_status(team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                  json_out: JsonOpt = False) -> None:
    """Review status of each config section."""
    out = {t.key: {s: t.section_status(s) for s in (*SECTIONS, "timezone")} for _, t in _team_files(config, data, team)}

    def human(o):
        for key, secs in o.items():
            typer.echo(key)
            for s, st in secs.items():
                typer.echo(f"  {s:12s} {st}")

    _emit(out, json_out, human)


@config_app.command("set-status")
def config_set_status(
    section: Annotated[str, typer.Argument(help=f"One of: {', '.join(SECTIONS)}, timezone.")],
    status: Annotated[str, typer.Argument(help="detected, confirmed or needs_review.")],
    team: TeamOpt = None,
    entry: Annotated[Optional[str], typer.Option("--entry", help="Repo name or person id (list sections).")] = None,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
) -> None:
    """Set a section's (or one repo's/person's) review status."""
    if section not in (*SECTIONS, "timezone"):
        _fail(f"unknown section: {section}")
    if status not in ("detected", "confirmed", "needs_review"):
        _fail(f"unknown status: {status}")
    touched = 0
    for path, t in _team_files(config, data, team):
        if section == "timezone":
            if entry is not None:
                continue
            t.timezone_review.status = status
            save_team(t, path)
            touched += 1
            typer.echo(f"{t.key}: timezone -> {status}")
            continue
        value = getattr(t, section)
        if isinstance(value, list):
            ids = [(e, e.id if section == "people" else e.name) for e in value]
            targets = [e for e, eid in ids if entry is None or eid == entry]
        elif entry is not None:
            continue
        else:
            targets = [value]
        for e in targets:
            e.review.status = status
        if targets:
            save_team(t, path)
            touched += 1
            typer.echo(f"{t.key}: {section}{'/' + entry if entry else ''} -> {status}")
    if not touched:
        _fail("nothing matched" + (f" entry {entry}" if entry else ""))


# ------------------------------------------------------------------- detect


@app.command()
def detect(
    team_key: Annotated[str, typer.Option("--team-key", help="Linear team key, e.g. ENG.")],
    write: Annotated[bool, typer.Option(
        "--write", help="Write/merge the draft into <data>/config/teams/<key>.yaml (or --out).")] = False,
    out: Annotated[Optional[Path], typer.Option(
        "--out", help="Team YAML to write instead of the default (implies --write).")] = None,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False,
    now: NowOpt = None,
) -> None:
    """Draft a team config from Linear and GitHub; confirmed sections are never overwritten.

    Team files hold per-person data, so by default they are written to the DATA repo
    (Ruling R10); publish them with `em data push`."""
    from em.detect import detect_team, merge_team, review_items
    from em.sources import SourceError

    linear, github = _tokens({"linear", "github"})
    if linear is None or github is None:
        _fail("LINEAR_API_KEY and GITHUB_TOKEN must be set")
    try:
        cfg, todo = detect_team(linear, github, team_key, _now(now))
    except SourceError as e:
        _fail(str(e))
    target = out if out is not None else (data / DATA_TEAMS / f"{cfg.key}.yaml" if write else None)
    if target is not None:
        # A team file kept in the code repo by an older setup is merged once, so its
        # confirmations carry over to the data repo.
        legacy = config / "teams" / f"{cfg.key}.yaml"
        existing = target if target.exists() else legacy if out is None and legacy.exists() else None
        if existing is not None:
            cfg = merge_team(load_team(existing), cfg)
            todo = review_items(cfg)
        save_team(cfg, target)

    def human(o):
        typer.echo(f"wrote {o['path']}" if o["path"] else "draft not written (use --write)")
        typer.echo(f"needs review ({len(o['needs_review'])}):")
        for t in o["needs_review"]:
            typer.echo(f"  - {t}")

    _emit({"needs_review": sorted(todo), "path": str(target) if target else None}, json_out, human)


# ------------------------------------------------------------------ ceremonies


@ceremonies_app.command("show")
def ceremonies_show(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                    as_json: JsonOpt = False) -> None:
    """Print the resolved ceremonies config."""
    import yaml
    path = ceremonies_path(config, data)
    if not path.exists():
        _fail(f"no ceremonies config at {path}")
    cfg = load_ceremonies(path)
    _emit(cfg.model_dump(mode="json"), as_json,
          lambda d: typer.echo(f"# read {path} ({'example fallback' if path.name == 'ceremonies.example.yaml' else 'data repo'})\n"
                               + yaml.safe_dump(d, sort_keys=False)))


@ceremonies_app.command("set-capability")
def ceremonies_set_capability(key: str, value: str, config: ConfigOpt = Path("config"),
                              data: DataOpt = Path("data")) -> None:
    """Record a connector capability: ok, missing or unknown."""
    if key not in CAPABILITY_KEYS:
        _fail(f"unknown capability {key!r}; expected one of {', '.join(CAPABILITY_KEYS)}")
    if value not in ("ok", "missing", "unknown"):
        _fail("value must be ok, missing or unknown")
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
        _fail(f"rejected: {exc}")
    save_ceremonies(cfg, path)


_NOTION_KEYS = ("action_items", "private_notes", "one_on_one_pages", "growth_plans", "retro_summaries",
                "drafts", "captured_meetings", "briefs", "template_id")
_SETTABLE = ("bryan_email", "manager_email", "timezone", "team", "notes.default")


@ceremonies_app.command("set-notion")
def ceremonies_set_notion(key: str, value: str, config: ConfigOpt = Path("config"),
                          data: DataOpt = Path("data")) -> None:
    """Record a Notion database id (or the template id) in the data-repo config."""
    if key not in _NOTION_KEYS:
        _fail(f"unknown notion key {key!r}; expected one of {', '.join(_NOTION_KEYS)}")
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
        _fail(f"unknown key {key!r}; expected one of {', '.join(_SETTABLE)}, notes.by_type.<type>, notes.by_person.<id>")
    if unset == (value is not None):
        _fail("give exactly one of VALUE or --unset")
    if unset and not (key == "manager_email" or len(parts) == 3):
        _fail(f"{key} is required and cannot be unset")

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
    path = ceremonies_path(config, data)
    if not path.exists():
        _fail(f"no ceremonies config at {path}")
    return load_ceremonies(path)


def _aware(text: str, tz: ZoneInfo, what: str) -> datetime:
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        _fail(f"invalid {what} {text!r}; expected an ISO datetime")
    return dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)


@ceremonies_app.command("capture-window")
def ceremonies_capture_window(now: Annotated[str, typer.Option("--now", help="ISO datetime.")],
                              config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                              json_out: JsonOpt = False) -> None:
    """Start (00:00 local) of the previous working day before --now: fetch events ended since then."""
    from em.ceremonies.workdays import previous_working_day
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    day = previous_working_day(_aware(now, tz, "--now").date(), cfg.holidays)
    out = {"fetch_since": datetime.combine(day, time(0, 0), tzinfo=tz).isoformat()}
    _emit(out, json_out, lambda o: typer.echo(o["fetch_since"]))


@ceremonies_app.command("notes-cutoff")
def ceremonies_notes_cutoff(ended: Annotated[str, typer.Option("--ended", help="ISO datetime the meeting ended.")],
                            config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                            json_out: JsonOpt = False) -> None:
    """first_try_at = ended + capture.first_try_minutes; cutoff = 07:00 local on the next working
    day after the meeting's local end date. Both in the team timezone."""
    from em.ceremonies.workdays import next_working_day as _nwd
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    end = _aware(ended, tz, "--ended")
    day = _nwd(end.date(), cfg.holidays)
    out = {"cutoff": datetime.combine(day, time(7, 0), tzinfo=tz).isoformat(),
           "first_try_at": (end + timedelta(minutes=cfg.capture.first_try_minutes)).isoformat()}
    _emit(out, json_out, lambda o: typer.echo(f"first try {o['first_try_at']}, cutoff {o['cutoff']}"))


@ceremonies_app.command("previous-working-day")
def ceremonies_previous_working_day(date_: Annotated[str, typer.Option("--date", help="YYYY-MM-DD.")],
                                    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                                    json_out: JsonOpt = False) -> None:
    """The working day before --date (Monday -> Friday), skipping weekends and configured holidays."""
    from em.ceremonies.workdays import previous_working_day as _pwd
    cfg = _load_cer(config, data)
    try:
        d = date.fromisoformat(date_)
    except ValueError:
        _fail(f"invalid --date {date_!r}; expected YYYY-MM-DD")
    _emit({"date": _pwd(d, cfg.holidays).isoformat()}, json_out, lambda o: typer.echo(o["date"]))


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
    _emit({"past": n >= t}, json_out, lambda o: typer.echo("past" if o["past"] else "not yet"))


@ceremonies_app.command("next-working-day")
def ceremonies_next_working_day(date_: Annotated[str, typer.Option("--date", help="YYYY-MM-DD.")],
                                config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                                json_out: JsonOpt = False) -> None:
    """The next working day after --date, skipping weekends and configured holidays."""
    from em.ceremonies.workdays import next_working_day as _nwd
    cfg = _load_cer(config, data)
    try:
        d = date.fromisoformat(date_)
    except ValueError:
        _fail(f"invalid --date {date_!r}; expected YYYY-MM-DD")
    _emit({"date": _nwd(d, cfg.holidays).isoformat()}, json_out, lambda o: typer.echo(o["date"]))


@ceremonies_app.command("working-days-between")
def ceremonies_working_days_between(from_: Annotated[str, typer.Option("--from", help="YYYY-MM-DD.")],
                                    to: Annotated[str, typer.Option("--to", help="YYYY-MM-DD.")],
                                    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                                    json_out: JsonOpt = False) -> None:
    """Working days after --from up to and including --to (0 if --to is not later); holidays skipped."""
    from em.ceremonies.workdays import working_days_overdue
    cfg = _load_cer(config, data)
    try:
        a, b = date.fromisoformat(from_), date.fromisoformat(to)
    except ValueError:
        _fail("invalid --from/--to; expected YYYY-MM-DD")
    _emit({"days": working_days_overdue(a, b, cfg.holidays)}, json_out, lambda o: typer.echo(o["days"]))


@ceremonies_app.command("today")
def ceremonies_today(now: Annotated[str | None, typer.Option("--now", help="ISO datetime (default: now).")] = None,
                     config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                     json_out: JsonOpt = False) -> None:
    """Today's date in the team timezone."""
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    dt = _aware(now, tz, "--now") if now else datetime.now(tz)
    _emit({"date": dt.astimezone(tz).date().isoformat()}, json_out, lambda o: typer.echo(o["date"]))


@ceremonies_app.command("local-date")
def ceremonies_local_date(at: Annotated[str, typer.Option("--at", help="ISO datetime, e.g. a Notion created_time.")],
                          config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                          json_out: JsonOpt = False) -> None:
    """The team-local date of a timestamp (UTC timestamps may fall on another local day)."""
    cfg = _load_cer(config, data)
    tz = ZoneInfo(cfg.timezone)
    _emit({"date": _aware(at, tz, "--at").astimezone(tz).date().isoformat()}, json_out,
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
    _emit({"ok": not problems, "problems": sorted(set(problems))}, json_out,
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
        _fail(f"no ceremonies config at {path}")
    cfg = load_ceremonies(path)
    try:
        raw = json.loads(Path(file).read_text())
        known = TypeAdapter(list[ActionItem]).validate_json(Path(items).read_text())
        from em.health.config import load_health_topics
        member_ids = [p.id for _, t in _team_files(config, data, None) for p in t.people] or None
        result, questions, low = validate_capture_detail(raw, known, cfg, load_health_topics(config), member_ids)
    except CaptureError as exc:
        _fail(f"capture rejected: {exc}")
    except (ValidationError, ValueError, OSError) as exc:
        _fail(f"invalid capture input: {exc}")
    out = {"result": result.model_dump(mode="json"), "questions": questions,
           "low_confidence": [{"question": q, "item": n.model_dump(mode="json")} for q, n in zip(questions, low)]}
    _emit(out, True, lambda d: None)


# ------------------------------------------------------------------ meetings


@meetings_app.command("classify")
def meetings_classify(events: Annotated[Path, typer.Option("--events", help="JSON array of calendar events.")],
                      config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                      team: TeamOpt = None, json_out: JsonOpt = False) -> None:
    """Classify saved calendar events as report 1:1, manager 1:1, retro or daily."""
    path = ceremonies_path(config, data)
    if not path.exists():
        _fail(f"no ceremonies config at {path}")
    cfg = load_ceremonies(path)
    teams = _team_files(config, data, team)
    if not teams:
        _fail("no teams configured")
    if len(teams) > 1:
        _fail("several teams configured; pass --team " + " | ".join(t.key for _, t in teams))
    try:
        evs = TypeAdapter(list[CalendarEvent]).validate_json(Path(events).read_text())
    except (ValidationError, OSError) as exc:
        _fail(f"invalid events file {events}: {exc}")
    out = [c.model_dump(mode="json") for c in classify(evs, cfg, teams[0][1])]

    def human(rows_):
        for c in rows_:
            typer.echo(f"{c['start']}  {c['type']}  {c['person_id'] or '-'}  {c['event_id']}")

    _emit(out, json_out, human)


# ------------------------------------------------------------------- nudges


@nudges_app.command("due")
def nudges_due(items: Annotated[Path, typer.Option("--items", help="JSON array of open action items.")],
               today: Annotated[str, typer.Option("--today", help="Today, YYYY-MM-DD.")],
               config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
               team: TeamOpt = None, json_out: JsonOpt = False) -> None:
    """Decide which overdue action items get a nudge draft and which are only listed for Bryan."""
    path = ceremonies_path(config, data)
    if not path.exists():
        _fail(f"no ceremonies config at {path}")
    cfg = load_ceremonies(path)
    teams = _team_files(config, data, team)
    if not teams:
        _fail("no teams configured")
    if len(teams) > 1:
        _fail("several teams configured; pass --team " + " | ".join(t.key for _, t in teams))
    try:
        day = date.fromisoformat(today)
    except ValueError:
        _fail(f"invalid --today {today!r}; expected YYYY-MM-DD")
    try:
        parsed = TypeAdapter(list[ActionItem]).validate_json(Path(items).read_text())
    except (ValidationError, OSError) as exc:
        _fail(f"invalid items file {items}: {exc}")
    drafts, for_bryan = select_nudges(parsed, day, cfg, teams[0][1])
    out = {"drafts": [d.model_dump(mode="json") for d in drafts],
           "for_bryan": [f.model_dump(mode="json") for f in for_bryan]}

    def human(o):
        for d in o["drafts"]:
            typer.echo(f"draft  {d['person_id']}  {d['channel']}  {','.join(d['item_ids'])}")
        for f in o["for_bryan"]:
            typer.echo(f"bryan  {f['item_id']}  {f['reason']}")

    _emit(out, json_out, human)


# ------------------------------------------------------------------- person


@person_app.command("facts")
def person_facts_cmd(person: Annotated[str, typer.Option("--person", help="Person id from the team config.")],
                     team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                     json_out: JsonOpt = False, now: NowOpt = None) -> None:
    """Last N closed weeks vs the person's own previous M weeks (plain facts, no signals)."""
    path = ceremonies_path(config, data)
    weeks = load_ceremonies(path).person_facts if path.exists() else None
    _, ctxs = _contexts(config, data, _now(now), team)
    found = [ctx for t, ctx in ctxs if any(p.id == person for p in t.people)]
    if not found:
        _fail(f"unknown person: {person}")
    if len(found) > 1:
        _fail(f"{person} is in several teams; pass --team " + " | ".join(c.team.key for c in found))
    kw = {"current_weeks": weeks.current_weeks, "previous_weeks": weeks.previous_weeks} if weeks else {}
    out = person_facts(found[0], person, **kw).model_dump(mode="json")

    def human(o):
        typer.echo(f"{o['person_id']}: {o['status']}" + (" (ramping)" if o["ramping"] else ""))
        typer.echo(f"  current {', '.join(o['current_weeks']) or '-'}; "
                   f"previous {', '.join(o['previous_weeks']) or '-'}")
        for f in o["facts"]:
            typer.echo(f"  {f['id']}: current {f['current']} (n={f['n_current']}), "
                       f"previous median {f['previous_median']} (n={f['n_previous']})")

    _emit(out, json_out, human)


# ------------------------------------------------------------------ dashboard

dashboard_app = typer.Typer(help="Team-health dashboard.", no_args_is_help=True)
app.add_typer(dashboard_app, name="dashboard")


def _one_team(teams: list[tuple[Path, TeamConfig]]) -> None:
    """Dashboard commands work on exactly one team."""
    if not teams:
        _fail("no team configured: add a team with em-setup first")
    if len(teams) > 1:
        _fail("several teams configured; pass --team " + " | ".join(t.key for _, t in teams))


@dashboard_app.command("set-url")
def dashboard_set_url(url: str, config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Record the published artifact URL (data repo only)."""
    from em.health.config import load_dashboard, save_dashboard, writable_dashboard_path
    try:
        cfg = load_dashboard(config, data)
    except (OSError, ValueError) as exc:
        _fail(str(exc))
    save_dashboard(cfg.model_copy(update={"artifact_url": url}), writable_dashboard_path(data))
    typer.echo(f"artifact_url: {url}")


@dashboard_app.command("set-republish")
def dashboard_set_republish(mode: Annotated[str, typer.Argument(help="auto | manual")],
                            config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Record whether the sync schedule republishes the page (auto) or Bryan does (manual)."""
    from em.health.config import load_dashboard, save_dashboard, writable_dashboard_path
    if mode not in ("auto", "manual"):
        _fail("mode must be auto or manual")
    try:
        cfg = load_dashboard(config, data)
    except (OSError, ValueError) as exc:
        _fail(str(exc))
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
        _fail(str(exc))
    out = {"health": health.model_dump(mode="json"), "dashboard": dash.model_dump(mode="json")}

    def human(o):
        typer.echo(f"artifact_url: {o['dashboard']['artifact_url'] or '(not set)'}")
        typer.echo(f"republish: {o['dashboard']['republish']}")
        for a in sorted(o["health"]["areas"], key=lambda a: a["order"]):
            typer.echo(f"{a['order']}. {a['name']} (weight {a['weight']}): {', '.join(m['id'] for m in a['metrics'])}")
        typer.echo(f"health-check topics: {', '.join(o['health']['health_check_topics'])}")

    _emit(out, json_out, human)


@dashboard_app.command("build")
def dashboard_build(
    out: Annotated[Optional[Path], typer.Option("--out", help="Write the HTML page here.")] = None,
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    json_out: JsonOpt = False, now: NowOpt = None,
) -> None:
    """Build the self-contained team-health page (with --json: print the model, write no file)."""
    from em.health.config import load_health
    from em.health.page import build_model, render_html, render_json
    if out is None and not json_out:
        _fail("pass --out FILE (or --json)")
    teams = _team_files(config, data, team)
    _one_team(teams)
    try:
        catalogue = load_catalogue(Path(config) / "metrics.yaml")
        health = load_health(Path(config) / "health.yaml", catalogue)
    except (OSError, ValueError) as exc:
        _fail(str(exc))
    from em.compare.report import learning_report
    store, holidays = JsonlStore(data), load_holidays(config, data)
    try:  # None unless cross-team comparison is enabled and approved
        learning = learning_report(store, data, config, teams[0][1], _now(now), holidays)
    except Exception as exc:  # noqa: BLE001  any compare failure must not break the dashboard (C13, C-1)
        # Fixed text only: a config error message can quote a private label (it reaches unattended runs).
        typer.echo(f"warning: learning view skipped ({type(exc).__name__}); run `em compare status` to check",
                   err=True)
        learning = None
    model = build_model(store, teams[0][1], health, catalogue, _now(now), holidays, learning=learning)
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
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    now: NowOpt = None,
) -> None:
    """Write the follow-through counts as point-in-time snapshots (idempotent)."""
    from em.health.followthrough import LinearTicket, followthrough_rows
    teams = _team_files(config, data, team)
    _one_team(teams)
    path = ceremonies_path(config, data)
    if not path.exists():
        _fail(f"no ceremonies config at {path} (needed for holidays)")
    try:
        holidays = load_ceremonies(path).holidays
        day = date.fromisoformat(today)
        action_items = TypeAdapter(list[ActionItem]).validate_json(Path(items).read_text())
        linear = TypeAdapter(list[LinearTicket]).validate_json(Path(tickets).read_text())
    except (ValidationError, ValueError, OSError, yaml.YAMLError) as exc:
        _fail(f"invalid input: {exc}")
    rows = followthrough_rows(action_items, linear, day, teams[0][1], holidays, _now(now))
    typer.echo(f"{write_snapshots(JsonlStore(data), rows)} rows changed")


@dashboard_app.command("health-check")
def dashboard_health_check(
    file: Annotated[Path, typer.Option("--file", help="CaptureResult JSON from a retro.")],
    rated_on: Annotated[str, typer.Option("--rated-on", help="Retro date, YYYY-MM-DD.")],
    team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
    now: NowOpt = None,
) -> None:
    """Validate the retro health check against the configured topics, then write its snapshots."""
    from em.ceremonies.capture import CaptureResult, validate_health_check
    from em.health.config import load_health
    from em.health.healthcheck import health_check_rows
    teams = _team_files(config, data, team)
    _one_team(teams)
    path = ceremonies_path(config, data)
    if not path.exists():
        _fail(f"no ceremonies config at {path}")
    try:
        health = load_health(Path(config) / "health.yaml", load_catalogue(Path(config) / "metrics.yaml"))
        result = CaptureResult.model_validate_json(Path(file).read_text())
        if not result.health_check:
            _fail("health check rejected: no health_check entries in the file")
        validate_health_check(result, load_ceremonies(path).evidence_max_chars, health.health_check_topics)
        rows = health_check_rows(result, date.fromisoformat(rated_on), teams[0][1], health, _now(now))
    except CaptureError as exc:
        _fail(f"health check rejected: {exc}")
    except (ValidationError, ValueError, OSError, yaml.YAMLError) as exc:
        _fail(f"invalid input: {exc}")
    typer.echo(f"{write_snapshots(JsonlStore(data), rows)} rows changed")
