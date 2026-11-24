import json
from datetime import UTC, date, datetime, timedelta

import pytest

from em.compute import (
    annotate_xmr,
    attach_bands,
    build_context,
    compute_all,
    compute_team,
    filter_stale,
    write_snapshots,
)
from em.config import Catalogue, CatalogueParams, ProcessChange, load_catalogue
from em.metrics import flow
from em.metrics.rows import MetricRow
from em.periods import week_period
from em.stats.bands import load_bands
from fixtures.synth import CATALOGUE, DATA_AS_OF, NOW, TZ, synth_ctx, synth_store, synth_team

from conftest import snapshot_bytes

AS_OF = dict(DATA_AS_OF)
BANDS = CATALOGUE.parent / "dora_bands_2024.yaml"
SERIES_START = datetime(2026, 1, 5, tzinfo=UTC)  # a Monday


def cat() -> Catalogue:
    return load_catalogue(CATALOGUE)


def params() -> CatalogueParams:
    return cat().params


def dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def d(i: int) -> date:
    return (SERIES_START + timedelta(weeks=i)).date()


def row(i: int, value, metric_id="flow.throughput", status="ok", extras=None, start=SERIES_START):
    ps = start + timedelta(weeks=i)
    return MetricRow(
        metric_id=metric_id, team="EXA", period_kind="week", period=f"p{i:03d}", period_start=ps,
        value=value, n=0 if value is None else int(value), coverage=1.0, method_version=1,
        data_as_of=NOW, computed_at=NOW, status=status, extras=extras or {},
    )


def series_rows(values, **kw) -> list[MetricRow]:
    return [row(i, v, **kw) for i, v in enumerate(values)]


def ctx_with_rogue_metric():
    ctx = synth_ctx()
    ctx.catalogue = Catalogue(params=ctx.catalogue.params,
                              metrics=[m for m in ctx.catalogue.metrics if m.id != "flow.throughput"])
    return ctx


def synth_rows() -> list[MetricRow]:
    """Synth team rows including the open current week (W48)."""
    ctx = synth_ctx()
    ctx.weeks = [*ctx.weeks, week_period("2026-W48", TZ)]
    return compute_team(ctx)


# --------------------------------------------------------------- brief tests


def test_compute_twice_writes_nothing_second_time(tmp_path):
    store = synth_store(tmp_path)
    assert compute_all(store, [synth_team().config], cat(), NOW, AS_OF, set(), AS_OF).rows_changed > 0
    before = snapshot_bytes(tmp_path)
    assert compute_all(store, [synth_team().config], cat(), NOW + timedelta(hours=2), AS_OF, set(), AS_OF).rows_changed == 0
    assert snapshot_bytes(tmp_path) == before


def test_needs_review_workflow_yields_no_flow_numbers(tmp_path):
    team = synth_team().config; team.workflow.review.status = "needs_review"
    rows = compute_team(build_context(synth_store(tmp_path), team, cat(), NOW, AS_OF))
    flow_rows = [r for r in rows if r.metric_id.startswith("flow.")]
    assert flow_rows and all(r.status == "not_configured" and r.value is None for r in flow_rows)


def test_process_change_restarts_limits():
    rows = annotate_xmr(series_rows([10]*12 + [20]*12), [ProcessChange(date=d(12), note="x")], params())
    assert rows[0].centre == 10 and rows[-1].centre == 20


def test_uncatalogued_metric_raises():
    with pytest.raises(ValueError):
        compute_team(ctx_with_rogue_metric())


def test_stale_source_open_period_not_written():
    rows = synth_rows()
    assert any(r.metric_id.startswith("pr.") and r.period == "2026-W48" for r in rows)
    rows = filter_stale(rows, {"github"}, cat(), {"github": dt("2026-11-20T00:00:00Z")})
    assert not any(r.metric_id.startswith("pr.") and r.period == "2026-W48" for r in rows)


# ------------------------------------------------------------ further tests


def test_build_context_uses_ctx_now_and_team_weeks(tmp_path):
    ctx = build_context(synth_store(tmp_path), synth_team().config, cat(), NOW, AS_OF)
    assert ctx.now == NOW and ctx.data_as_of == AS_OF
    ids = [w.id for w in ctx.weeks]
    assert "2026-W22" in ids and ids[-1] == "2026-W48"  # W48 (open) contains NOW
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    assert [p.id for p in ctx.cycle_periods][:2] == ["cycle-1", "cycle-2"]


def test_build_context_passes_ctx_now_to_timelines(tmp_path, monkeypatch):
    import em.compute as compute
    seen = {}
    real = compute.build_timelines

    def spy(issues, events, team, now=None):
        seen["now"] = now
        return real(issues, events, team, now=now)

    monkeypatch.setattr(compute, "build_timelines", spy)
    build_context(synth_store(tmp_path), synth_team().config, cat(), NOW, AS_OF)
    assert seen["now"] == NOW


def test_uncatalogued_row_from_module_raises(monkeypatch):
    real = flow.compute_flow

    def rogue(ctx):
        rows = real(ctx)
        return [*rows, rows[0].model_copy(update={"metric_id": "flow.rogue"})]

    monkeypatch.setattr("em.compute.compute_flow", rogue)
    with pytest.raises(ValueError, match="flow.rogue"):
        compute_team(synth_ctx())


def test_xmr_sets_limits_and_signals():
    rows = annotate_xmr(series_rows([10, 12] * 6 + [40]), [], params())
    assert rows[0].centre == pytest.approx(rows[-1].centre) and rows[0].upper is not None
    assert "beyond_limit" in rows[-1].signals and not rows[0].signals
    assert all(r.provisional for r in rows)  # 13 points < baseline_max 20


