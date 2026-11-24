from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

_LIMIT_K = 2.66
_NEAR_K = 1.33
_TOL = 1e-12  # relative float tolerance (scaled by max(1, |centre|))


@dataclass
class XmrResult:
    centre: float
    upper: float
    lower: float
    provisional: bool
    signals: dict[int, list[str]] = field(default_factory=dict)


def xmr(
    values: list[float],
    baseline_max: int = 20,
    min_points: int = 8,
    floor: float = 0.0,
) -> XmrResult | None:
    n = len(values)
    if n < min_points:
        return None
    arr = np.asarray(values, dtype=float)
    base = arr[: min(baseline_max, n)]
    centre = float(base.mean())
    mr = float(np.abs(np.diff(base)).mean()) if len(base) > 1 else 0.0
    # Float tolerance: the mean of a flat series like [1/3]*10 differs from its points in
    # the last bit, which must not read as a signal.
    # Every comparison below allows this tolerance, so the flat baseline itself never signals
    # while a later point that really leaves the flat line still does.
    tol = _TOL * max(1.0, abs(centre))
    if mr <= tol:  # no routine variation: limits collapse onto the centre
        mr = 0.0
    upper = centre + _LIMIT_K * mr
    lower = max(centre - _LIMIT_K * mr, floor)
    near_hi = centre + _NEAR_K * mr
    near_lo = centre - _NEAR_K * mr

    signals: dict[int, list[str]] = {}

    def add(i: int, rule: str) -> None:
        signals.setdefault(i, []).append(rule)

    for i, v in enumerate(arr):
        if v > upper + tol or v < lower - tol:
            add(i, "beyond_limit")

    # run of 8+: consecutive points strictly on one side of the centre line
    run, side = 0, 0
    for i, v in enumerate(arr):
        s = 1 if v > centre + tol else -1 if v < centre - tol else 0
        if s != 0 and s == side:
            run += 1
        else:
            run, side = (1, s) if s != 0 else (0, 0)
        if run >= 8:
            add(i, "run_of_8")

    # 3 of 4 beyond the same 1.33*mR side; signal on the window's 4th point
    for i in range(3, n):
        w = arr[i - 3 : i + 1]
        if int((w > near_hi + tol).sum()) >= 3 or int((w < near_lo - tol).sum()) >= 3:
            add(i, "3_of_4_near_limit")

    return XmrResult(
        centre=centre,
        upper=upper,
        lower=lower,
        provisional=n < baseline_max,
        signals=signals,
    )
