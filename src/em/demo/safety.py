"""Folder-safety rules for `em demo generate`: never write into the real data repo, and never
replace a folder that is not an earlier demo sandbox."""

from __future__ import annotations

import shutil
from pathlib import Path

from pydantic import ValidationError
from yaml import YAMLError

from em.config import load_storage
from em.store.jsonl import atomic_write

MARKER = ".em-demo"
MARKER_TEXT = "em demo sandbox: safe to delete\n"
OWNED = ("config", "data", "TOUR.md")


class DemoTargetError(ValueError):
    """The message is what the CLI prints."""


def protected_path(config_dir: Path) -> Path | None:
    """The data repo's `local_path` from <config_dir>/storage.yaml, resolved; None without the file."""
    path = Path(config_dir) / "storage.yaml"
    if not path.exists():
        return None
    try:
        local = load_storage(path).local_path
    except (OSError, YAMLError, ValidationError, ValueError) as exc:
        raise DemoTargetError(f"cannot read {path} to find the data repo to protect: {exc}") from exc
    return local.expanduser().resolve()


def prepare_target(out: Path, force: bool, config_dir: Path) -> Path:
    out = Path(out).expanduser().resolve()
    if out.is_file():
        raise DemoTargetError(f"{out} is a file: choose a folder")
    protected = protected_path(config_dir)
    if protected is not None and (out == protected or protected in out.parents):
        raise DemoTargetError(f"{out} is the data repo or inside it ({protected}): choose another folder")
    if out.exists() and any(out.iterdir()):
        if not (out / MARKER).exists():
            raise DemoTargetError(f"{out} is not a demo sandbox (no {MARKER}): choose an empty folder")
        if not force:
            raise DemoTargetError(f"{out} holds a demo sandbox: pass --force to replace it")
        for name in OWNED:
            entry = out / name
            if not (entry.exists() or entry.is_symlink()):
                continue
            if entry.is_symlink() or out not in entry.resolve().parents:
                raise DemoTargetError(f"{entry} is a symlink or points outside {out}: not removing it")
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
    out.mkdir(parents=True, exist_ok=True)
    atomic_write(out / MARKER, MARKER_TEXT)
    return out
