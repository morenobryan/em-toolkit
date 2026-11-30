import numpy as np
import pytest

from em.stats.montecarlo import backtest, how_many, when_done


def test_how_many_constant_throughput():
    f = how_many([5, 5, 5], weeks=4, trials=10000, seed=20261124)
    assert (f.p50, f.p85, f.p95) == (20, 20, 20)


def test_how_many_p85_below_p50():
    f = how_many([0, 10], weeks=4, trials=10000, seed=20261124)
    assert f.p95 <= f.p85 <= f.p50


def test_when_done_reproducible_and_ordered():
    a = when_done([2, 3, 5, 8], 40, 10000, 20261124)
    b = when_done([2, 3, 5, 8], 40, 10000, 20261124)
    assert a == b and a.p50 <= a.p85 <= a.p95


def test_when_done_zero_throughput_raises():
    with pytest.raises(ValueError):
        when_done([0, 0], 5, 100, 1)


def test_empty_samples_raise():
    with pytest.raises(ValueError):
        how_many([], 4, 100, 1)
    with pytest.raises(ValueError):
        when_done([], 5, 100, 1)


def test_backtest_stationary_series_is_calibrated():
    rng = np.random.default_rng(7)
    weekly = list(rng.poisson(6, 80))
    r = backtest(weekly, window=12, horizon=2, trials=2000, seed=20261124)
    assert r.n_windows == 67 and 0.75 <= r.calibration_p85 <= 0.95


def test_backtest_no_windows():
    r = backtest([1, 2, 3], window=12, horizon=2, trials=100, seed=1)
    assert r.n_windows == 0 and r.calibration_p85 is None and r.median_ape_p50 is None


def test_backtest_all_zero_series_has_no_calibration():
    """Sweep I1: a series with nothing done (points of an unestimated team) is not 100% calibrated."""
    r = backtest([0.0] * 20, window=12, horizon=2, trials=100, seed=1)
    assert r.calibration_p85 is None and r.median_ape_p50 is None
