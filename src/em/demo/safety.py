"""Folder-safety rules for `em demo generate`: never write into the real data repo, and never
replace a folder that is not an earlier demo sandbox."""

from __future__ import annotations

import os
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


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _overlaps(out: Path, protected: Path) -> bool:
    """Out is, is inside, or contains the data repo: by path, and by filesystem identity so a
    case-changed path on a case-insensitive filesystem cannot slip past."""
    if out == protected or protected in out.parents or out in protected.parents:
        return True
    for ancestor in (out, *out.parents):  # out is or is inside the data repo
        if ancestor.exists() and protected.exists() and _same(ancestor, protected):
            return True
    if out.exists():  # the data repo is inside out
        return any(_same(ancestor, out) for ancestor in (protected, *protected.parents) if ancestor.exists())
    return False


def prepare_target(out: Path, force: bool, config_dir: Path) -> Path:
    out = Path(out).expanduser().resolve()
    if out.is_file():
        raise DemoTargetError(f"{out} is a file: choose a folder")
    protected = protected_path(config_dir)
    if protected is not None and _overlaps(out, protected):
        raise DemoTargetError(f"{out} is the data repo, inside it or around it ({protected}): choose another folder")
    if out.exists() and any(out.iterdir()):
        if not (out / MARKER).exists():
            raise DemoTargetError(f"{out} is not a demo sandbox (no {MARKER}): choose an empty folder")
        if not force:
            raise DemoTargetError(f"{out} holds a demo sandbox: pass --force to replace it")
        entries = [out / n for n in OWNED if (out / n).exists() or (out / n).is_symlink()]
        for entry in entries:  # validate all before deleting any
            if entry.is_symlink() or out not in entry.resolve().parents:
                raise DemoTargetError(f"{entry} is a symlink or points outside {out}: not removing it")
        for entry in entries:
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
    out.mkdir(parents=True, exist_ok=True)
    atomic_write(out / MARKER, MARKER_TEXT)
    return out
