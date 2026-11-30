"""The `em` command line. Human-readable output by default, `--json` (sorted keys) for skills."""

from pathlib import Path
from typing import Annotated, Optional

import typer

from em.ceremonies.cli import ceremonies_app, meetings_app, nudges_app
from em.cliutil import (
    AllTeamsOpt,
    ConfigOpt,
    DataOpt,
    JsonOpt,
    NowOpt,
    emit,
    fail,
    now_or,
    team_files,
    tokens,
)
from em.compare.cli import compare_app
from em.compute import compute_all
from em.config import SECTIONS, load_catalogue, load_team, save_team
from em.data_cli import data_app
from em.demo.cli import demo_app
from em.health.cli import dashboard_app
from em.metrics.cli import baseline_app, forecast_app, ramp_app
from em.people.cli import register as register_people
from em.people.facts_cli import register as register_facts
from em.pipeline import DATA_TEAMS, SOURCES, data_as_of, load_config, run
from em.plan.capacity_cli import capacity_app
from em.plan.cli import plan_app
from em.query import describe, rows
from em.runlog import RunRecord, last_failed, last_success
from em.store.jsonl import JsonlStore
from em.store.sqlite import ensure_cache, rebuild
from em.workweek import load_after_hours, load_holidays

app = typer.Typer(help="Engineering-manager toolkit: sync GitHub/Linear, compute metrics.",
                  no_args_is_help=True, add_completion=False)
config_app = typer.Typer(help="Team configuration review status.", no_args_is_help=True)
person_app = typer.Typer(help="Plain per-person facts for 1:1 prep.", no_args_is_help=True)
app.add_typer(data_app, name="data")
app.add_typer(demo_app, name="demo")
app.add_typer(forecast_app, name="forecast")
app.add_typer(ramp_app, name="ramp")
app.add_typer(baseline_app, name="baseline")
app.add_typer(config_app, name="config")
app.add_typer(ceremonies_app, name="ceremonies")
app.add_typer(meetings_app, name="meetings")
app.add_typer(nudges_app, name="nudges")
app.add_typer(person_app, name="person")
register_people(person_app)
register_facts(person_app)
app.add_typer(plan_app, name="plan")
app.add_typer(capacity_app, name="capacity")
app.add_typer(compare_app, name="compare")
app.add_typer(dashboard_app, name="dashboard")

# ------------------------------------------------------------------ helpers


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
# ------------------------------------------------------------ sync / compute / run


@app.command()
def sync(
    source: Annotated[Optional[str], typer.Option("--source", help="linear or github (default: both).")] = None,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False,
    now: NowOpt = None,
    full_history: Annotated[bool, typer.Option(
        "--full-history", help="Re-fetch Linear from the backfill window, ignoring the cursor, and re-fetch stored GitHub PRs, which also refreshes evidence links (once, after upgrading).")] = False,
) -> None:
    """Sync sources only (no compute). Exit code: 0 ok, 2 partial, 1 failed."""
    if source is not None and source not in SOURCES:
        fail(f"unknown source: {source} (expected one of {', '.join(SOURCES)})")
    wanted = {source} if source else set(SOURCES)
    linear, github = tokens(wanted)
    rec = run(config, data, now_or(now), linear, github, wanted, compute=False, full_history=full_history)
    emit(_record_dict(rec), json_out, _print_run)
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
    res = compute_all(store, teams, catalogue, now_or(now), data_as_of(last), last_failed(store), last, bands,
                      load_holidays(config, data), after_hours=load_after_hours(config))
    rebuild(store, data / "cache.sqlite")
    out = {"rows_changed": res.rows_changed, "proposals": [p.model_dump(mode="json") for p in res.proposals]}

    def human(o):
        typer.echo(f"rows changed: {o['rows_changed']}")
        for p in o["proposals"]:
            typer.echo(f"proposed process change {p['date']}: {p['note']}")

    emit(out, json_out, human)


@app.command("run")
def run_cmd(
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False,
    now: NowOpt = None,
) -> None:
    """Sync, compute, rebuild the cache and log the run. Exit code: 0 ok, 2 partial, 1 failed."""
    linear, github = tokens(set(SOURCES))
    rec = run(config, data, now_or(now), linear, github)
    emit(_record_dict(rec), json_out, _print_run)
    raise typer.Exit({"ok": 0, "partial": 2, "failed": 1}[rec.status])


# -------------------------------------------------------------------- query


@app.command()
def query(
    metric: Annotated[Optional[str], typer.Argument(help="Metric id, e.g. flow.throughput.")] = None,
    team: AllTeamsOpt = None,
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
        emit(items, json_out, lambda xs: [typer.echo(f"{x['id']:40s} {x['unit']:10s} {x['period_kind']}")
                                           for x in xs])
        return
    if describe_:
        if not metric:
            fail("--describe needs a METRIC")
        try:
            info = describe(catalogue, metric)
        except KeyError:
            fail(f"unknown metric: {metric}")
        emit(info, json_out, lambda d: [typer.echo(f"{k}: {v}") for k, v in sorted(d.items())])
        return
    store = JsonlStore(data)
    db = data / "cache.sqlite"
    ensure_cache(store, db)  # rebuilt only when the store changed (I4)
    result = rows(db, metric, team, last)

    def human(rs):
        for r in rs:
            seg = f" [{r['segment']}]" if r["segment"] else ""
            typer.echo(f"{r['metric_id']} {r['team']} {r['period']}{seg} value={r['value']} "
                       f"n={r['n']} status={r['status']}")

    emit(result, json_out, human)
# ------------------------------------------------------------------- config


@config_app.command("status")
def config_status(team: AllTeamsOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                  json_out: JsonOpt = False) -> None:
    """Review status of each config section."""
    out = {t.key: {s: t.section_status(s) for s in (*SECTIONS, "timezone")} for _, t in team_files(config, data, team)}

    def human(o):
        for key, secs in o.items():
            typer.echo(key)
            for s, st in secs.items():
                typer.echo(f"  {s:12s} {st}")

    emit(out, json_out, human)


@config_app.command("set-status")
def config_set_status(
    section: Annotated[str, typer.Argument(help=f"One of: {', '.join(SECTIONS)}, timezone.")],
    status: Annotated[str, typer.Argument(help="detected, confirmed or needs_review.")],
    team: AllTeamsOpt = None,
    entry: Annotated[Optional[str], typer.Option("--entry", help="Repo name or person id (list sections).")] = None,
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
) -> None:
    """Set a section's (or one repo's/person's) review status."""
    if section not in (*SECTIONS, "timezone"):
        fail(f"unknown section: {section}")
    if status not in ("detected", "confirmed", "needs_review"):
        fail(f"unknown status: {status}")
    touched = 0
    for path, t in team_files(config, data, team):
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
        fail("nothing matched" + (f" entry {entry}" if entry else ""))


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

    linear, github = tokens({"linear", "github"})
    if linear is None or github is None:
        fail("LINEAR_API_KEY and GITHUB_TOKEN must be set")
    try:
        cfg, todo = detect_team(linear, github, team_key, now_or(now))
    except SourceError as e:
        fail(str(e))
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

    emit({"needs_review": sorted(todo), "path": str(target) if target else None}, json_out, human)
