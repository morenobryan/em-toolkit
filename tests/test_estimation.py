import pytest

from em.metrics.estimation import compute_estimation
from fixtures.synth import by_id, first, synth_ctx


def test_points_and_items_side_by_side():
    rows = by_id(compute_estimation(synth_ctx()), period="2026-W45")
    assert rows["estimation.items_completed"].value == 6 and rows["estimation.points_completed"].value == 17
    assert rows["estimation.points_per_item"].value == pytest.approx(17 / 6)
    assert rows["estimation.coverage"].value == pytest.approx(1.0)


def test_window_metrics_one_per_week():
    rows = [r for r in compute_estimation(synth_ctx()) if r.metric_id == "estimation.signal_strength"]
    assert len(rows) == 26 and all(r.period_kind == "window" for r in rows)
    last = rows[-1]
    assert last.n >= 20 and last.status == "ok"
    assert last.extras["ci_low"] <= last.value <= last.extras["ci_high"]
    assert last.value > 0.3  # bigger items take longer in the fixture


def test_cycle_time_by_size_segments():
    rows = [r for r in compute_estimation(synth_ctx())
            if r.metric_id == "estimation.cycle_time_by_size" and r.period == "2026-W47"]
    seg = {r.segment: r for r in rows}
    assert set(seg) >= {"1", "2", "3", "5"}
    assert seg["1"].value == pytest.approx(1.0)
    assert "p85" in seg["3"].extras and "iqr" in seg["3"].extras


def test_signal_strength_low_n_flagged():
    r = first(compute_estimation(synth_ctx(weeks=4)), "estimation.signal_strength")
    assert r.status == "low_n"


def test_estimation_not_configured_without_scale():
    ctx = synth_ctx()
    ctx.team.estimates.review.status = "needs_review"
    rows = compute_estimation(ctx)
    # Sweep S12: items_completed is an item count and needs no estimates.
    assert rows and all(r.status == "not_configured" for r in rows if r.metric_id != "estimation.items_completed")
    assert all(r.status == "ok" for r in rows if r.metric_id == "estimation.items_completed")
