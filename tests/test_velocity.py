import pytest

from em.metrics.flow import compute_flow
from em.metrics.velocity import compute_velocity
from fixtures.synth import by_id, first, synth_ctx


def test_say_do_cycle_3():
    r = by_id(compute_velocity(synth_ctx()), period="cycle-3")
    assert r["commitment.say_do"].value == pytest.approx(13 / 16)
    assert r["commitment.scope_added"].value == 3 and r["commitment.carryover_items"].value == 1


def test_estimate_changed_mid_cycle_uses_value_at_start_for_commitment():
    r = by_id(compute_velocity(synth_ctx()), period="cycle-2")
    assert r["commitment.say_do"].extras["committed_points"] == 11
    assert r["commitment.say_do"].value == pytest.approx(1.0)


def test_moved_item_is_scope_added_to_next_cycle():
    r = by_id(compute_velocity(synth_ctx()), period="cycle-4")
    assert r["commitment.scope_added"].value >= 3  # EXA-118 joins one hour after start


def test_velocity_points_and_window_stats():
    rows = compute_velocity(synth_ctx())
    v = by_id(rows, "cycle-1")
    assert v["velocity.points"].value == 17
    assert v["velocity.cv"].value is None
    assert v["velocity.rolling_mean"].value == 17
    c2 = by_id(rows, "cycle-2")
    assert c2["velocity.rolling_mean"].value == pytest.approx((17 + 13) / 2)
    assert c2["velocity.cv"].value is not None


def test_no_cycles_weekly_velocity_and_commitment_not_configured():
    rows = compute_velocity(synth_ctx(cycles_enabled=False))
    assert {r.period_kind for r in rows if r.metric_id == "velocity.points"} == {"week"}
    commit = [r for r in rows if r.metric_id.startswith("commitment.")]
    assert commit and all(r.status == "not_configured" and r.value is None for r in commit)


def test_zero_throughput_week_is_ok_not_low_n():
    ctx = synth_ctx()
    ctx.weeks = ctx.weeks[:1]
    ctx.timelines = {}
    r = first(compute_flow(ctx), "flow.throughput")
    assert r.value == 0 and r.status == "ok"
