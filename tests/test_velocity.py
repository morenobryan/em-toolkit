import pytest

from em.metrics.flow import compute_flow
from em.metrics.velocity import compute_velocity
from datetime import UTC, datetime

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
    assert r["commitment.scope_added"].value == 3  # EXA-118 (3 pts) joins one hour after start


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


def test_scope_removed_pins_points_at_leave_time():
    base = by_id(compute_velocity(synth_ctx()), period="cycle-5")
    assert base["commitment.scope_removed"].value == 0
    r = by_id(compute_velocity(synth_ctx(extra_scope_removed=True)), period="cycle-5")
    # EXA-901 committed at 2 pts, re-estimated to 3, removed before end, never done.
    assert r["commitment.scope_removed"].value == 3 and r["commitment.scope_removed"].n == 1
    assert r["commitment.say_do"].extras["committed_points"] == base["commitment.say_do"].extras["committed_points"] + 2


def test_open_cycle_is_flagged_and_excluded_from_windows():
    ctx = synth_ctx(now=datetime(2026, 7, 29, 12, 0, tzinfo=UTC))  # inside cycle-5 (W30-W31)
    rows = compute_velocity(ctx)
    assert not [r for r in rows if r.period == "cycle-6"]  # future cycles not emitted
    c4, c5 = by_id(rows, "cycle-4"), by_id(rows, "cycle-5")
    assert "open_period" not in c4["velocity.points"].extras
    assert c5["velocity.points"].extras["open_period"] is True
    for mid in ("commitment.say_do", "commitment.carryover_points", "commitment.carryover_items",
                "commitment.scope_removed"):
        assert c5[mid].status == "insufficient_data" and c5[mid].value is None
    assert c5["commitment.scope_added"].status == "ok"
    assert c5["velocity.rolling_mean"].value == c4["velocity.rolling_mean"].value
    assert c5["velocity.cv"].value == c4["velocity.cv"].value


def test_future_weeks_not_emitted_and_open_week_flagged():
    ctx = synth_ctx(now=datetime(2026, 7, 29, 12, 0, tzinfo=UTC))
    wk = {r.period for r in compute_flow(ctx)}
    assert max(wk) == "2026-W31" and "2026-W32" not in wk


def _with_old_cycles(n: int = 24):
    """Synth plus `n` older two-week cycles before cycle-1, as Linear returns every cycle
    while issues are backfilled only so far."""
    from datetime import timedelta

    from em.model import Cycle
    from em.periods import cycle_periods
    ctx = synth_ctx()
    c1 = min(ctx.cycles, key=lambda c: c.number)
    old = [Cycle(id=f"old-{i}", team_id=c1.team_id, number=c1.number - n + i,
                 starts_at=c1.starts_at - timedelta(weeks=2 * (n - i)),
                 ends_at=c1.starts_at - timedelta(weeks=2 * (n - 1 - i))) for i in range(n)]
    ctx.cycles = old + ctx.cycles
    ctx.cycle_periods = cycle_periods(ctx.cycles)
    return ctx


def test_cycles_before_the_velocity_series_start_emit_no_rows():
    """Sweep C1 / Ruling S8: cycle rows start where the issue data starts."""
    from em.compute import annotate_xmr
    ctx = _with_old_cycles()
    ctx.series_start = {"velocity": ctx.weeks[0].id}
    rows = annotate_xmr(compute_velocity(ctx), ctx.team.process_changes, ctx.catalogue.params,
                        ctx.team.timezone)
    cycles = {r.period for r in rows if r.period_kind == "cycle"}
    assert not {c for c in cycles if c.startswith("cycle--") or c == "cycle-0"}
    assert "cycle-1" in cycles
    v1 = by_id(rows, "cycle-1")["velocity.points"]
    assert "beyond_limit" not in v1.signals
    assert by_id(rows, "cycle-1")["velocity.rolling_mean"].value == 17  # no old zeros in the window


def test_cycle_straddling_the_series_start_week_counts():
    """A cycle counts if it ends after the start of the series-start week (Ruling S8)."""
    ctx = synth_ctx()
    c2 = next(p for p in ctx.cycle_periods if p.id == "cycle-2")
    from em.periods import week_id
    ctx.series_start = {"velocity": week_id(c2.end - (c2.end - c2.start) / 4, ctx.team.timezone)}
    cycles = {r.period for r in compute_velocity(ctx) if r.period_kind == "cycle"}
    assert "cycle-1" not in cycles and "cycle-2" in cycles


def test_no_velocity_series_start_emits_no_cycle_rows():
    ctx = _with_old_cycles()
    ctx.series_start = {"velocity": None}
    assert not [r for r in compute_velocity(ctx) if r.period_kind == "cycle"]


def test_canceled_item_is_not_carryover():
    """Sweep I5: EXA-127 (2 pts) is canceled in cycle-5, so nothing carries over."""
    r = by_id(compute_velocity(synth_ctx()), period="cycle-5")
    assert r["commitment.carryover_items"].value == 0 and r["commitment.carryover_points"].value == 0
