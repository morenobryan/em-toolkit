"""Monte Carlo forecasting from weekly throughput, plus backtesting."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Forecast:
    p50: float
    p85: float
    p95: float


@dataclass(frozen=True)
class BacktestResult:
    n_windows: int
    calibration_p85: float | None
    median_ape_p50: float | None


def _check(samples: list[float]) -> np.ndarray:
    arr = np.asarray(samples, dtype=float)
    if arr.size == 0:
        raise ValueError("no samples")
    return arr


def how_many(samples: list[float], weeks: int, trials: int, seed: int) -> Forecast:
    """Amount reached in at least P% of trials (so P85 is the 15th percentile)."""
    arr = _check(samples)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, arr.size, size=(trials, weeks))
    totals = arr[idx].sum(axis=1)
    p50, p85, p95 = (
        float(np.percentile(totals, q, method="linear")) for q in (50, 15, 5)
    )
    return Forecast(p50=p50, p85=p85, p95=p95)


def when_done(
    samples: list[float], target: float, trials: int, seed: int, max_weeks: int = 520
) -> Forecast:
    """Weeks until cumulative throughput reaches target; capped at max_weeks."""
    arr = _check(samples)
    if not np.any(arr > 0):
        raise ValueError("no throughput")
    rng = np.random.default_rng(seed)
    cum = np.zeros(trials)
    weeks = np.full(trials, float(max_weeks))
    active = np.ones(trials, dtype=bool)
    for w in range(1, max_weeks + 1):
        n = int(active.sum())
        if n == 0:
            break
        cum[active] += arr[rng.integers(0, arr.size, size=n)]
        done = active & (cum >= target)
        weeks[done] = w
        active &= ~done
    p50, p85, p95 = (
        float(np.percentile(weeks, q, method="linear")) for q in (50, 85, 95)
    )
    return Forecast(p50=p50, p85=p85, p95=p95)


def backtest(
    weekly: list[float], window: int, horizon: int, trials: int, seed: int
) -> BacktestResult:
    hits = 0
    n = 0
    apes: list[float] = []
    for t in range(window, len(weekly) - horizon + 1):
        f = how_many(weekly[t - window : t], horizon, trials, seed)
        actual = float(sum(weekly[t : t + horizon]))
        n += 1
        if actual >= f.p85:
            hits += 1
        if actual > 0:
            apes.append(abs(f.p50 - actual) / actual)
    if n == 0:
        return BacktestResult(0, None, None)
    if not any(weekly):  # nothing ever done (e.g. points of an unestimated team): no calibration
        return BacktestResult(n, None, None)
    return BacktestResult(
        n_windows=n,
        calibration_p85=hits / n,
        median_ape_p50=float(np.percentile(apes, 50, method="linear")) if apes else None,
    )
