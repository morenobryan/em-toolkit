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


def test_recompute_with_fresher_data_as_of_writes_nothing(tmp_path):
    # final finding 7: a new sync advances data_as_of and now; when no value, limit or
    # status changed, no snapshot row is rewritten (data_as_of is not change-relevant).
    store = synth_store(tmp_path)
    compute_all(store, [synth_team().config], cat(), NOW, AS_OF, set(), AS_OF)
    before = snapshot_bytes(tmp_path)
    later = NOW + timedelta(hours=2)
    fresher = {s: t + timedelta(hours=2) for s, t in AS_OF.items()}
    assert compute_all(store, [synth_team().config], cat(), later, fresher, set(), fresher).rows_changed == 0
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

    def spy(issues, events, team, now=None, **kw):
        seen["now"] = now
        return real(issues, events, team, now=now, **kw)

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


# ------------------------------------------------- R7 series start, stale, duplicates


def done_issue(iid: str, created: datetime, started: datetime, done: datetime):
    from em.model import Issue, IssueEvent

    issue = Issue(id=iid, key=iid.upper(), team_id="team-exa", title="old", cycle_id=None,
                  assignee_id="lin-ada", state_id="state-done", created_at=created,
                  started_at=started, completed_at=done, updated_at=done)
    evs = [IssueEvent(id=f"{iid}:h00:state", issue_id=iid, at=started, kind="state",
                      from_value="state-todo", to_value="state-in-progress"),
           IssueEvent(id=f"{iid}:h01:state", issue_id=iid, at=done, kind="state",
                      from_value="state-in-progress", to_value="state-done")]
    return [issue, *evs]


def _at(week: int, day: int = 2) -> datetime:
    return week_period(f"2026-W{week:02d}", TZ).start + timedelta(days=day, hours=12)


AREA_OF = {"flow": "flow", "estimation": "estimation", "team": "engineers", "pr": "pr"}


def test_no_rows_before_area_start_and_starts_persisted(tmp_path):
    store = synth_store(tmp_path)
    ctx = build_context(store, synth_team().config, cat(), NOW, AS_OF)
    assert ctx.series_start["flow"] == "2026-W22" and ctx.series_start["pr"] == "2026-W22"
    assert store.read_state("series_start") == {"EXA": dict(ctx.series_start)}
    rows = compute_team(ctx)
    for r in rows:
        area = AREA_OF.get(r.metric_id.split(".")[0])
        if area and r.period_kind in ("week", "window"):
            assert r.period >= ctx.series_start[area], r


def test_moved_series_start_governs_cycle_rows(tmp_path):
    """Sweep C1 / Ruling S8: `em baseline reset --series-start` moves the velocity start, and
    cycles that end on or before that week's start emit no rows."""
    store = synth_store(tmp_path)
    from em.compute import ISSUE_AREAS
    store.write_state("series_start", {"EXA": dict.fromkeys(ISSUE_AREAS, "2026-W30")})
    ctx = build_context(store, synth_team().config, cat(), NOW, AS_OF)
    cycles = {r.period for r in compute_team(ctx) if r.period_kind == "cycle"}
    first = week_period("2026-W30", ctx.team.timezone).start
    kept = {p.id for p in ctx.cycle_periods if p.end > first}
    assert cycles and cycles <= kept
    assert "cycle-4" not in cycles and "cycle-5" in cycles  # cycle-5 starts in W30


def test_old_created_issue_moves_neither_start_nor_limits(tmp_path):
    base_store = synth_store(tmp_path / "a")
    old_store = synth_store(tmp_path / "b")
    old_store.upsert(done_issue("exa-950", datetime(2019, 3, 1, tzinfo=UTC), _at(45), _at(45, 3)))
    a = build_context(base_store, synth_team().config, cat(), NOW, AS_OF)
    b = build_context(old_store, synth_team().config, cat(), NOW, AS_OF)
    assert a.series_start == b.series_start and a.weeks == b.weeks

    def lim(rows):
        return {r.key(): (r.centre, r.upper, r.lower) for r in rows
                if r.period_kind == "week" and r.metric_id.split(".")[0] in ("flow", "estimation", "team")}

    assert lim(compute_team(a)) == lim(compute_team(b))


def test_persisted_start_survives_older_done_issue(tmp_path):
    store = synth_store(tmp_path)
    compute_all(store, [synth_team().config], cat(), NOW, AS_OF, set(), AS_OF)
    saved = store.read_state("series_start")
    store.upsert(done_issue("exa-951", _at(10, 0), _at(10, 1), _at(10, 3)))  # synced later, older
    compute_all(store, [synth_team().config], cat(), NOW, AS_OF, set(), AS_OF)
    assert store.read_state("series_start") == saved
    ctx = build_context(store, synth_team().config, cat(), NOW, AS_OF)
    assert ctx.series_start["flow"] == "2026-W22"
    assert not [r for r in compute_team(ctx) if r.metric_id.startswith("flow.") and r.period < "2026-W22"]


