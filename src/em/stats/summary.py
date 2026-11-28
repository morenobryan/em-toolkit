from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def _pct(xs: Sequence[float], q: float) -> float | None:
    if len(xs) == 0:
        return None
    return float(np.percentile(np.asarray(xs, dtype=float), q, method="linear"))


def percentile(xs: Sequence[float], q: float) -> float | None:
    """The q-th percentile (0-100, linear interpolation); None for an empty sequence."""
    return _pct(xs, q)


def median(xs: Sequence[float]) -> float | None:
    return _pct(xs, 50)


def p85(xs: Sequence[float]) -> float | None:
    return _pct(xs, 85)


def iqr(xs: Sequence[float]) -> float | None:
    lo, hi = _pct(xs, 25), _pct(xs, 75)
    if lo is None or hi is None:
        return None
    return hi - lo
