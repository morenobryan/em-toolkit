"""`em compare` commands: approval, comparison teams and VP page settings (data repo only)."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path
from typing import Annotated, Optional

import typer
import yaml

from em.approval import is_approved
from em.cliutil import ConfigOpt, DataOpt, JsonOpt, NowOpt, fail, now_or, one_team, parse_date, team_files, tokens
from em.compare.config import (
    KEY_RE,
    MAX_FOCUS_LINE,
    CompareConfig,
    CompareTeam,
    load_compare,
    save_compare,
    team_config_path,
    team_dir,
    writable_compare_path,
)
from em.compare.display import excluded_text
from em.compare.sync import DISABLED_REASON, CompareDisabled, compare_sync, resolve_team_key
from em.config import SECTIONS, RepoConfig, Review, load_team, save_team

compare_app = typer.Typer(help="Cross-team comparison (off until approved; other teams are never named).",
                          no_args_is_help=True)


def _quiet_fail(exc: BaseException):
    """Fixed text for commands the unattended schedule runs: error messages (e.g. pydantic's) can
    quote a private label or a repo name. `em compare show-config` shows the detail to Bryan."""
    fail(f"comparison failed ({type(exc).__name__}); run `em compare show-config` to check the config")


def _load(config: Path, data: Path, quiet: bool = False) -> CompareConfig:
    try:
        return load_compare(config, data)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _quiet_fail(exc) if quiet else fail(str(exc))


def _save(cfg: CompareConfig, updates: dict, data: Path) -> CompareConfig:
    """Merge updates into the loaded config, validate, then write; a failure leaves the file untouched."""
    try:
        new = CompareConfig.model_validate({**cfg.model_dump(mode="json"), **updates})
        save_compare(new, writable_compare_path(data))
    except (OSError, ValueError) as exc:  # pydantic's ValidationError is a ValueError
        fail(str(exc))
    return new


def _check_key(key: str) -> str:
    if not KEY_RE.fullmatch(key):
        fail(f"not a comparison team key (t1, t2, ...): {key!r}")
    return key


def _next_key(cfg: CompareConfig) -> str:
    used = {int(t.key[1:]) for t in cfg.teams}
    n = 1
    while n in used:
        n += 1
    return f"t{n}"


def _team_dicts(cfg: CompareConfig) -> list[dict]:
    return [t.model_dump(mode="json") for t in cfg.teams]


@compare_app.command("enable")
def enable(approved_on: Annotated[Optional[str], typer.Option("--approved-on", help="Approval date (YYYY-MM-DD).")] = None,
           note: Annotated[Optional[str], typer.Option("--note", help="Who approved it and how.")] = None,
           config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Turn cross-team comparison on. Needs the approval date and a note."""
    if not approved_on or not note or not note.strip():
        fail("--approved-on and --note are both required")
    cfg = _load(config, data)
    _save(cfg, {"enabled": True, "approved_on": str(parse_date(approved_on)), "approval_note": note.strip()}, data)
    typer.echo("compare: enabled")


@compare_app.command("disable")
def disable(config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Turn comparison off. The approval stays on record and stored data is kept."""
    _save(_load(config, data), {"enabled": False}, data)
    typer.echo("compare: disabled")


GIVEN_REPO_NOTE = "given with --repo; not detected, check the deploy source"


def _given_repos(detected: list[RepoConfig], names: list[str]) -> list[RepoConfig]:
    """Exactly the repos Bryan gave (I-5): the detected config where the names match, otherwise a
    default marked needs_review. Detected repos that were not given are dropped."""
    known = {r.name: r for r in detected}
    return [known.get(n) or RepoConfig(name=n, deploy_source="deployments",
                                       review=Review(status="needs_review", note=GIVEN_REPO_NOTE))
            for n in names]


def _our_linear_ids(config: Path, data: Path) -> set[str]:
    """Linear team ids of our own team configs (read only; none configured is fine)."""
    from em.pipeline import teams_dir
    out = set()
    for p in sorted(teams_dir(config, data).glob("*.yaml")):
        try:
            if (t := load_team(p)).linear_team_id:
                out.add(t.linear_team_id)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            fail(f"{p}: {exc}")
    return out


@compare_app.command("add-team")
def add_team(linear_team: Annotated[str, typer.Option("--linear-team", help="Linear team id.")],
             repo: Annotated[Optional[list[str]], typer.Option("--repo", help="owner/repo (repeatable).")] = None,
             shared_repo: Annotated[Optional[list[str]], typer.Option(
                 "--shared-repo", help="owner/repo the team doesn't own alone (repeatable).")] = None,
             label: Annotated[Optional[str], typer.Option("--label", help="Your own note; shown only by show-config.")] = None,
             config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), now: NowOpt = None) -> None:
    """Add a comparison team under the next neutral key (t1, t2, ...) and draft its team config."""
    from em.detect import detect_team, review_items
    from em.sources import SourceError

    repos = list(repo or [])
    shared = list(shared_repo or [])
    all_repos = repos + [r for r in shared if r not in repos]
    cfg = _load(config, data)
    if not is_approved(cfg):
        fail("cross-team comparison is off until approval is recorded (em compare enable)")
    ours = _our_linear_ids(config, data)
    if linear_team in ours:
        fail("that is our own team: it is never a comparison team")
    key = _next_key(cfg)
    linear, github = tokens({"linear", "github"})
    if linear is None or github is None:
        fail("LINEAR_API_KEY and GITHUB_TOKEN must be set")
    try:
        team_cfg, _ = detect_team(linear, github, resolve_team_key(linear, linear_team), now_or(now))
    except SourceError as e:
        fail(str(e))
    team_id = team_cfg.linear_team_id or linear_team  # M-2: the resolved UUID, not the typed string
    if team_id in ours:
        fail("that is our own team: it is never a comparison team")
    # Nothing in the data tree carries the team's real name: only the neutral key.
    # Sync must call resolve_team_key(linear_team_id) at runtime whenever it needs the real key
    # (e.g. Linear-key attribution on shared repos); the real key is never persisted.
    team_cfg = team_cfg.model_copy(update={"key": key, "name": key, "linear_team_key": key, "people": [],
                                           "linear_team_id": team_id,
                                           "repos": _given_repos(team_cfg.repos, all_repos)})
    todo = review_items(team_cfg)
    try:
        save_team(team_cfg, team_config_path(data, key))
    except OSError as exc:
        fail(str(exc))
    entry = CompareTeam(key=key, label=label, linear_team_id=team_id, repos=all_repos, shared_repos=shared)
    _save(cfg, {"teams": [*_team_dicts(cfg), entry.model_dump(mode="json")]}, data)
    typer.echo(f"added {key}")
    typer.echo(f"needs_review ({len(todo)}):")
    for t in todo:
        typer.echo(f"  - {t}")


@compare_app.command("confirm")
def confirm(key: Annotated[str, typer.Argument(help="Comparison team key, e.g. t1.")],
            section: Annotated[str, typer.Argument(help=f"One of: {', '.join(SECTIONS)}, timezone.")],
            config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Mark a section of a comparison team's config as confirmed."""
    _check_key(key)
    if section not in (*SECTIONS, "timezone"):
        fail(f"unknown section: {section}")
    cfg = _load(config, data)
    if key not in {t.key for t in cfg.teams}:
        fail(f"unknown comparison team: {key}")
    path = team_config_path(data, key)
    try:
        team_cfg = load_team(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        fail(str(exc))
    if section == "timezone":
        team_cfg.timezone_review.status = "confirmed"
    else:
        value = getattr(team_cfg, section)
        for e in value if isinstance(value, list) else [value]:
            e.review.status = "confirmed"
    save_team(team_cfg, path)
    teams = _team_dicts(cfg)
    for t in teams:
        if t["key"] == key and section not in t["confirmed"]:
            t["confirmed"].append(section)
    _save(cfg, {"teams": teams}, data)
    typer.echo(f"{key}: {section} -> confirmed")


@compare_app.command("remove-team")
def remove_team(key: Annotated[str, typer.Argument(help="Comparison team key, e.g. t1.")],
                config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Remove a comparison team and delete its stored data."""
    _check_key(key)  # only <data>/compare/t<N> can ever be deleted
    cfg = _load(config, data)
    if key not in {t.key for t in cfg.teams}:
        fail(f"unknown comparison team: {key}")
    try:
        shutil.rmtree(team_dir(data, key))
    except FileNotFoundError:
        pass
    except OSError as exc:
        fail(f"could not delete the stored data for {key}: {exc}")
    _save(cfg, {"teams": [t for t in _team_dicts(cfg) if t["key"] != key]}, data)
    typer.echo(f"removed {key}")


@compare_app.command("set-focus")
def set_focus(line: Annotated[Optional[str], typer.Argument(help="One focus line for the VP page.")] = None,
              clear: Annotated[bool, typer.Option("--clear", help="Remove all focus lines.")] = False,
              config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Add a focus line to the VP page, or clear them all."""
    cfg = _load(config, data)
    page = cfg.vp_page.model_dump(mode="json")
    if clear:
        page["focus"] = []
    elif line is None or not line.strip():
        fail("give a focus line or --clear")
    elif len(line.strip()) > MAX_FOCUS_LINE:
        fail(f"a focus line is at most {MAX_FOCUS_LINE} characters")
    else:
        page["focus"] = [*page["focus"], line.strip()]
    _save(cfg, {"vp_page": page}, data)
    typer.echo(f"focus: {len(page['focus'])} line(s)")


@compare_app.command("set-url")
def set_url(url: Annotated[str, typer.Argument(help="Published VP page URL.")],
            config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Record the URL of the published VP page."""
    cfg = _load(config, data)
    _save(cfg, {"vp_page": {**cfg.vp_page.model_dump(mode="json"), "artifact_url": url.strip()}}, data)
    typer.echo("vp page url set")


@compare_app.command("set-republish")
def set_republish(mode: Annotated[str, typer.Argument(help="auto or manual.")],
                  config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Choose whether the VP page republishes itself after a sync."""
    cfg = _load(config, data)
    _save(cfg, {"vp_page": {**cfg.vp_page.model_dump(mode="json"), "republish": mode}}, data)
    typer.echo(f"republish: {mode}")


@compare_app.command("status")
def status(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False) -> None:
    """Label-free status for schedules and skills: enabled, approval date, VP page settings, team count."""
    cfg = _load(config, data, quiet=True)
    out = {"enabled": cfg.enabled, "approved_on": cfg.approved_on.isoformat() if cfg.approved_on else None,
           "vp_page": {"artifact_url": cfg.vp_page.artifact_url, "republish": cfg.vp_page.republish},
           "team_count": len(cfg.teams), "focus_set": bool(cfg.vp_page.focus)}
    if json_out:
        typer.echo(json.dumps(out, sort_keys=True))
    else:
        typer.echo(yaml.safe_dump(out, sort_keys=True).rstrip())


@compare_app.command("show-config")
def show_config(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), json_out: JsonOpt = False) -> None:
    """Show the comparison config (your own view: the only place labels appear)."""
    cfg = _load(config, data)
    dump = cfg.model_dump(mode="json")
    if json_out:
        typer.echo(json.dumps(dump, sort_keys=True))
    else:
        typer.echo(yaml.safe_dump(dump, sort_keys=False, allow_unicode=True).rstrip())


@compare_app.command("sync")
def sync(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), now: NowOpt = None,
         json_out: JsonOpt = False,
         detail: Annotated[bool, typer.Option(
             "--detail", help="Also show the raw error text (it can name repos; for em-compare-setup only).")] = False,
         full_history: Annotated[bool, typer.Option(
             "--full-history", help="Ignore the stored cursors and refetch the whole backfill window.")] = False) -> None:
    """Sync the comparison teams (read-only) into the separate, minimised comparison stores.
    Errors are shown as fixed categories only, unless --detail is given."""

    _load(config, data, quiet=True)  # a broken config fails loudly
    linear, github = tokens({"linear", "github"})
    try:
        res = compare_sync(config, data, now_or(now), linear, github, full_history=full_history)
    except CompareDisabled:
        typer.echo(json.dumps({"status": "disabled", "reason": DISABLED_REASON}, sort_keys=True)
                   if json_out else DISABLED_REASON)
        return
    keep = ("ok", "records", "error", "detail") if detail else ("ok", "records", "error")
    out = {key: {src: {k: r.get(k) for k in keep} for src, r in sources.items()} for key, sources in res.items()}
    if json_out:
        typer.echo(json.dumps(out, sort_keys=True))
        return
    typer.echo(f"compare sync: {len(out)} team(s)")
    for key, sources in out.items():
        for source, r in sources.items():
            text = ", ".join(f"{n} {k}" for k, n in r["records"].items()) if r["ok"] else r["error"]
            if detail and not r["ok"] and r.get("detail"):
                text += f": {r['detail']}"
            typer.echo(f"  {key} {source}: {'ok' if r['ok'] else 'failed'} ({text})")


def _our_team(config: Path, data: Path, team: str | None):
    teams = team_files(config, data, team)
    one_team(teams)
    return teams[0][1]


TeamOpt = Annotated[Optional[str], typer.Option("--team", help="Team key (needed when several are configured).")]


@compare_app.command("snapshot")
def snapshot(team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
             now: NowOpt = None, json_out: JsonOpt = False) -> None:
    """Store today's comparison (rounded company values only). A rerun on the same day replaces it."""
    from em.compare.report import write_snapshot
    from em.workweek import load_holidays
    from em.store.jsonl import JsonlStore

    _load(config, data, quiet=True)
    try:
        out = write_snapshot(JsonlStore(data), data, config, _our_team(config, data, team), now_or(now),
                             load_holidays(config, data))
    except (OSError, ValueError) as exc:
        _quiet_fail(exc)
    if json_out:
        typer.echo(json.dumps(out, sort_keys=True))
    elif out["status"] == "disabled":
        typer.echo(out["reason"])
    else:
        typer.echo(f"compare snapshot: {out['day']} ({out['metrics']} metrics)")


def _fmt(x) -> str:
    return "-" if x is None else f"{x:g}"


@compare_app.command("report")
def report(team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
           now: NowOpt = None, json_out: JsonOpt = False,
           fresh: Annotated[bool, typer.Option("--fresh", help="Recompute instead of reusing today's snapshot.")] = False,
           ) -> None:
    """Where we stand against the company range, and what to learn from it. No team is named."""
    from em.compare.report import build_report
    from em.workweek import load_holidays
    from em.store.jsonl import JsonlStore

    _load(config, data, quiet=True)
    try:
        rep = build_report(JsonlStore(data), data, config, _our_team(config, data, team), now_or(now),
                           load_holidays(config, data), reuse=not fresh)
    except (OSError, ValueError) as exc:
        _quiet_fail(exc)
    if json_out:
        typer.echo(json.dumps(rep, sort_keys=True))
        return
    if rep["status"] == "disabled":
        typer.echo(rep["reason"])
        for o in rep["ours"]:
            typer.echo(f"  {o['metric']}: {_fmt(o['ours'])}")
        return
    typer.echo(f"comparison for {rep['team']} (last {rep['window_weeks']} weeks)")
    dates = [f"{label} {rep[key]}" for label, key in (("data as of", "data_as_of"),
                                                       ("company data as of", "company_data_as_of")) if rep.get(key)]
    if dates:
        typer.echo("; ".join(dates))
    if rep.get("excluded_teams"):
        typer.echo(excluded_text(rep["excluded_teams"]))
    for a in rep["areas"]:
        typer.echo(a["area"])
        for m in a["metrics"]:
            rng = (f"company {_fmt(m['p25'])}-{_fmt(m['p75'])} (median {_fmt(m['median'])}, "
                   f"{m['n_teams']} teams), {m['position']}" if m["position"] else m["text"])
            typer.echo(f"  {m['metric']}: ours {_fmt(m['ours'])}; {rng}")
    for g in rep["gaps"]:
        typer.echo(f"gap: {g['metric']}: {g['why']} {g['practice']}")
    for d in rep["diverging"]:
        typer.echo(f"diverging: {d['metric']}: ours {d['our_trend']}, company {d['company_trend']}")


@compare_app.command("build-vp")
def build_vp(out: Annotated[Optional[Path], typer.Option("--out", help="Write the HTML page here.")] = None,
             team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
             now: NowOpt = None, json_out: JsonOpt = False) -> None:
    """Build the VP comparison page (with --json: print the model, write no file)."""
    from em.compare.vp_page import render_html, vp_model
    from em.pipeline import TeamSelectionError

    if out is None and not json_out:
        fail("pass --out FILE (or --json)")
    _load(config, data, quiet=True)
    try:
        model = vp_model(config, data, team, lambda: now_or(now)).model_dump()
    except TeamSelectionError as exc:
        fail(str(exc))
    except (OSError, ValueError) as exc:
        _quiet_fail(exc)
    if json_out:
        typer.echo(json.dumps(model, sort_keys=True, indent=2, ensure_ascii=False, default=lambda o: o.isoformat()))
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    from em.plan.published import page_urls
    out.write_text(render_html(model, page_urls(Path(config), Path(data))), encoding="utf-8")
    typer.echo(f"wrote {out}")
