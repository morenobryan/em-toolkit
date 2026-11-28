"""`em person` settings commands: people config, role changes, levels and the peers switch.

Everything is written to the data repo only. `register` adds the commands to the existing group.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Optional

import typer
import yaml
from pydantic import TypeAdapter

from em.people.config import PeopleConfig, load_people, save_people, writable_people_path
from em.people.roles import LevelEntry, RoleChange
from em.plan.capacity_cli import TeamOpt, _team
from em.store.jsonl import JsonlStore

ConfigOpt = Annotated[Path, typer.Option("--config", help="Config directory.")]
DataOpt = Annotated[Path, typer.Option("--data", help="Data directory.")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Machine-readable output (sorted keys).")]


def _fail(msg: str, code: int = 1):
    typer.echo(f"error: {msg}", err=True)
    raise typer.Exit(code)


def _date(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        _fail(f"not a date (YYYY-MM-DD): {raw!r}")


def _load(config: Path, data: Path) -> PeopleConfig:
    try:
        return load_people(config, data)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _fail(str(exc))


def _save(cfg: PeopleConfig, updates: dict, data: Path) -> PeopleConfig:
    """Merge updates into the loaded config, validate, then write; a failure leaves the file untouched."""
    try:
        new = PeopleConfig.model_validate({**cfg.model_dump(mode="json"), **updates})
        save_people(new, writable_people_path(data))
    except (OSError, ValueError) as exc:  # pydantic's ValidationError is a ValueError
        _fail(str(exc))
    return new


def _parse_value(raw: str):
    if raw.strip().lower() in ("on", "off"):  # YAML would turn these into booleans
        return raw.strip().lower()
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError:
        return raw


def _set_path(tree: dict, key: str, value) -> None:
    parts = key.split(".")
    node = tree
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            _fail(f"unknown setting: {key}")
        node = nxt
    if parts[-1] not in node:
        _fail(f"unknown setting: {key}")
    node[parts[-1]] = value


def _get(tree: dict, key: str):
    for part in key.split("."):
        tree = tree[part]
    return tree


def _entry(identity: str, level: str, since: date | None) -> LevelEntry:
    identity = identity.strip()
    kind, _, ref = identity.partition(":")
    if kind not in ("github", "linear") or not ref:
        _fail(f"identity must be github:<login> or linear:<id>: {identity!r}")
    if not level.strip():
        _fail("level must not be empty")
    return LevelEntry(id=identity, identity=identity, level=level.strip(), since=since)


def register(person_app: typer.Typer) -> None:
    levels_app = typer.Typer(help="Engineer levels by identity (private data store).", no_args_is_help=True)
    peers_app = typer.Typer(help="Peer comparison switch (off until approved).", no_args_is_help=True)
    person_app.add_typer(levels_app, name="levels")
    person_app.add_typer(peers_app, name="peers")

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

    @person_app.command("role-change")
    def person_role_change(person: Annotated[str, typer.Argument(help="Person id from the team config.")],
                           on: Annotated[str, typer.Option("--on", help="Effective date (YYYY-MM-DD).")],
                           allocation: Annotated[Optional[float], typer.Option("--allocation", help="New allocation (0-1].")] = None,
                           level: Annotated[Optional[str], typer.Option("--level", help="New level.")] = None,
                           note: Annotated[str, typer.Option("--note", help="Free-text note.")] = "",
                           config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                           team: TeamOpt = None) -> None:
        """Record a change of allocation and/or level (data repo only)."""
        day = _date(on)
        if allocation is None and level is None:
            _fail("pass --allocation and/or --level")
        if allocation is not None and not 0 < allocation <= 1:
            _fail("allocation must be above 0 and at most 1")
        cfg = _team(config, data, team)
        if person not in {p.id for p in cfg.people}:
            _fail(f"unknown person: {person!r}")
        rec = RoleChange(id=f"{person}:{day}", person=person, on=day, allocation=allocation, level=level,
                         note=note, recorded_at=datetime.now(UTC))
        JsonlStore(data).upsert([rec])
        typer.echo(f"role change recorded for {person} on {day}")

    @levels_app.command("set")
    def levels_set(identity: Annotated[str, typer.Argument(help="github:<login> or linear:<id>.")],
                   level: Annotated[str, typer.Argument(help="Level name.")],
                   since: Annotated[Optional[str], typer.Option("--since", help="Since (YYYY-MM-DD).")] = None,
                   data: DataOpt = Path("data")) -> None:
        """Record one engineer's level by identity."""
        entry = _entry(identity, level, _date(since) if since else None)
        JsonlStore(data).upsert([entry])
        typer.echo(f"{entry.identity}: {entry.level}")

    @levels_app.command("import")
    def levels_import(file: Annotated[Path, typer.Option("--file", help="YAML or JSON list of {identity, level, since?}.")],
                      data: DataOpt = Path("data")) -> None:
        """Import levels from a file; existing identities are replaced."""
        try:
            raw = yaml.safe_load(Path(file).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            _fail(str(exc))
        if not isinstance(raw, list):
            _fail("the file must hold a list of {identity, level, since?}")
        entries = []
        for item in raw:
            if not isinstance(item, dict) or "identity" not in item or "level" not in item:
                _fail(f"each entry needs identity and level: {item!r}")
            try:
                since = TypeAdapter(date | None).validate_python(item.get("since"))
            except ValueError as exc:
                _fail(str(exc))
            entries.append(_entry(str(item["identity"]), str(item["level"]), since))
        JsonlStore(data).upsert(entries)
        typer.echo(f"imported {len(entries)} levels")

    @peers_app.command("enable")
    def peers_enable(approved_on: Annotated[Optional[str], typer.Option("--approved-on", help="Approval date (YYYY-MM-DD).")] = None,
                     note: Annotated[Optional[str], typer.Option("--note", help="Who approved it and how.")] = None,
                     config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        """Turn peer ranges on. Needs the approval date and a note."""
        if not approved_on or not note or not note.strip():
            _fail("--approved-on and --note are both required")
        cfg = _load(config, data)
        peers = {**cfg.peers.model_dump(mode="json"), "enabled": True,
                 "approved_on": str(_date(approved_on)), "approval_note": note.strip()}
        _save(cfg, {"peers": peers}, data)
        typer.echo("peers: enabled")

    @peers_app.command("disable")
    def peers_disable(config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        """Turn peer ranges off (the approval record is kept)."""
        cfg = _load(config, data)
        _save(cfg, {"peers": {**cfg.peers.model_dump(mode="json"), "enabled": False}}, data)
        typer.echo("peers: disabled")
