"""Module boundaries: privacy tiers and layering, enforced on the real import graph.

Tiers (see docs/architecture.md): core never reaches the private tier, features or a CLI;
shareable modules never reach the private tier, even through another module they import.
Every import counts, including function-level ones, relative ones and `from em import x`.
"""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"

CORE = {"model", "store", "sources", "config", "periods", "calendar", "stats", "metrics", "compute",
        "team", "query", "runlog", "datarepo", "detect", "yamlio", "render", "public", "publish",
        "approval", "cliutil", "pipeline", "workweek",
        "dashboard_config", "staleness"}
PRIVATE = {"people", "health", "ceremonies"}
FEATURES = {"plan", "compare"}
# Composition roots wire everything together, so they may import anything.
ROOTS = {"em", "em.cli", "em.shareable", "em.data_cli"}
SHAREABLE = {"em.compare.vp_page", "em.plan.track"}

# Allowed exceptions as (importer, imported): reason. Keep empty unless unavoidable.
EXCEPTIONS: dict[tuple[str, str], str] = {}


def _module(path: Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


@cache
def _modules() -> dict[str, Path]:
    return {_module(p): p for p in sorted((SRC / "em").rglob("*.py"))}


def _top(mod: str) -> str:
    parts = mod.split(".")
    return parts[1] if len(parts) > 1 else ""


def _is_cli(mod: str) -> bool:
    return mod == "em.cli" or mod.endswith(".cli") or mod == "em.data_cli" or mod.endswith("_cli")


def _with_parents(mod: str) -> set[str]:
    """Importing em.a.b also runs em.a's __init__, so it counts as importing em.a too."""
    parts = mod.split(".")
    return {".".join(parts[:i]) for i in range(2, len(parts) + 1)}


@cache
def _edges() -> dict[str, list[tuple[str, int]]]:
    mods = _modules()
    graph: dict[str, list[tuple[str, int]]] = {}
    for mod, path in mods.items():
        is_pkg = path.name == "__init__.py"
        pkg = mod if is_pkg else mod.rpartition(".")[0]
        out: list[tuple[str, int]] = []
        for node in ast.walk(ast.parse(path.read_text())):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    anchor = pkg.split(".")
                    anchor = anchor[: len(anchor) - (node.level - 1)]
                    base = ".".join(anchor + ([node.module] if node.module else []))
                targets = [base] + [f"{base}.{a.name}" for a in node.names if f"{base}.{a.name}" in mods]
            for t in targets:
                if t == "em" or t.startswith("em."):
                    for m in _with_parents(t) if t != "em" else {"em"}:
                        if m in mods and m != mod:
                            out.append((m, node.lineno))
        graph[mod] = out
    return graph


def _kind(mod: str) -> str:
    if mod in ROOTS:
        return "root"
    top = _top(mod)
    if top in CORE:
        return "core"
    if top in PRIVATE:
        return "private"
    if top in FEATURES:
        return "feature"
    return "unknown"


def _allowed(importer: str, target: str) -> bool:
    return (importer, target) in EXCEPTIONS


def test_every_module_has_a_tier():
    unknown = [m for m in _modules() if _kind(m) == "unknown"]
    assert not unknown, f"module(s) not placed in a tier: {unknown}"


def test_no_module_imports_a_cli_root():
    bad = [f"{m}:{ln} imports {t}" for m, es in _edges().items() for t, ln in es
           if t == "em.cli" and not _allowed(m, t)]
    assert not bad, "\n".join(bad)


def test_core_stays_core():
    bad = []
    for m, es in _edges().items():
        if _kind(m) != "core":
            continue
        for t, ln in es:
            if _kind(t) in {"private", "feature"} or (_is_cli(t) and t != m):
                if not _allowed(m, t):
                    bad.append(f"{m}:{ln} (core) imports {t}")
    assert not bad, "\n".join(bad)


def test_shareable_never_reaches_the_private_tier():
    graph = _edges()
    bad = []
    for root in sorted(SHAREABLE):
        assert root in graph, f"{root} is not a module"
        seen: dict[str, str] = {root: root}
        stack = [root]
        while stack:
            cur = stack.pop()
            for t, ln in graph[cur]:
                if _kind(t) == "private" and not _allowed(cur, t):
                    bad.append(f"{root}: {seen[cur]} -> {t} (line {ln} of {cur})")
                if t not in seen:
                    seen[t] = f"{seen[cur]} -> {t}"
                    stack.append(t)
    assert not bad, "\n".join(bad)


def test_shareable_registry_matches_the_modules_checked():
    """Every module em.shareable builds from is covered by SHAREABLE above."""
    mods = {t for t, _ in _edges()["em.shareable"] if _top(t) in FEATURES and t.count(".") >= 2}
    assert mods <= SHAREABLE, f"em.shareable imports unchecked modules: {sorted(mods - SHAREABLE)}"


def test_exceptions_are_documented_and_still_needed():
    for (importer, target), reason in EXCEPTIONS.items():
        assert reason.strip()
        assert any(t == target for t, _ in _edges().get(importer, [])), f"stale exception {importer} -> {target}"


def test_no_cross_package_private_names():
    """`from em.other import _x` / `from em import _x` reaches into another package's internals."""
    bad = []
    for mod, path in _modules().items():
        pkg = mod if path.name == "__init__.py" else mod.rpartition(".")[0]
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.ImportFrom):
                continue
            base = node.module or ""
            if node.level:
                anchor = pkg.split(".")
                base = ".".join(anchor[: len(anchor) - (node.level - 1)] + ([node.module] if node.module else []))
            if not (base == "em" or base.startswith("em.")):
                continue
            own = ".".join(mod.split(".")[:2]) if mod.count(".") >= 2 or path.name == "__init__.py" and mod.count(".") >= 1 else "em"
            target_pkg = ".".join(base.split(".")[:2])
            if target_pkg != own and any(a.name.startswith("_") for a in node.names):
                bad.append(f"{mod}:{node.lineno} imports private name from {base}")
    assert not bad, "\n".join(bad)


def test_workdays_module_is_gone():
    bad = [f"{m}:{ln}" for m, es in _edges().items() for t, ln in es if t == "em.ceremonies.workdays"]
    assert not bad, "\n".join(bad)
