"""Module boundaries: privacy tiers and layering, enforced on the real import graph.

Tiers (see docs/architecture.md): core never reaches the private tier, features or a CLI; features
never reach the private tier; top-level CLI modules never import a root; shareable modules never reach
the private tier, even through another module they import, and never name a per-person record class.
Every import counts, including function-level ones, relative ones and `from em import x`.

The import rules keep private-tier logic out of shareable code. They do not by themselves keep
per-person values out: core records such as `TimeOffCoverage` hold them. That is the job of
`PublicModel` plus the canary run in `tests/test_public_outputs.py`, and of the per-person name rule here.
"""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"

CORE = {"model", "store", "sources", "config", "periods", "calendar", "stats", "metrics", "compute",
        "team", "query", "runlog", "datarepo", "detect", "yamlio", "render", "public", "publish",
        "approval", "cliutil", "pipeline", "workweek",
        "dashboard_config", "staleness", "charts", "pagelinks"}
PRIVATE = {"people", "health", "ceremonies"}
FEATURES = {"plan", "compare"}
# Top-level CLI modules (em.<name>_cli): a command group on core helpers. They may import anything
# except em.cli and the roots.
TOP_CLI = {"em.data_cli"}
# Composition roots wire everything together, so they may import anything.
ROOTS = {"em", "em.cli", "em.shareable"}
ROOT_PACKAGES = {"demo"}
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
    if mod in ROOTS or _top(mod) in ROOT_PACKAGES:
        return "root"
    if mod in TOP_CLI:
        return "top_cli"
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


def test_only_the_cli_imports_the_demo_package():
    bad = [f"{m}:{ln} imports {t}" for m, es in _edges().items() for t, ln in es
           if _top(t) == "demo" and _top(m) != "demo" and m != "em.cli"]
    assert not bad, "\n".join(bad)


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


def test_features_never_import_the_private_tier():
    bad = [f"{m}:{ln} (feature) imports {t}" for m, es in _edges().items() if _kind(m) == "feature"
           for t, ln in es if _kind(t) == "private" and not _allowed(m, t)]
    assert not bad, "\n".join(bad)


def test_top_level_cli_modules_never_import_a_root():
    assert TOP_CLI <= set(_modules())
    loose = [m for m in _modules() if m.count(".") == 1 and m.endswith("_cli") and m not in TOP_CLI]
    assert not loose, f"top-level CLI module(s) not in TOP_CLI: {loose}"
    bad = [f"{m}:{ln} imports {t}" for m in sorted(TOP_CLI) for t, ln in _edges()[m]
           if _kind(t) == "root" and not _allowed(m, t)]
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


# ------------------------------------------------------------------ per-person record classes

# Every stored record that holds one person's data, by module. Shareable modules may reach these only
# through aggregate helpers (capacity, sprint and forecast totals), never by name.
PER_PERSON_RECORDS = {
    "em.model": {"TimeOffCoverage", "LinearUser"},
    "em.plan.timeoff": {"TimeOff"},
    "em.people.roles": {"RoleChange", "LevelEntry"},
    "em.people.evidence": {"EvidenceEntry"},
}
# (shareable module, class name): why the name appears. Keep each to one line.
PER_PERSON_REFERENCES: dict[tuple[str, str], str] = {
    ("em.plan.track", "TimeOff"): "type hints only: the records pass unread to forecast_project and plan_sprint, "
                                  "which reduce them to capacity totals",
}


def _names_used(path: Path) -> dict[str, int]:
    """Every identifier, attribute, imported name and string constant in a module, with a line number."""
    out: dict[str, int] = {}
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Name):
            out.setdefault(node.id, node.lineno)
        elif isinstance(node, ast.Attribute):
            out.setdefault(node.attr, node.lineno)
        elif isinstance(node, ast.alias):
            out.setdefault(node.name.rpartition(".")[2], node.lineno)
            if node.asname:
                out.setdefault(node.asname, node.lineno)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.isidentifier():
            out.setdefault(node.value, node.lineno)
    return out


def test_per_person_record_list_is_complete():
    """Every Record subclass with a `person` or `identity` field, or that is a user, is listed."""
    import importlib

    from em.model import Record

    for mod in _modules():
        importlib.import_module(mod)
    listed = {(m, n) for m, names in PER_PERSON_RECORDS.items() for n in names}
    for m, names in PER_PERSON_RECORDS.items():
        for n in names:
            assert issubclass(getattr(importlib.import_module(m), n), Record), (m, n)

    def subclasses(c):
        for s in c.__subclasses__():
            yield s
            yield from subclasses(s)

    found = {(c.__module__, c.__name__) for c in subclasses(Record)
             if c.__module__.startswith("em.") and ({"person", "identity"} & set(c.model_fields)
                                                    or c.__name__.endswith("User"))}
    assert found <= listed, f"per-person record(s) missing from PER_PERSON_RECORDS: {sorted(found - listed)}"


def test_shareable_modules_never_name_a_per_person_record():
    names = set().union(*PER_PERSON_RECORDS.values())
    bad = []
    for mod in sorted(SHAREABLE):
        for name, ln in _names_used(_modules()[mod]).items():
            if name in names and (mod, name) not in PER_PERSON_REFERENCES:
                bad.append(f"{mod}:{ln} names {name}")
    assert not bad, "\n".join(bad)


def test_per_person_references_are_documented_and_still_needed():
    for (mod, name), reason in PER_PERSON_REFERENCES.items():
        assert reason.strip() and "\n" not in reason
        assert name in _names_used(_modules()[mod]), f"stale reference {mod} -> {name}"
