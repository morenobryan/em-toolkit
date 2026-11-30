"""`em person` settings commands: people config, role changes, levels and the peers switch.

Everything is written to the data repo only. `register` adds the commands to the existing group.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Annotated, Optional, get_args
from zoneinfo import ZoneInfo

import typer
import yaml
from pydantic import TypeAdapter

from em.cliutil import ConfigOpt, DataOpt, JsonOpt, NowOpt, TeamOpt, fail, now_or, parse_date, pick_team
from em.compute import build_context
from em.model import TimeOffCoverage
from em.people.config import PeopleConfig, load_people, save_people, writable_people_path
from em.people.evidence import EvidenceEntry, Status, add_manual, forget, get, import_entries, set_status
from em.people.finders import find_evidence
from em.people.packet import packet
from em.people.peers import DISABLED_REASON, PeersDisabled, compare, peer_sync, peers_store
from em.people.roles import LevelEntry, RoleChange, normalised_levels, normalize_identity, repair_levels
from em.people.slipping import signals, slipping, slipping_dict
from em.people.stuck import StuckIssue, person_status, stuck_issues, waiting_issues
from em.pipeline import data_as_of, load_config
from em.plan.timeoff import active_time_off
from em.runlog import last_success
from em.sources.github import GitHubClient
from em.sources.linear import LinearClient
from em.store.jsonl import JsonlStore
from em.team import members_on
from em.yamlio import safe_load
from em.workweek import load_holidays

EVIDENCE_STATUSES = get_args(Status)


def _load(config: Path, data: Path) -> PeopleConfig:
    try:
        return load_people(config, data)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        fail(str(exc))


def _save(cfg: PeopleConfig, updates: dict, data: Path) -> PeopleConfig:
    """Merge updates into the loaded config, validate, then write; a failure leaves the file untouched."""
    try:
        new = PeopleConfig.model_validate({**cfg.model_dump(mode="json"), **updates})
        save_people(new, writable_people_path(data))
    except (OSError, ValueError) as exc:  # pydantic's ValidationError is a ValueError
        fail(str(exc))
    return new


def _parse_value(raw: str):
    if raw.strip().lower() in ("on", "off"):  # YAML would turn these into booleans
        return raw.strip().lower()
    try:
        return safe_load(raw)
    except yaml.YAMLError:
        return raw


def _set_path(tree: dict, key: str, value) -> None:
    parts = key.split(".")
    node = tree
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            fail(f"unknown setting: {key}")
        node = nxt
    if parts[-1] not in node:
        fail(f"unknown setting: {key}")
    node[parts[-1]] = value


def _get(tree: dict, key: str):
    for part in key.split("."):
        tree = tree[part]
    return tree


def _identity(raw: str) -> str:
    """The stored form of github:<login> or linear:<id>; fails otherwise."""
    try:
        return normalize_identity(raw)
    except ValueError as exc:
        fail(str(exc))


def _entry(identity: str, level: str, since: date | None) -> LevelEntry:
    identity = _identity(identity)
    if not level.strip():
        fail("level must not be empty")
    return LevelEntry(id=identity, identity=identity, level=level.strip(), since=since)


def _stuck_text(s: dict) -> list[str]:
    basis = "all sizes" if s["usual_basis"] == "all_sizes" else "same size"
    synced = next((c for c in s["context"] if c.startswith("data last synced")), None)
    quiet = "quiet days unknown (" + synced + ")" if s["quiet_days"] is None and synced else f"{s['quiet_days']} quiet working days"
    if not s["movement_known"]:
        moved = "last attributable movement unknown"
    elif s["last_movement"] is None:
        moved = f"no movement by the assignee yet ({quiet})"
    else:
        moved = f"last movement {s['last_movement']} ({quiet})"
    lines = [f"{s['key']}  {s['title']}  [{s['person']}]  {s['level']}",
             f"  in progress {s['calendar_days_in_progress']:.1f} calendar days vs usual {s['usual_days']:.1f} "
             f"calendar days (P85, {basis}); {s['days_in_progress']} working days so far",
             f"  {moved}"]
    lines += [f"  - {c}" for c in s["context"] if c != "last attributable movement unknown"]
    if not s.get("comment_data", True):
        lines.append("  - no comment data")
    lines.append(f"  ask: {s['question']}")
    return lines


def _stuck_dict(s: StuckIssue) -> dict:
    out = asdict(s)
    out["last_movement"] = s.last_movement.isoformat() if s.last_movement else None
    return out


def _inputs(config: Path, data: Path, team: str | None, person: str | None, now: str | None):
    """(ctx, store, people config, holidays, time off) for the signal commands; fails on an unknown person."""
    team_cfg = pick_team(config, data, team)
    if person is not None and person not in {p.id for p in team_cfg.people}:
        fail(f"unknown person: {person!r}")
    cfg = _load(config, data)
    try:
        _, catalogue, _ = load_config(config, data)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        fail(str(exc))
    store = JsonlStore(data)
    holidays = load_holidays(config, data)
    ctx = build_context(store, team_cfg, catalogue, now_or(now), data_as_of(last_success(store)), holidays)
    return ctx, store, cfg, holidays, active_time_off(store)


def _slipping_text(s: dict) -> list[str]:
    if s["status"] not in ("ok", "stale_data", "not_enough_time_off_data", "not_enough_history",
                           "not_enough_available_weeks"):
        return [f"{s['person']}: {s['status']} (no signal)"]
    facts = s["facts"]
    head = {"ok": "worth asking about: output below the usual" if s["firing"] else "no slipping signal",
            "not_enough_time_off_data": "not enough time-off data to judge (no signal)",
            "not_enough_history": "not enough history (no signal)",
            "stale_data": "data not synced recently enough to judge (no signal)",
            "not_enough_available_weeks": f"{s['reason']} (no signal)"}[s["status"]]
    lines = [f"{s['person']}: {head}", f"  {facts}"]
    if s["rule"]:
        lines.append(f"  rule: {s['rule']}")
    for w in s["window"]:
        value = "excluded" if w["value"] is None else f"{w['value']:.3g}"
        note = f" ({w['reason']})" if w["reason"] else ""
        lines.append(f"  {w['week']}: {value}, availability {w['availability']:.2g}{note}")
    lines += [f"  - {c}" for c in s["context"]]
    if s["question"]:
        lines.append(f"  ask: {s['question']}")
    return lines


def _review(data: Path, entry_id: str, status: str | None, now: str | None, theme: str | None = None,
            note: str | None = None) -> EvidenceEntry:
    store = JsonlStore(data)
    try:
        current = get(store, entry_id)
        return set_status(store, entry_id, status or current.status, now_or(now), theme=theme, note=note)
    except KeyError:
        fail(f"no evidence entry {entry_id!r}")
    except ValueError as exc:
        fail(str(exc))


def _evidence_text(e: EvidenceEntry) -> str:
    return f"{e.id}  {e.person}  {e.date}  {e.status}  {e.theme}  {e.title}  {e.link}"


def _disabled(person: str | None, json_out: bool) -> None:
    out = {"status": "disabled", "reason": DISABLED_REASON, **({"person": person} if person else {})}
    if json_out:
        typer.echo(json.dumps(out, sort_keys=True))
    else:
        typer.echo(f"peers: disabled. {DISABLED_REASON}")


def _compare_text(out: dict) -> list[str]:
    if out["status"] != "ok":
        return [f"{out['person']}: {out['status']} (no comparison)", out["caveat"]]
    lines = [f"{out['person']} against engineers at {out['level']}, "
             f"{out['window']['from']} to {out['window']['to']}:"]
    for m, r in out["measures"].items():
        if r["status"] == "ok":
            adj = "" if r["adjusted"] else ", not adjusted for availability"
            lines.append(f"  {m}: {r['position']} the usual range ({r['n_peers']} engineers, {r['weeks']} weeks{adj})")
        elif r["status"] == "not_enough_peers":
            lines.append(f"  {m}: not enough peers at this level ({r['detail']})")
        else:
            lines.append(f"  {m}: not enough data for {out['person']} ({r['n_peers']} engineers, {r['weeks']} weeks)")
    if out.get("note"):
        lines.append(out["note"])
    lines.append(out["caveat"])
    return lines


def _packet_text(p: dict) -> list[str]:
    synced = "data never synced" if p["data_as_of"] == "never" else f"data synced up to {p['data_as_of']}"
    lines = [f"{p['person']}: {p['range']['from']} to {p['range']['to']} ({synced})",
             "Evidence (accepted):"]
    for theme, items in p["evidence"].items():
        lines.append(f"  {theme}: {len(items)}")
        lines += [f"    {e['date']}  {e['title']}  {e['link']}" for e in items]
    lines.append("Output per available week:")
    for q in p["output"]:
        m, b = q["median_per_available_week"], q["baseline_median"]
        left = [f"{q[k]} {label}" for k, label in (("ramp_weeks", "ramp-up"), ("unknown_weeks", "unknown-availability"),
                                                      ("stale_weeks", "not-yet-synced"))
                if q.get(k)]
        lines.append(f"  {q['quarter']}: {q['unit']} median {'n/a' if m is None else f'{m:g}'} over {q['weeks']} weeks, "
                     f"baseline {'n/a' if b is None else f'{b:g}'}"
                     + (f" (left out: {', '.join(left)} weeks)" if left else ""))
    if p["peers"]["status"] == "disabled":
        lines.append(f"Peers: disabled. {p['peers']['reason']}")
    else:
        lines += ["Peers:", *_compare_text(p["peers"])]
    c = p["context"]
    lines.append(f"Time off: {c['time_off_days']:g} days. Ramp: {c['ramp']['start']} to {c['ramp']['end']}.")
    lines += [f"Role change {r['on']}: allocation {r['allocation']}, level {r['level']}" for r in c["role_changes"]]
    return lines


def register(person_app: typer.Typer) -> None:
    levels_app = typer.Typer(help="Engineer levels by identity (private data store).", no_args_is_help=True)
    peers_app = typer.Typer(help="Peer-level ranges for calibration (off until approved).", no_args_is_help=True)
    evidence_app = typer.Typer(help="Private evidence log for calibration (data repo only).", no_args_is_help=True)
    person_app.add_typer(levels_app, name="levels")
    person_app.add_typer(peers_app, name="peers")
    person_app.add_typer(evidence_app, name="evidence")

    @evidence_app.command("find")
    def evidence_find(team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                      now: NowOpt = None) -> None:
        """Run the enabled evidence finders; new items land as suggestions."""
        ctx, store, cfg, _, _ = _inputs(config, data, team, None, now)
        token = os.environ.get("GITHUB_TOKEN")
        out = find_evidence(ctx, store, cfg, ctx.now, client=GitHubClient(token) if token else None)
        for source, n in out["added"].items():
            typer.echo(f"{source}: {n} new")
        for source, reason in out["skipped"].items():
            typer.echo(f"{source}: skipped ({reason})")
        if out["errors"]:
            n = len(out["errors"])
            typer.echo(f"cross_team_reviews: {n} {'person' if n == 1 else 'people'} not searched; "
                       "retried on the next run")

    @evidence_app.command("list")
    def evidence_list(person: Annotated[Optional[str], typer.Option("--person", help="Person id.")] = None,
                      status: Annotated[Optional[str], typer.Option("--status", help="suggested, accepted or dismissed.")] = None,
                      data: DataOpt = Path("data"), json_out: JsonOpt = False) -> None:
        """List evidence entries, by person then date."""
        if status is not None and status not in EVIDENCE_STATUSES:
            fail(f"--status must be one of {', '.join(EVIDENCE_STATUSES)}")
        rows = [e for e in JsonlStore(data).load(EvidenceEntry)
                if (person is None or e.person == person) and (status is None or e.status == status)]
        rows.sort(key=lambda e: (e.person, e.date, e.id))
        if json_out:
            typer.echo(json.dumps([e.model_dump(mode="json") for e in rows], sort_keys=True, indent=2,
                                  ensure_ascii=False))
            return
        if not rows:
            typer.echo("no evidence entries")
        for e in rows:
            typer.echo(_evidence_text(e))

    @evidence_app.command("accept")
    def evidence_accept(entry_id: Annotated[str, typer.Argument(metavar="ID")], data: DataOpt = Path("data"),
                        now: NowOpt = None) -> None:
        """Accept a suggested entry."""
        typer.echo(f"accepted: {_review(data, entry_id, 'accepted', now).id}")

    @evidence_app.command("dismiss")
    def evidence_dismiss(entry_id: Annotated[str, typer.Argument(metavar="ID")], data: DataOpt = Path("data"),
                         now: NowOpt = None) -> None:
        """Dismiss an entry; finders never bring it back."""
        typer.echo(f"dismissed: {_review(data, entry_id, 'dismissed', now).id}")

    @evidence_app.command("edit")
    def evidence_edit(entry_id: Annotated[str, typer.Argument(metavar="ID")],
                      theme: Annotated[Optional[str], typer.Option("--theme", help="delivery, leadership, collaboration or growth.")] = None,
                      note: Annotated[Optional[str], typer.Option("--note", help="Bryan's note.")] = None,
                      data: DataOpt = Path("data"), now: NowOpt = None) -> None:
        """Change an entry's theme or note (its status is kept)."""
        if theme is None and note is None:
            fail("pass --theme and/or --note")
        e = _review(data, entry_id, None, now, theme=theme, note=note)
        typer.echo(_evidence_text(e))

    @evidence_app.command("add")
    def evidence_add(person: Annotated[str, typer.Option("--person", help="Person id from the team config.")],
                     on: Annotated[str, typer.Option("--date", help="Date (YYYY-MM-DD).")],
                     theme: Annotated[str, typer.Option("--theme", help="delivery, leadership, collaboration or growth.")],
                     title: Annotated[str, typer.Option("--title", help="One line, at most 120 characters.")],
                     link: Annotated[str, typer.Option("--link", help="Link to the work or the private note.")],
                     team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                     now: NowOpt = None) -> None:
        """Record evidence Bryan states himself; it lands accepted."""
        day = parse_date(on)
        if person not in {p.id for p in pick_team(config, data, team).people}:
            fail(f"unknown person: {person!r}")
        try:
            e = add_manual(JsonlStore(data), person, day, theme, title, link, accepted=True, now=now_or(now))
        except ValueError as exc:
            fail(str(exc))
        typer.echo(f"accepted: {e.id}")

    @evidence_app.command("import")
    def evidence_import(file: Annotated[Path, typer.Option("--file", help="JSON list of {person, date, theme, title, link, source_ref}.")],
                        source: Annotated[str, typer.Option("--source", help="design_docs or manual.")],
                        team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                        now: NowOpt = None) -> None:
        """Import entries as suggestions (no quotes: title, theme and link only)."""
        if source not in ("design_docs", "manual"):
            fail("--source must be design_docs or manual")
        if _load(config, data).evidence.sources.get(source) != "on":
            fail(f"evidence source {source} is off")
        team_cfg = pick_team(config, data, team)
        today = now_or(now).astimezone(ZoneInfo(team_cfg.timezone)).date()
        people = {p.id for p in team_cfg.people}
        members = {p.id for p in members_on(team_cfg, today)}
        try:
            out = import_entries(JsonlStore(data), file, source, now_or(now), people=people,  # type: ignore[arg-type]
                                 members=members)
        except ValueError as exc:
            fail(str(exc))
        typer.echo(f"imported {out['imported']} new suggestions")
        if out["skipped_forgotten"]:
            typer.echo(f"{out['skipped_forgotten']} skipped (dated on or before a forget date)")
        if out["skipped_not_member"]:
            typer.echo(f"{out['skipped_not_member']} skipped (not a current member)")
        if out["skipped_existing"]:
            typer.echo(f"{out['skipped_existing']} skipped (already stored)")

    @person_app.command("forget")
    def person_forget(person: Annotated[str, typer.Argument(help="Person id.")],
                      yes: Annotated[bool, typer.Option("--yes", help="Confirm the deletion.")] = False,
                      identity: Annotated[Optional[list[str]], typer.Option(
                          "--identity", help="Extra github:<login> or linear:<id> whose levels to remove "
                                             "(repeatable; for people no longer in the team config).")] = None,
                      team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                      now: NowOpt = None) -> None:
        """Delete a person's evidence, role changes, time-off coverage, time-off records and levels from the current data."""
        if not yes:
            fail("this deletes the person's records; pass --yes to confirm")
        team_cfg = pick_team(config, data, team)
        today = now_or(now).astimezone(ZoneInfo(team_cfg.timezone)).date()
        match = next((p for p in team_cfg.people if p.id == person), None)
        identities = [] if match is None else [
            *([_identity(f"github:{match.github}")] if match.github else []),
            *([_identity(f"linear:{match.linear_id}")] if match.linear_id else [])]
        identities += [_identity(i) for i in identity or []]
        out = forget(JsonlStore(data), person, identities, today=today)
        typer.echo(f"{person}: removed {out['evidence']} evidence, {out['role_changes']} role changes, "
                   f"{out['time_off_coverage']} time-off coverage, {out['time_off']} time-off records, "
                   f"{out['levels']} levels")
        if match is None and not identity:
            typer.echo("note: not in the team config, so levels (kept by identity) were not matched; "
                       "pass --identity to remove them")
        typer.echo(out["warning"])
        if match is not None and match.team_start <= today and (match.team_end is None or match.team_end >= today):
            typer.echo(f"{person} is still on the team; evidence after today will be collected again. "
                       "Turn evidence sources off or remove them from the team config to stop.")

    @person_app.command("set")
    def person_set(key: Annotated[str, typer.Argument(help="Dotted key, e.g. slipping.window_weeks.")],
                   value: Annotated[str, typer.Argument(help="New value (YAML syntax for lists).")],
                   config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        """Set one people-signals setting (data repo only)."""
        cfg = _load(config, data)
        tree = cfg.model_dump(mode="json")
        _set_path(tree, key, _parse_value(value))
        new = _save(cfg, tree, data)
        typer.echo(f"{key}: {json.dumps(_get(new.model_dump(mode='json'), key))}")

    @person_app.command("show-config")
    def person_show_config(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                           json_out: JsonOpt = False) -> None:
        """Show the people-signals settings."""
        out = _load(config, data).model_dump(mode="json")
        if json_out:
            typer.echo(json.dumps(out, sort_keys=True))
        else:
            typer.echo(yaml.safe_dump(out, sort_keys=False, allow_unicode=True).rstrip())

    @person_app.command("stuck")
    def person_stuck(person: Annotated[Optional[str], typer.Option("--person", help="Person id from the team config.")] = None,
                     team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                     now: NowOpt = None, json_out: JsonOpt = False) -> None:
        """Open issues in progress much longer than usual for their size (private 1:1 prep)."""
        ctx, store, cfg, holidays, time_off = _inputs(config, data, team, person, now)
        items = [_stuck_dict(s) for s in stuck_issues(ctx, store, cfg, holidays, time_off, person,
                                                      coverage=store.load(TimeOffCoverage))]
        waiting = [asdict(w) for w in waiting_issues(ctx, store, cfg, holidays, time_off, person)]
        out: dict = {"stuck": items, "waiting": waiting}
        if person is not None:
            out = {"person": person, "status": person_status(ctx, person), **out}
        if json_out:
            typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False))
            return
        if person is not None and out["status"] != "ok":
            typer.echo(f"{person}: {out['status']} (no signal)")
            return
        if not items:
            typer.echo("no stuck work")
        for s in items:
            typer.echo("\n".join(_stuck_text(s)))
        if waiting:
            typer.echo("Waiting (context only, no signal):")
            for w in waiting:
                typer.echo(f"  {w['key']}  {w['title']}  [{w['person']}]  {w['state']}, "
                           f"{w['days_in_progress']} working days in progress")

    @person_app.command("slipping")
    def person_slipping(person: Annotated[str, typer.Option("--person", help="Person id from the team config.")],
                        team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                        now: NowOpt = None, json_out: JsonOpt = False) -> None:
        """A sustained drop in output against the person's own normal (private 1:1 prep)."""
        ctx, store, cfg, holidays, time_off = _inputs(config, data, team, person, now)
        out = slipping_dict(slipping(ctx, store, cfg, person, holidays, time_off,
                                     store.load(TimeOffCoverage), store.load(RoleChange)))
        if json_out:
            typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False))
            return
        typer.echo("\n".join(_slipping_text(out)))

    @person_app.command("signals")
    def person_signals(person: Annotated[str, typer.Option("--person", help="Person id from the team config.")],
                       team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                       now: NowOpt = None, json_out: JsonOpt = False) -> None:
        """Stuck work, waiting work and slipping output for one person (private 1:1 prep)."""
        ctx, store, cfg, holidays, time_off = _inputs(config, data, team, person, now)
        out = signals(ctx, store, cfg, person, holidays, time_off,
                      store.load(TimeOffCoverage), store.load(RoleChange))
        if json_out:
            typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False))
            return
        if not out["stuck"]:
            typer.echo("no stuck work")
        for s in out["stuck"]:
            typer.echo("\n".join(_stuck_text(s)))
        if out["waiting"]:
            typer.echo("Waiting (context only, no signal):")
            for w in out["waiting"]:
                typer.echo(f"  {w['key']}  {w['title']}  {w['state']}, {w['days_in_progress']} working days in progress")
        typer.echo("\n".join(_slipping_text(out["slipping"])))

    @person_app.command("packet")
    def person_packet(person: Annotated[str, typer.Option("--person", help="Person id from the team config.")],
                      start: Annotated[str, typer.Option("--from", help="First day (YYYY-MM-DD).")],
                      end: Annotated[str, typer.Option("--to", help="Last day (YYYY-MM-DD).")],
                      team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                      now: NowOpt = None, json_out: JsonOpt = False) -> None:
        """Facts for one person's private calibration packet: accepted evidence, output, peers, context."""
        first, last = parse_date(start), parse_date(end)
        if last < first:
            fail("--to is before --from")
        ctx, store, cfg, holidays, time_off = _inputs(config, data, team, person, now)
        out = packet(ctx, store, cfg, person, first, last, peers_store(data), holidays, time_off,
                     store.load(TimeOffCoverage), store.load(RoleChange))
        if json_out:
            typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False))
            return
        typer.echo("\n".join(_packet_text(out)))

    @person_app.command("role-change")
    def person_role_change(person: Annotated[str, typer.Argument(help="Person id from the team config.")],
                           on: Annotated[str, typer.Option("--on", help="Effective date (YYYY-MM-DD).")],
                           allocation: Annotated[Optional[float], typer.Option("--allocation", help="New allocation (0-1].")] = None,
                           level: Annotated[Optional[str], typer.Option("--level", help="New level.")] = None,
                           note: Annotated[str, typer.Option("--note", help="Free-text note.")] = "",
                           config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                           team: TeamOpt = None, now: NowOpt = None) -> None:
        """Record a change of allocation and/or level (data repo only)."""
        day = parse_date(on)
        if allocation is None and level is None:
            fail("pass --allocation and/or --level")
        if allocation is not None and not 0 < allocation <= 1:
            fail("allocation must be above 0 and at most 1")
        cfg = pick_team(config, data, team)
        if person not in {p.id for p in cfg.people}:
            fail(f"unknown person: {person!r}")
        rec = RoleChange(id=f"{person}:{day}", person=person, on=day, allocation=allocation, level=level,
                         note=note, recorded_at=now_or(now))
        JsonlStore(data).upsert([rec])
        typer.echo(f"role change recorded for {person} on {day}")

    @levels_app.command("set")
    def levels_set(identity: Annotated[str, typer.Argument(help="github:<login> or linear:<id>.")],
                   level: Annotated[str, typer.Argument(help="Level name.")],
                   since: Annotated[Optional[str], typer.Option("--since", help="Since (YYYY-MM-DD).")] = None,
                   data: DataOpt = Path("data")) -> None:
        """Record one engineer's level by identity."""
        entry = _entry(identity, level, parse_date(since) if since else None)
        store = JsonlStore(data)
        repair_levels(store)  # normalise what an older version stored
        store.upsert([entry])
        typer.echo(f"{entry.identity}: {entry.level}")

    @levels_app.command("remove")
    def levels_remove(identity: Annotated[str, typer.Argument(help="github:<login> or linear:<id>.")],
                      data: DataOpt = Path("data")) -> None:
        """Remove one engineer's level by identity (also for people no longer in the team config)."""
        ident = _identity(identity)
        store = JsonlStore(data)
        if not store.delete(LevelEntry, [lv.id for lv in repair_levels(store) if lv.identity == ident]):
            fail(f"no level recorded for {ident}")
        typer.echo(f"{ident}: removed")

    @levels_app.command("import")
    def levels_import(file: Annotated[Path, typer.Option("--file", help="YAML or JSON list of {identity, level, since?}.")],
                      data: DataOpt = Path("data")) -> None:
        """Import levels from a file; existing identities are replaced."""
        try:
            raw = safe_load(Path(file).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            fail(str(exc))
        if not isinstance(raw, list):
            fail("the file must hold a list of {identity, level, since?}")
        entries = []
        for item in raw:
            if not isinstance(item, dict) or "identity" not in item or "level" not in item:
                fail(f"each entry needs identity and level: {item!r}")
            try:
                since = TypeAdapter(date | None).validate_python(item.get("since"))
            except ValueError as exc:
                fail(str(exc))
            entries.append(_entry(str(item["identity"]), str(item["level"]), since))
        store = JsonlStore(data)
        repair_levels(store)
        store.upsert({e.id: e for e in entries}.values())  # the same identity twice: the later row wins
        typer.echo(f"imported {len(entries)} levels")

    @peers_app.command("enable")
    def peers_enable(approved_on: Annotated[Optional[str], typer.Option("--approved-on", help="Approval date (YYYY-MM-DD).")] = None,
                     note: Annotated[Optional[str], typer.Option("--note", help="Who approved it and how.")] = None,
                     config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        """Turn peer ranges on. Needs the approval date and a note."""
        if not approved_on or not note or not note.strip():
            fail("--approved-on and --note are both required")
        cfg = _load(config, data)
        peers = {**cfg.peers.model_dump(mode="json"), "enabled": True,
                 "approved_on": str(parse_date(approved_on)), "approval_note": note.strip()}
        _save(cfg, {"peers": peers}, data)
        typer.echo("peers: enabled")

    @peers_app.command("sync")
    def peers_sync(config: ConfigOpt = Path("config"), data: DataOpt = Path("data"), now: NowOpt = None,
                   json_out: JsonOpt = False,
                   detail: Annotated[bool, typer.Option(
                       "--detail", help="Also show the raw error text (it can name other teams and repos; "
                                        "never in an unattended run).")] = False) -> None:
        """Sync the approved peer teams and repos (read-only) into the separate peer store."""
        # Exits 1 when every source failed and 2 when some did; errors are fixed categories unless --detail.
        if not _load(config, data).peers.enabled:  # nothing is read or built while off
            _disabled(None, json_out)
            return
        linear, github = os.environ.get("LINEAR_API_KEY"), os.environ.get("GITHUB_TOKEN")
        try:
            out = peer_sync(config, data, now_or(now), LinearClient(linear) if linear else None,
                            GitHubClient(github) if github else None)
        except PeersDisabled:
            _disabled(None, json_out)
            return
        keep = ("ok", "records", "error", "detail") if detail else ("ok", "records", "error")
        shown = {**out, "sources": {src: {k: r.get(k) for k in keep} for src, r in out["sources"].items()}}
        if json_out:
            typer.echo(json.dumps(shown, sort_keys=True))
        else:
            typer.echo(f"peers sync: {out['status']}")
            for source, r in shown["sources"].items():
                text = ", ".join(f"{n} {k}" for k, n in sorted(r["records"].items())) if r["ok"] else r["error"]
                if detail and not r["ok"] and r.get("detail"):
                    text += f": {r['detail']}"
                typer.echo(f"  {source}: {'ok' if r['ok'] else 'failed'} ({text})")
        if out["status"] != "ok":
            raise typer.Exit(1 if out["status"] == "failed" else 2)

    @peers_app.command("compare")
    def peers_compare(person: Annotated[str, typer.Option("--person", help="Person id from the team config.")],
                      team: TeamOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                      now: NowOpt = None, json_out: JsonOpt = False) -> None:
        """Where a report sits against their level's usual range: within, above or below (no peer names or values)."""
        cfg = _load(config, data)
        if not cfg.peers.enabled:
            _disabled(person, json_out)
            return
        team_cfg = pick_team(config, data, team)
        if person not in {p.id for p in team_cfg.people}:
            fail(f"unknown person: {person!r}")
        store = JsonlStore(data)
        out = compare(person, peers_store(data), store, team_cfg, cfg, normalised_levels(store), now_or(now),
                      load_holidays(config, data))
        if json_out:
            typer.echo(json.dumps(out, sort_keys=True, indent=2, ensure_ascii=False))
            return
        typer.echo("\n".join(_compare_text(out)))

    @peers_app.command("disable")
    def peers_disable(config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        """Turn peer ranges off (the approval record is kept)."""
        cfg = _load(config, data)
        _save(cfg, {"peers": {**cfg.peers.model_dump(mode="json"), "enabled": False}}, data)
        typer.echo("peers: disabled")
