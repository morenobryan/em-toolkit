from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def _rank(a: np.ndarray) -> np.ndarray:
    """Average ranks (1-based), ties share the mean rank."""
    order = np.argsort(a, kind="mergesort")
    ranks = np.empty(len(a), dtype=float)
    sorted_a = a[order]
    i = 0
    while i < len(a):
        j = i
        while j + 1 < len(a) and sorted_a[j + 1] == sorted_a[i]:
            j += 1
        ranks[order[i : j + 1]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def _rho(x: np.ndarray, y: np.ndarray) -> float | None:
    if len(x) < 3 or np.all(x == x[0]) or np.all(y == y[0]):
        return None
    rx, ry = _rank(x), _rank(y)
    rx -= rx.mean()
    ry -= ry.mean()
    denom = float(np.sqrt((rx**2).sum() * (ry**2).sum()))
    if denom == 0:
        return None
    return float((rx * ry).sum() / denom)


def spearman(x: Sequence[float], y: Sequence[float]) -> float | None:
    if len(x) != len(y):
        raise ValueError("x and y must have equal length")
    return _rho(np.asarray(x, dtype=float), np.asarray(y, dtype=float))


def spearman_ci(
    x: Sequence[float], y: Sequence[float], resamples: int, seed: int
) -> tuple[float | None, float | None, float | None]:
    xa, ya = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    rho = _rho(xa, ya)
    if rho is None:
        return (None, None, None)
    rng = np.random.default_rng(seed)
    n = len(xa)
    boots: list[float] = []
    for _ in range(resamples):
        idx = rng.integers(0, n, size=n)
        r = _rho(xa[idx], ya[idx])
        if r is not None:
            boots.append(r)
    if not boots:
        return (rho, None, None)
    lo, hi = np.percentile(boots, [2.5, 97.5], method="linear")
    return (rho, float(lo), float(hi))