def test_xmr_includes_zero_weeks():  # R4
    rows = annotate_xmr(series_rows([0.0] * 4 + [4.0] * 4), [], params())
    assert all(r.status == "ok" for r in rows)
    assert rows[0].centre == pytest.approx(2.0)


def test_open_period_excluded_from_xmr():  # R5
    vals = [10, 12] * 5
    rows = series_rows(vals) + [row(10, 1000.0, extras={"open_period": True})]
    out = annotate_xmr(rows, [], params())
    closed_centre = sum(vals) / len(vals)
    assert out[0].centre == pytest.approx(closed_centre)
    assert out[-1].signals == [] and out[-1].status == "ok"
    assert out[-1].centre == pytest.approx(closed_centre)


def test_short_era_marks_ok_rows_insufficient():
    rows = series_rows([10.0] * 5) + [row(5, None, status="not_configured"), row(6, 3.0, status="low_n")]
    out = annotate_xmr(rows, [], params())
    assert [r.status for r in out] == ["insufficient_data"] * 5 + ["not_configured", "low_n"]
    assert out[0].value == 10.0 and out[0].centre is None and out[0].signals == []


def test_proposed_change_and_other_metric_change_do_not_split():
    rows = series_rows([10] * 12 + [20] * 12)
    changes = [ProcessChange(date=d(12), note="p", proposed=True),
               ProcessChange(date=d(12), note="o", metrics=["pr.size"])]
    out = annotate_xmr(rows, changes, params())
    assert out[0].centre == out[-1].centre == pytest.approx(14)  # baseline: first 20 points


def test_process_change_compared_in_team_local_date():
    # Monday 00:00 Berlin = Sunday 22:00/23:00 UTC; a change dated that Monday starts the era
    start = datetime(2026, 1, 4, 23, 0, tzinfo=UTC)  # 2026-01-05 00:00 CET
    rows = [row(i, 10.0 if i < 8 else 20.0, start=start) for i in range(16)]
    change = ProcessChange(date=date(2026, 3, 2), note="x")  # local Monday of row 8
    out = annotate_xmr(rows, [change], params(), tz=TZ)
    assert out[7].centre == 10 and out[8].centre == 20
    utc = annotate_xmr(rows, [change], params())  # UTC dates: row 8 starts on Sunday
    assert utc[8].centre != 20


def test_attach_bands():
    rows = [row(0, 6.0, metric_id="dora.deploy_frequency"),
            row(0, 0.5, metric_id="dora.change_failure_rate"),
            row(0, None, metric_id="dora.lead_time", status="low_n"),
            row(0, 3.0, metric_id="flow.throughput")]
    out = attach_bands(rows, load_bands(BANDS))
    assert [r.band for r in out] == ["elite", "low", None, None]


def test_filter_stale_keeps_closed_and_unrelated():
    rows = [row(0, 1.0, metric_id="pr.size"), row(0, 1.0, metric_id="flow.throughput"),
            row(0, 1.0, metric_id="dora.change_failure_rate")]
    last = {"github": SERIES_START + timedelta(days=3)}
    kept = filter_stale(rows, {"github"}, cat(), last)
    assert [r.metric_id for r in kept] == ["flow.throughput"]
    later = {"github": SERIES_START + timedelta(days=8)}
    assert len(filter_stale(rows, {"github"}, cat(), later)) == 3
    assert len(filter_stale(rows, set(), cat(), {})) == 3


def test_write_snapshots_deterministic_and_upserts(tmp_path):
    from em.store.jsonl import JsonlStore

    store = JsonlStore(tmp_path)
    rows = series_rows([3.0, 1.0, 2.0, 5.0, 4.0, 6.0])
    assert write_snapshots(store, list(reversed(rows))) == 6
    files = sorted((tmp_path / "snapshots" / "metrics").glob("*.jsonl"))
    assert [f.name for f in files] == ["2026-01.jsonl", "2026-02.jsonl"]
    text = files[0].read_text(encoding="utf-8")
    lines = text.split("\n")
    assert text.endswith("\n") and lines[-1] == ""
    ids = [json.loads(x)["id"] for x in lines[:-1]]
    assert ids == sorted(ids)
    for x in lines[:-1]:
        assert x == json.dumps(json.loads(x), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    before = snapshot_bytes(tmp_path)
    later = [r.model_copy(update={"computed_at": NOW + timedelta(days=1)}) for r in rows]
    assert write_snapshots(store, later) == 0 and snapshot_bytes(tmp_path) == before
    changed = [rows[0].model_copy(update={"value": 9.0}), *rows[1:]]
    assert write_snapshots(store, changed) == 1
    assert '"value":9.0' in files[0].read_text(encoding="utf-8")


def test_compute_all_returns_proposals_and_writes(tmp_path):
    from em.config import Person

    store = synth_store(tmp_path)
    team = synth_team().config
    assert compute_all(store, [team], cat(), NOW, AS_OF, set(), AS_OF).proposals == []  # ed alone < 20%
    team.people += [Person(id=f"new{i}", name=f"New {i}", team_start=date(2026, 9, 1)) for i in range(4)]
    res = compute_all(store, [team], cat(), NOW, AS_OF, set(), AS_OF)
    assert res.proposals and all(p.proposed for p in res.proposals)
    assert min(p.date for p in res.proposals) >= date(2026, 8, 1)
    assert (tmp_path / "snapshots" / "metrics" / "2026-11.jsonl").exists()
