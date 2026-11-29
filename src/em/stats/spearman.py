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


def _avg_ranks_rows(codes: np.ndarray, m: int) -> np.ndarray:
    """Average 1-based ranks within each row of `codes` (ints in [0, m)); ties share the mean."""
    rows, _ = codes.shape
    flat = (codes + (np.arange(rows) * m)[:, None]).ravel()
    counts = np.bincount(flat, minlength=rows * m).reshape(rows, m)
    less = np.cumsum(counts, axis=1) - counts
    return np.take_along_axis(less + (counts + 1) / 2.0, codes, axis=1)


def _rho_rows(rx: np.ndarray, ry: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    rx = rx - rx.mean(axis=1, keepdims=True)
    ry = ry - ry.mean(axis=1, keepdims=True)
    num = (rx * ry).sum(axis=1)
    den = np.sqrt((rx**2).sum(axis=1) * (ry**2).sum(axis=1))
    return num, den


def spearman_ci(
    x: Sequence[float], y: Sequence[float], resamples: int, seed: int
) -> tuple[float | None, float | None, float | None]:
    xa, ya = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    rho = _rho(xa, ya)
    if rho is None:
        return (None, None, None)
    rng = np.random.default_rng(seed)
    n = len(xa)
    idx = rng.integers(0, n, size=(resamples, n))
    ux, cx = np.unique(xa, return_inverse=True)
    uy, cy = np.unique(ya, return_inverse=True)
    sx, sy = cx[idx], cy[idx]
    # Resamples where x or y is constant have no rank correlation (as _rho returns None).
    ok = (sx != sx[:, :1]).any(axis=1) & (sy != sy[:, :1]).any(axis=1)
    sx, sy = sx[ok], sy[ok]
    if len(sx) == 0:
        return (rho, None, None)
    num, den = _rho_rows(_avg_ranks_rows(sx, len(ux)), _avg_ranks_rows(sy, len(uy)))
    good = den != 0
    boots = num[good] / den[good]
    if len(boots) == 0:
        return (rho, None, None)
    lo, hi = np.percentile(boots, [2.5, 97.5], method="linear")
    return (rho, float(lo), float(hi))
