"""Shareable outputs: the models that leave the manager's hands.

`PublicModel` is the base for every payload that is shared (the VP page model, the stakeholder-update
facts). Its fields may only be primitives, dates, `Literal`s, lists and tuples of those, or other
`PublicModel`s, so a per-person record can never ride along in a free-form dict. `assert_public` checks
that rule recursively; `SHAREABLE` registers every shareable builder, and `tests/test_public_outputs.py`
runs the leak test over all of them.
"""

from __future__ import annotations

import types
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict

_PRIMITIVES = (str, int, float, bool, type(None), date, datetime)


class PublicModel(BaseModel):
    """Base for shareable payloads: unknown keys are errors and instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _check(tp: object, path: str, seen: set[type]) -> None:
    origin = get_origin(tp)
    if origin is Annotated:
        return _check(get_args(tp)[0], path, seen)
    if origin is Literal:
        if not all(isinstance(a, (str, int, bool, type(None))) for a in get_args(tp)):
            raise TypeError(f"{path}: Literal of non-primitives")
        return None
    if origin in (Union, types.UnionType):
        for a in get_args(tp):
            _check(a, path, seen)
        return None
    if origin in (list, tuple):
        for a in get_args(tp):
            if a is not Ellipsis:
                _check(a, path, seen)
        if not get_args(tp):
            raise TypeError(f"{path}: unparameterised {origin.__name__}")
        return None
    if origin is not None:
        raise TypeError(f"{path}: {tp!r} is not allowed in a public model")
    if isinstance(tp, type) and issubclass(tp, PublicModel):
        if tp not in seen:
            seen.add(tp)
            assert_public(tp, _path=path, _seen=seen)
        return None
    if tp in _PRIMITIVES:
        return None
    raise TypeError(f"{path}: {tp!r} is not allowed in a public model "
                    "(primitives, dates, Literal, list/tuple and PublicModel only)")


def assert_public(model_cls: type[BaseModel], *, _path: str = "", _seen: set[type] | None = None) -> None:
    """Raise `TypeError` unless every field, at any depth, is a primitive, a date or datetime, a `Literal`,
    a list or tuple of those, or another `PublicModel`. `Any`, dicts and plain `BaseModel`s are rejected."""
    if not (isinstance(model_cls, type) and issubclass(model_cls, PublicModel)):
        raise TypeError(f"{_path or model_cls!r}: {model_cls!r} is not a PublicModel")
    seen = _seen if _seen is not None else {model_cls}
    for name, info in model_cls.model_fields.items():
        _check(info.annotation, f"{_path}.{name}" if _path else f"{model_cls.__name__}.{name}", seen)


# ------------------------------------------------------------------ the registry

# Every shareable output: name -> builder(config_dir, data_dir, now) -> its PublicModel. The builders are
# imported lazily so this module stays at the bottom of the import graph.


def _vp(config: Path, data: Path, now: datetime) -> PublicModel:
    from em.compare.cli import vp_model
    return vp_model(config, data, None, now)


def _plan_report(config: Path, data: Path, now: datetime) -> PublicModel:
    from em.plan.cli import report_model
    return report_model(config, data, None, now.isoformat())


SHAREABLE: dict[str, Callable[[Path, Path, datetime], PublicModel]] = {"vp": _vp, "plan_report": _plan_report}
