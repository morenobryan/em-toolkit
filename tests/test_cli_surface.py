"""Pins the whole `em` command surface (paths, help, params) against tests/fixtures/cli_surface.json.

Moving a command between modules must not change it. Regenerate the fixture only for a deliberate
CLI change, never to make a refactor pass."""

import json
from pathlib import Path

import typer

from em.cli import app

FIXTURE = Path(__file__).parent / "fixtures" / "cli_surface.json"


def _walk(cmd, path):
    out = {}
    params = [{"name": p.name, "opts": list(p.opts), "req": p.required, "help": getattr(p, "help", None),
               "default": repr(p.default)} for p in cmd.params]
    out[" ".join(path) or "<root>"] = {"help": cmd.help, "params": params}
    for name, sub in sorted(getattr(cmd, "commands", {}).items()):
        out.update(_walk(sub, [*path, name]))
    return out


def test_cli_surface_is_unchanged():
    actual = _walk(typer.main.get_command(app), [])
    expected = json.loads(FIXTURE.read_text())
    assert sorted(actual) == sorted(expected), "command paths changed"
    for path, spec in expected.items():
        assert actual[path] == spec, path
