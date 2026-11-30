"""The registry of shareable outputs: everything that leaves the manager's hands.

This is the composition root for them (it may import any feature); `em.public` stays pure core. Each
builder takes (config dir, data dir, now) and returns the output's `PublicModel`, built exactly as its
CLI command builds it. `tests/test_public_outputs.py` runs the leak test over every entry.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from em.compare.vp_page import vp_model
from em.plan.track import report_model
from em.public import PublicModel


def _vp(config: Path, data: Path, now: datetime) -> PublicModel:
    return vp_model(config, data, None, now)


def _plan_report(config: Path, data: Path, now: datetime) -> PublicModel:
    return report_model(config, data, None, now)


# The only custom serialisers a shareable model may have, as (class name, function name); passed to
# `em.public.assert_public`. Anything else could add or reshape keys the field types do not show.
ALLOWED_SERIALIZERS = frozenset({("em.plan.track.ReportCapacitySources", "_present_only"),
                                 ("em.plan.track.PlanReport", "_iso_data_as_of"),
                                 ("em.plan.track.ReportSprint", "_note_only_when_set")})

SHAREABLE: dict[str, Callable[[Path, Path, datetime], PublicModel]] = {"vp": _vp, "plan_report": _plan_report}
