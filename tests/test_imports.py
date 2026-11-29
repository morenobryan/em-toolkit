"""Dependency hygiene: shared helpers live in neutral modules, not in another package's privates."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


def _module(path: Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _package(mod: str) -> str:
    """The package an importer or imported module belongs to: em.<pkg>, or em for top-level modules."""
    parts = mod.split(".")
    return ".".join(parts[:2]) if len(parts) > 2 else "em"


def _imports():
    for path in sorted((SRC / "em").rglob("*.py")):
        mod = _module(path)
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                yield mod, node.module, [a.name for a in node.names], node.lineno
            elif isinstance(node, ast.Import):
                for a in node.names:
                    yield mod, a.name, [], node.lineno


def test_no_cross_package_private_imports():
    bad = [f"{m}:{ln} imports {', '.join(n for n in names if n.startswith('_'))} from {target}"
           for m, target, names, ln in _imports()
           if target.startswith("em.") and _package(target) != _package(m)
           and any(n.startswith("_") for n in names)]
    assert not bad, "\n".join(bad)


def test_nothing_imports_em_cli():
    bad = [f"{m}:{ln}" for m, target, names, ln in _imports()
           if target == "em.cli" or (target == "em" and "cli" in names)]
    assert not bad, "\n".join(bad)


def test_workdays_module_is_gone():
    bad = [f"{m}:{ln}" for m, target, names, ln in _imports()
           if target == "em.ceremonies.workdays" or (target == "em.ceremonies" and "workdays" in names)]
    assert not bad, "\n".join(bad)
