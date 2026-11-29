from datetime import UTC, datetime

import pytest

from em.metrics.rows import MetricRow, make_row
from fixtures.synth import NOW, synth_ctx


def test_make_row_not_configured_when_section_needs_review():
    ctx = synth_ctx(); ctx.team.workflow.review.status = "needs_review"
    r = make_row(ctx, "flow.cycle_time", ctx.weeks[0], 3.0, 20, 1.0)
    assert r.status == "not_configured" and r.value is None


def test_make_row_ok_and_low_n():
    ctx = synth_ctx()
    ok = make_row(ctx, "flow.cycle_time", ctx.weeks[-1], 3.0, 5, 1.0, extras={"p85": 4.0})
    assert ok.status == "ok" and ok.value == 3.0 and ok.n == 5 and ok.extras == {"p85": 4.0}
    assert ok.team == "EXA" and ok.period == "2026-W47" and ok.period_kind == "week"
    assert ok.period_start == ctx.weeks[-1].start and ok.method_version == 1
    assert ok.computed_at == NOW and ok.data_as_of == ctx.data_as_of["linear"]
    low = make_row(ctx, "flow.cycle_time", ctx.weeks[-1], 3.0, 4, 1.0)
    assert low.status == "low_n" and low.value == 3.0


def test_source_as_of_is_min_over_sources():
    ctx = synth_ctx()
    defn = ctx.catalogue.get("flow.cycle_time").model_copy(update={"sources": ["linear", "github"]})
    assert ctx.source_as_of(defn) == min(ctx.data_as_of.values())


def test_unknown_metric_is_an_error():
    ctx = synth_ctx()
    with pytest.raises(KeyError):
        make_row(ctx, "nope.metric", ctx.weeks[0], 1.0, 1, 1.0)


def test_row_key_and_content():
    ctx = synth_ctx()
    r = make_row(ctx, "flow.cycle_time", ctx.weeks[0], 3.0, 9, 1.0, segment="defect")
    assert r.key() == ("flow.cycle_time", "EXA", "team", "defect", "week", ctx.weeks[0].id, 1)
    c = r.content()
    assert "computed_at" not in c and c["value"] == 3.0
    later = r.model_copy(update={"computed_at": datetime(2030, 1, 1, tzinfo=UTC)})
    assert later.content() == c and isinstance(r, MetricRow)


def test_make_row_not_configured_for_an_unestimated_team():
    """Sweep I1 / Ruling S9: `scale: none` counts as unestimated, whatever its review status."""
    from em.config import Estimates, Review
    ctx = synth_ctx()
    ctx.team.estimates = Estimates(scale="none", review=Review(status="detected"))
    r = make_row(ctx, "velocity.points", ctx.weeks[-1], 0.0, 20, 1.0)
    assert r.status == "not_configured" and r.value is None
    assert make_row(ctx, "flow.throughput", ctx.weeks[-1], 3.0, 20, 1.0).status == "ok"


def test_item_counts_need_no_estimates():
    """Sweep S12: item-count metrics are ok for a `scale: none` team; points metrics are not configured."""
    from em.config import Estimates, Review
    ctx = synth_ctx()
    ctx.team.estimates = Estimates(scale="none", review=Review(status="detected"))
    wk = ctx.weeks[-1]
    assert make_row(ctx, "estimation.items_completed", wk, 3.0, 3, 1.0).status == "ok"
    assert make_row(ctx, "commitment.carryover_items", ctx.cycle_periods[0], 1.0, 1, 1.0).status == "ok"
    for mid in ("velocity.points", "commitment.scope_added", "commitment.say_do"):
        assert make_row(ctx, mid, wk, 1.0, 3, 1.0).status == "not_configured", mid
