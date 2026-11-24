from pathlib import Path
from statistics import mean

import pytest

from em.stats.bands import band, load_bands
from em.stats.spearman import spearman, spearman_ci
from em.stats.summary import iqr, median, p85
from em.stats.xmr import xmr

CONFIG = Path(__file__).resolve().parent.parent / "config" / "dora_bands_2024.yaml"


def test_summary_empty_and_values():
    assert median([]) is None and p85([]) is None and iqr([]) is None
    assert median([1, 2, 3, 4]) == pytest.approx(2.5)
    assert iqr([1, 2, 3, 4, 5]) == pytest.approx(2.0)


def test_p85_linear_method():
    assert p85([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) == pytest.approx(8.65)


def test_xmr_limits_and_beyond_limit():
    vals = [10, 12, 11, 13, 10, 12, 11, 12, 30]
    r = xmr(vals)
    mr = mean(abs(a - b) for a, b in zip(vals[:-1], vals[1:]))
    assert r.centre == pytest.approx(mean(vals))
    assert r.upper == pytest.approx(mean(vals) + 2.66 * mr)
    assert r.provisional is True and "beyond_limit" in r.signals[8]


def test_xmr_lower_floor():
    assert xmr([1, 9, 1, 9, 1, 9, 1, 9]).lower == 0.0


def test_xmr_run_of_8():
    vals = [10] * 10 + [11] * 8
    r = xmr(vals)
    assert "run_of_8" in r.signals[17]
    assert "run_of_8" not in r.signals.get(16, [])


def test_xmr_point_on_centre_breaks_run():
    # centre is exactly 10; the 10 breaks what would otherwise be a run of 8 either side
    vals = [11] * 7 + [10] + [9] * 7
    assert xmr(vals).centre == pytest.approx(10.0)
    assert all("run_of_8" not in s for s in xmr(vals).signals.values())


def test_xmr_3_of_4_near_limit():
    vals = [10, 11, 9, 10, 11, 9, 10, 10, 14, 14, 10, 14]
    r = xmr(vals)
    assert "3_of_4_near_limit" in r.signals[11]


def test_xmr_insufficient_data():
    assert xmr([1, 2, 3]) is None


def test_xmr_not_provisional_at_baseline_max():
    assert xmr(list(range(25))).provisional is False


@pytest.mark.parametrize("v", [1 / 3, 0.1, 2 / 7, 1e9 / 3])
def test_xmr_constant_non_dyadic_series_has_no_signals(v):
    # final finding 8: float rounding of the mean must not flag every point of a flat series.
    r = xmr([v] * 10)
    assert r.signals == {}
    assert r.upper == r.lower == r.centre


def test_xmr_flat_baseline_then_real_departure_still_signals():
    r = xmr([1 / 3] * 10 + [2.0], baseline_max=10)
    assert r.signals == {10: ["beyond_limit"]}


def test_spearman_perfect_and_ties():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 1, 1], [1, 2, 3]) is None
    assert spearman([1, 2], [1, 2]) is None
    assert spearman([1, 2, 2, 4], [1, 3, 2, 4]) == pytest.approx(0.9486832980505138)


def test_spearman_ci_reproducible():
    x = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    y = [2, 1, 4, 3, 7, 5, 8, 6, 10, 9]
    a = spearman_ci(x, y, 2000, 20261124)
    b = spearman_ci(x, y, 2000, 20261124)
    assert a == b and a[1] <= a[0] <= a[2]
    assert spearman_ci([1, 1, 1], [1, 2, 3], 100, 1) == (None, None, None)


def test_bands_first_match():
    b = load_bands(CONFIG)
    assert band(b, "change_failure_rate", 0.15) == "high"
    assert band(b, "change_failure_rate", 0.05) == "elite"
    assert band(b, "change_failure_rate", 0.5) == "low"
    assert band(b, "deploy_frequency", 0.1) == "low"
    assert band(b, "deploy_frequency", 5) == "high"
    assert band(b, "deploy_frequency", 6) == "elite"
    assert band(b, "recovery_time", 48) == "low"
    assert band(b, "recovery_time", 0.5) == "elite"
    assert band(b, "lead_time", 12) == "elite"
    assert band(b, "lead_time", 24) == "high"
