"""Shareable outputs: the models that leave the manager's hands.

`PublicModel` is the base for every payload that is shared (the VP page model, the stakeholder-update
facts). Its fields may only be primitives, dates, `Literal`s, lists and tuples of those, or other
`PublicModel`s, so a per-person record can never ride along in a free-form dict. `assert_public` checks
that rule recursively; `em.shareable` registers every shareable builder, and `tests/test_public_outputs.py`
runs the leak test over all of them.
"""

from __future__ import annotations

import types
from datetime import date, datetime
from typing import Annotated, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict

_PRIMITIVES = (str, int, float, bool, type(None), date, datetime)

# A number prints as the source computed it (3, not 3.0): a plain `float` field would coerce an int.
Number = float | int

# The only custom serialisers a public model may have, as (class name, function name). Anything else could
# add or reshape keys the field types do not show.
ALLOWED_SERIALIZERS = frozenset({("em.plan.track.ReportCapacitySources", "_present_only"),
                                 ("em.plan.track.PlanReport", "_iso_data_as_of")})


def _is_serializer_metadata(meta: object) -> bool:
    """Plain/Wrap serializers, SerializeAsAny and the like: pydantic's functional serializer annotations."""
    return type(meta).__module__ == "pydantic.functional_serializers"


class PublicModel(BaseModel):
    """Base for shareable payloads: unknown keys are errors and instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _check(tp: object, path: str, seen: set[type]) -> None:
    origin = get_origin(tp)
    if origin is Annotated:
        if any(_is_serializer_metadata(m) for m in get_args(tp)[1:]):
            raise TypeError(f"{path}: a serializer in the annotation is not allowed in a public model")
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
    where = _path or model_cls.__name__
    if model_cls.model_computed_fields:
        raise TypeError(f"{where}: computed fields are not allowed in a public model "
                        f"({', '.join(model_cls.model_computed_fields)})")
    decorators = model_cls.__pydantic_decorators__
    for kind in (decorators.field_serializers, decorators.model_serializers):
        for name, dec in kind.items():
            owner = dec.cls_ref.split(":")[0]
            if (owner, name) not in ALLOWED_SERIALIZERS:
                raise TypeError(f"{where}: serializer {owner}.{name} is not allowed in a public model")
    for name, info in model_cls.model_fields.items():
        path = f"{_path}.{name}" if _path else f"{model_cls.__name__}.{name}"
        if any(_is_serializer_metadata(m) for m in info.metadata):
            raise TypeError(f"{path}: a serializer in the field metadata is not allowed in a public model")
        _check(info.annotation, path, seen)
