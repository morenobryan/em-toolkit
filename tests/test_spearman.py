from __future__ import annotations

import time

import numpy as np

from em.stats.spearman import _rho, spearman_ci


def _reference_spearman_ci(x, y, resamples, seed):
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


def _random_case(rng):
    n = int(rng.integers(3, 151))
    kind = rng.integers(0, 4)
    if kind == 0:
        x, y = rng.normal(size=n), rng.normal(size=n)
    elif kind == 1:
        x, y = rng.integers(0, 4, size=n), rng.integers(0, 5, size=n)
    elif kind == 2:
        x = np.repeat(rng.integers(0, 3, size=3), -(-n // 3))[:n]
        y = rng.normal(size=n)
    else:
        x = rng.integers(0, 6, size=n)
        y = x + rng.integers(0, 2, size=n)
    return x.astype(float), y.astype(float)


def test_ci_matches_reference_implementation():
    rng = np.random.default_rng(12345)
    for i in range(300):
        x, y = _random_case(rng)
        assert spearman_ci(x, y, 200, i) == _reference_spearman_ci(x, y, 200, i)


def test_ci_is_fast():
    rng = np.random.default_rng(1)
    x, y = rng.normal(size=300), rng.normal(size=300)
    start = time.perf_counter()
    spearman_ci(x, y, 2000, 7)
    assert time.perf_counter() - start < 0.15
