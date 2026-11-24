import pytest

from em.metrics.flow import compute_flow
from fixtures.synth import by_id, synth_ctx


def test_throughput_and_cycle_time_week_45():
    rows = by_id(compute_flow(synth_ctx()), period="2026-W45")
    assert rows["flow.throughput"].value == 6
    assert rows["flow.cycle_time"].value == pytest.approx(2.5)
    assert rows["flow.cycle_time"].extras["p85"] == pytest.approx(4.25)


def test_flow_efficiency_week_45():
    assert by_id(compute_flow(synth_ctx()), period="2026-W45")["flow.efficiency"].value == pytest.approx(0.6)


def test_distribution_segments_sum_to_one():
    rows = [r for r in compute_flow(synth_ctx()) if r.metric_id == "flow.distribution" and r.period == "2026-W45"]
    assert sum(r.value for r in rows) == pytest.approx(1.0)
    shares = {r.segment: r.value for r in rows}
    assert shares["defect"] == pytest.approx(2 / 6) and shares["feature"] == pytest.approx(4 / 6)


def test_lead_time_after_cycle_time():
    r = by_id(compute_flow(synth_ctx()), period="2026-W45")
    assert r["flow.lead_time"].value > r["flow.cycle_time"].value


def test_wip_and_aging_at_now_week():
    r = by_id(compute_flow(synth_ctx()), period="2026-W47")
    # EXA-186 (active) and EXA-187 (waiting) are open at NOW
    assert r["flow.wip"].value == 2
    # both exceed the trailing-12-week P85 cycle time (a few days)
    assert r["flow.aging_wip"].value == 2
    assert 0 < r["flow.aging_wip"].extras["threshold_days"] < 5.125


def test_throughput_other_week_and_empty_series():
    r = by_id(compute_flow(synth_ctx()), period="2026-W22")
    assert r["flow.throughput"].value == 3
    ctx = synth_ctx()
    ctx.timelines = {}
    r = by_id(compute_flow(ctx), period="2026-W45")
    assert r["flow.cycle_time"].value is None and r["flow.cycle_time"].n == 0
    assert r["flow.aging_wip"].value is None
