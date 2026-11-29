"""Small structural guarantees from the final review: one home for team-selection messages, one
error-order mechanism for build-vp, no dict-returning VP builder."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from em import cliutil, pipeline
from em.compare import vp_page
from em.config import save_team
from em.pipeline import TeamSelectionError, select_team
from fixtures.synth import synth_config

ROOT = Path(__file__).resolve().parent.parent
MESSAGES = ("unknown team", "no team configured", "several teams configured")


def _strings(module) -> list[str]:
    return [n.value for n in ast.walk(ast.parse(inspect.getsource(module)))
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def test_team_selection_messages_live_in_one_place():
    for msg in MESSAGES:
        assert any(msg in s for s in _strings(pipeline)), msg
        assert not any(msg in s for s in _strings(cliutil)), msg


def _teams(tmp_path: Path, *keys: str) -> tuple[Path, Path]:
    config, data = tmp_path / "config", tmp_path / "data"
    (config / "teams").mkdir(parents=True)
    for k in keys:
        save_team(synth_config().model_copy(update={"key": k}), config / "teams" / f"{k}.yaml")
    return config, data


def test_select_team_and_cli_helpers_say_the_same(tmp_path, capsys):
    import typer
    for name, keys, team, msg in [("none", (), None, "no team configured: add a team with em-setup first"),
                                  ("several", ("a", "b"), None, "several teams configured; pass --team a | b"),
                                  ("unknown", ("a",), "zz", "unknown team: zz")]:
        config, data = _teams(tmp_path / name, *keys)
        with pytest.raises(TeamSelectionError) as exc:
            select_team(config, data, team)
        assert str(exc.value) == msg
        with pytest.raises(typer.Exit):
            cliutil.one_team(cliutil.team_files(config, data, team))
        assert capsys.readouterr().err == f"error: {msg}\n"
    config, data = _teams(tmp_path / "one", "a")
    assert select_team(config, data, None).key == "a"
    assert [t.key for _, t in cliutil.team_files(config, data, None)] == ["a"]


def test_vp_model_selects_the_team_before_calling_now(tmp_path):
    config, data = _teams(tmp_path, "a", "b")
    called = []
    with pytest.raises(TeamSelectionError):
        vp_page.vp_model(config, data, "zz", lambda: called.append(1))
    assert not called


def test_build_vp_cli_uses_the_callable_now():
    from em.compare import cli
    src = inspect.getsource(cli.build_vp)
    assert "lambda: now_or(now)" in src and "select_team" not in src


def test_no_dict_returning_vp_builder():
    assert not hasattr(vp_page, "build_vp_model")


def test_people_config_has_no_unused_import():
    import em.people.config as mod
    tree = ast.parse(inspect.getsource(mod))
    imported = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert imported - used - {"annotations"} == set()