def test_stale_rows_excluded_from_xmr(monkeypatch):
    # 10 complete weeks around 11, then 10 weeks of incomplete (stale) huge values
    monkeypatch.setattr("em.compute.compute_pr",
                        lambda ctx: series_rows([10.0, 12.0] * 5 + [1000.0] * 10, metric_id="pr.size"))
    ctx = synth_ctx()
    cutoff = SERIES_START + timedelta(weeks=10)  # rows 0-9 end on or before it
    full = [r for r in compute_team(ctx) if r.metric_id == "pr.size"]
    stale = [r for r in compute_team(ctx, failed_sources={"github"}, last_success={"github": cutoff})
             if r.metric_id == "pr.size"]
    assert len(full) == 20 and len(stale) == 10
    assert all(r.centre == pytest.approx(11.0) and not r.signals for r in stale)
    assert full[0].centre == pytest.approx(505.5)  # what an unfiltered baseline would give


def test_write_snapshots_rejects_duplicate_keys(tmp_path):
    from em.store.jsonl import JsonlStore

    r = row(0, 1.0)
    with pytest.raises(ValueError, match="duplicate"):
        write_snapshots(JsonlStore(tmp_path), [r, r.model_copy(update={"value": 2.0})])


def _gone_ctx(tmp_path, issues, events=()):
    from em.compute import build_context
    from em.store.jsonl import JsonlStore
    store = JsonlStore(tmp_path)
    store.upsert([*issues, *events])
    return build_context(store, synth_team().config, cat(), NOW, AS_OF)


def _rows(ctx, metric):
    from em.metrics.flow import compute_flow
    return {r.period: r.value for r in compute_flow(ctx) if r.metric_id == metric}


def test_issue_gone_while_open_ends_at_gone_at_but_keeps_its_past(tmp_path):
    """Ruling S5: going (archived or trashed while open, or missing on recheck) ends an issue's
    life as a cancel at gone_at; its past weeks still count it."""
    from em.model import Issue, IssueEvent
    team = synth_team().config
    # gone on Monday of the current week: the previous week ended with the issue still open
    created, started, gone = NOW - timedelta(days=30), NOW - timedelta(days=28), NOW - timedelta(days=1)
    issue = Issue(id="g", key="EXA-1", team_id=team.linear_team_id, title="x", state_id="state-in-progress",
                  created_at=created, started_at=started, updated_at=gone, archived_at=gone, gone_at=gone)
    ev = IssueEvent(id="e:state", issue_id="g", at=started, kind="state",
                    from_value="state-todo", to_value="state-in-progress")
    # a done issue starts the weekly series (Ruling R7)
    early = Issue(id="e", key="EXA-9", team_id=team.linear_team_id, title="x", state_id="state-done",
                  created_at=created - timedelta(days=10), started_at=created - timedelta(days=9),
                  completed_at=created - timedelta(days=8), updated_at=created)
    ctx = _gone_ctx(tmp_path, [issue, early], [ev])
    assert sorted(i.id for i in ctx.issues) == ["e", "g"]  # not erased
    tl = ctx.timelines["g"]
    assert tl.category_at(gone - timedelta(days=1)) == "active" and tl.category_at(NOW) == "canceled"
    wip = _rows(ctx, "flow.wip")
    weeks = sorted(wip)
    assert wip[weeks[-2]] == 1.0 and wip[weeks[-1]] == 0.0  # a past week counts it, the current one does not


def test_completed_then_trashed_issue_still_counts_in_past_throughput(tmp_path):
    from em.model import Issue, IssueEvent
    team = synth_team().config
    created, started, done = NOW - timedelta(days=30), NOW - timedelta(days=28), NOW - timedelta(days=20)
    gone = NOW - timedelta(days=2)
    issue = Issue(id="d", key="EXA-2", team_id=team.linear_team_id, title="x", state_id="state-done",
                  created_at=created, started_at=started, completed_at=done, updated_at=gone,
                  trashed=True, archived_at=gone, gone_at=gone)
    evs = [IssueEvent(id="e1:state", issue_id="d", at=started, kind="state", from_value="state-todo",
                      to_value="state-in-progress"),
           IssueEvent(id="e2:state", issue_id="d", at=done, kind="state", from_value="state-in-progress",
                      to_value="state-done")]
    ctx = _gone_ctx(tmp_path, [issue], evs)
    tl = ctx.timelines["d"]
    assert tl.done_at == done and not tl.canceled and tl.category_at(NOW) == "done"
    assert sum(_rows(ctx, "flow.throughput").values()) == 1.0


def _moved_issue_records(team, extra_events=()):
    from em.model import Issue, IssueEvent, State
    t0 = NOW - timedelta(days=20)
    states = [State(id="a-todo", team_id="team-a", name="Todo", type="unstarted"),
              State(id="a-doing", team_id="team-a", name="Doing", type="started")]
    issue = Issue(id="m", key="EXA-5", team_id=team.linear_team_id, title="x", state_id="state-in-progress",
                  created_at=t0, started_at=t0 + timedelta(days=1), updated_at=t0 + timedelta(days=5))
    evs = [IssueEvent(id="h1:state", issue_id="m", at=t0 + timedelta(days=1), kind="state",
                      from_value="a-todo", to_value="a-doing"),
           IssueEvent(id="h2:state", issue_id="m", at=t0 + timedelta(days=5), kind="state",
                      from_value="a-doing", to_value="state-in-progress"),  # moved to our team
           *extra_events]
    done = Issue(id="e", key="EXA-9", team_id=team.linear_team_id, title="x", state_id="state-done",
                 created_at=t0 - timedelta(days=10), started_at=t0 - timedelta(days=9),
                 completed_at=t0 - timedelta(days=8), updated_at=t0)  # starts the weekly series
    return [*states, issue, done, *evs], t0


def test_issue_moved_from_another_team_uses_that_teams_state_types(tmp_path):
    """Ruling S7: a moved issue's history holds the old team's state ids; they are categorised by
    the stored State's type instead of crashing the new team's compute."""
    from em.model import IssueEvent
    team = synth_team().config
    ghost = IssueEvent(id="h0:state", issue_id="m", at=NOW - timedelta(days=19), kind="state",
                       from_value="gone-state", to_value="a-todo")  # no State record: ignored
    records, t0 = _moved_issue_records(team, [ghost])
    ctx = _gone_ctx(tmp_path, records)
    tl = ctx.timelines["m"]
    assert tl.first_active_at == t0 + timedelta(days=1)
    assert tl.category_at(t0 + timedelta(days=2)) == "active" and tl.category_at(NOW) == "active"
    wip = _rows(ctx, "flow.wip")
    assert wip[max(wip)] == 1.0


def test_unknown_state_of_our_own_team_still_raises(tmp_path):
    import pytest

    from em.model import IssueEvent, State
    team = synth_team().config
    ours = State(id="state-unmapped", team_id=team.linear_team_id, name="New", type="started")
    ev = IssueEvent(id="h9:state", issue_id="m", at=NOW - timedelta(days=2), kind="state",
                    from_value="state-in-progress", to_value="state-unmapped")
    records, _ = _moved_issue_records(team, [ev])
    with pytest.raises(KeyError, match="state-unmapped"):
        _gone_ctx(tmp_path, [*records, ours])


def test_window_rows_are_stored_once_after_the_series_start_moves(tmp_path):
    """Sweep I4 / Ruling S11: a window row's partition is its week's start, not its (moving) period_start."""
    from collections import Counter

    from em.metrics.estimation import compute_estimation
    from em.store.jsonl import JsonlStore

    store = JsonlStore(tmp_path)
    ctx = synth_ctx()
    ids = [w.id for w in ctx.weeks]

    def stored():
        keys = Counter()
        for p in sorted((tmp_path / "snapshots" / "metrics").glob("*.jsonl")):
            for obj in store.read_partition(f"snapshots/metrics/{p.name}").values():
                keys[(obj["metric_id"], obj["segment"], obj["period"], obj["period_kind"])] += 1
        return keys

    ctx.series_start = {"estimation": ids[0]}
    write_snapshots(store, [r for r in compute_estimation(ctx) if r.period_kind == "window"])
    ctx.series_start = {"estimation": ids[6]}
    write_snapshots(store, [r for r in compute_estimation(ctx) if r.period_kind == "window"])
    assert stored() and max(stored().values()) == 1
    # A store already holding the old copy in another partition heals on the next write.
    stale = next(r for r in compute_estimation(ctx) if r.period_kind == "window")
    old = stale.model_copy(update={"period_start": stale.period_start - timedelta(days=60)})
    part = f"snapshots/metrics/{old.period_start.astimezone(UTC).strftime('%Y-%m')}.jsonl"
    cur = store.read_partition(part)
    from em.compute import snapshot_id

    cur[snapshot_id(old)] = {"id": snapshot_id(old), **old.model_dump(mode="json")}
    store.write_partition(part, cur)
    assert max(stored().values()) == 2
    write_snapshots(store, [r for r in compute_estimation(ctx) if r.period_kind == "window"])
    assert max(stored().values()) == 1
