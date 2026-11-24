"""Raw facts of the synthetic team that later metric tasks rely on (synth-targets.md)."""

from datetime import timedelta

import numpy as np
import pytest

from em.periods import week_period
from em.store.jsonl import JsonlStore
from em.team import effective_engineers, local_dates
from em.model import Deploy, Issue, PullRequest
import fixtures.synth as synth
from fixtures.synth import NOW, render_table, synth_ctx, synth_store, synth_team

TZ = "Europe/Berlin"


def wk(id_: str):
    return week_period(id_, TZ)


def done_in(ctx, week_id: str):
    p = wk(week_id)
    return [t for t in ctx.timelines.values() if t.done_at and p.start <= t.done_at < p.end]


def test_deterministic():
    assert synth_team().model_dump() == synth_team().model_dump()


def test_team_config():
    cfg = synth_team().config
    assert cfg.linear_team_key == "EXA" and cfg.key == "EXA" and cfg.timezone == TZ
    assert [r.name for r in cfg.repos] == ["example-org/app"]
    for s in ("estimates", "cycles", "workflow", "work_types", "incidents", "repos", "people"):
        assert cfg.section_status(s) == "confirmed"
    assert len(cfg.people) == 5


def test_effective_engineers_w45():
    cfg = synth_team().config
    s, e = local_dates(wk("2026-W45"), TZ)
    assert effective_engineers(cfg, s, e) == pytest.approx(4.475)


def test_ctx_periods():
    ctx = synth_ctx()
    assert len(ctx.weeks) == 26 and ctx.weeks[0].id == "2026-W22" and ctx.weeks[-1].id == "2026-W47"
    assert [p.id for p in ctx.cycle_periods] == [f"cycle-{n}" for n in range(1, 14)]
    assert ctx.now == NOW
    assert [w.id for w in synth_ctx(weeks=4).weeks] == ["2026-W44", "2026-W45", "2026-W46", "2026-W47"]
    assert synth_ctx(cycles_enabled=False).cycle_periods == []


def test_w45_flow_facts():
    ctx = synth_ctx()
    items = done_in(ctx, "2026-W45")
    assert len(items) == 6
    ct = sorted((t.done_at - t.first_active_at).total_seconds() / 86400 for t in items)
    assert ct == [1.0, 1.5, 2.0, 3.0, 4.0, 5.0]
    assert np.percentile(ct, 50, method="linear") == pytest.approx(2.5)
    assert np.percentile(ct, 85, method="linear") == pytest.approx(4.25)
    act = sum(t.active_seconds for t in items)
    wait = sum(t.waiting_seconds for t in items)
    assert act / (act + wait) == pytest.approx(0.6)
    assert sum(t.points for t in items) == 17
    assert {t.work_type for t in items} == {"feature", "defect"}


def _committed(ctx, n):
    cyc = {c.number: c for c in ctx.cycles}[n]
    return [t for t in ctx.timelines.values() if t.cycle_at(cyc.starts_at) == cyc.id], cyc


def test_cycle3_commitment():
    ctx = synth_ctx()
    committed, cyc = _committed(ctx, 3)
    assert sum(t.points_at(cyc.starts_at) for t in committed) == 16
    done = [t for t in committed if t.done_at and t.done_at < cyc.ends_at]
    assert sum(t.points_at(cyc.starts_at) for t in done) == 13
    assert len(committed) - len(done) == 1  # carryover
    in_at_end = [t for t in ctx.timelines.values() if t.cycle_at(cyc.ends_at - timedelta(seconds=1)) == cyc.id]
    added = [t for t in in_at_end if t not in committed]
    assert sum(t.points_at(cyc.ends_at) for t in added) == 3
    assert all(t.done_at and t.done_at < cyc.ends_at for t in added)


def test_cycle2_commitment_uses_start_estimate():
    ctx = synth_ctx()
    committed, cyc = _committed(ctx, 2)
    assert sum(t.points_at(cyc.starts_at) for t in committed) == 11
    assert sum(t.points for t in committed) == 13
    assert sum(1 for t in committed if t.reestimated) == 1


def _merged_in(prs, week_id):
    p = wk(week_id)
    return [pr for pr in prs if pr.merged_at and p.start <= pr.merged_at < p.end]


def test_w45_pr_facts():
    d = synth_team()
    team_prs = [p for p in _merged_in(d.prs, "2026-W45") if p.linear_keys]
    assert sorted(p.number for p in team_prs) == [41, 42, 43, 44]

    def first_human(pr, reviews):
        ts = [r.submitted_at for r in reviews
              if r.pr_id == pr.id and r.author != pr.author and not r.author.endswith("[bot]")]
        return min(ts) if ts else None

    for reviews in (d.reviews, synth_ctx(bot_review_on=42).reviews):
        firsts = [first_human(p, reviews) for p in team_prs]
        assert sum(f is None for f in firsts) == 1
        hours = [(f - p.created_at).total_seconds() / 3600 for f, p in zip(firsts, team_prs) if f]
        assert np.median(hours) == 5.0
    bot = [r for r in synth_ctx(bot_review_on=42).reviews if r.author == "ci-bot[bot]"]
    human42 = [r for r in d.reviews if r.pr_id.endswith("#42")]
    assert len(bot) == 1 and bot[0].submitted_at < min(r.submitted_at for r in human42)


def test_dora_facts():
    d = synth_team()
    deps = sorted(d.deploys, key=lambda x: x.at)
    assert deps[0].baseline and not any(x.baseline for x in deps[1:])
    first_week = synth.week_of(deps[0].at)
    assert sum(1 for x in deps if synth.week_of(x.at) == first_week) == 2
    w46 = [x for x in deps if synth.week_of(x.at) == "2026-W46"]
    assert len(w46) == 4
    by_sha = {p.merge_commit_sha: p for p in d.prs if p.merge_commit_sha}
    dep7 = next(x for x in deps if x.id == "example-org/app:dep-7")
    shipped = [by_sha[s] for s in dep7.commit_shas if s in by_sha]
    assert len(shipped) == 3
    lead = sorted((dep7.at - p.first_commit_at).total_seconds() / 3600 for p in shipped)
    assert np.median(lead) == 30.0
    assert all(not any(s in by_sha for s in x.commit_shas) for x in w46 if x is not dep7)
    # every merged PR ships in at most one deploy; reverts point at a PR shipped by dep-7
    reverts = [p for p in d.prs if p.reverts_shas]
    assert len(reverts) == 1 and reverts[0].title.startswith('Revert "')
    assert reverts[0].reverts_shas[0] in dep7.commit_shas
    assert f"This reverts commit {reverts[0].reverts_shas[0]}" in reverts[0].body
    assert synth.week_of(reverts[0].merged_at) == "2026-W47"


def test_incident_linked_to_shipped_issue():
    d = synth_team()
    incidents = [i for i in d.issues if "incident" in i.labels]
    assert len(incidents) == 1 and len(incidents[0].relations) == 1
    target = {i.id: i for i in d.issues}[incidents[0].relations[0].issue_id]
    shipped = {s for x in d.deploys for s in x.commit_shas}
    prs = [p for p in d.prs if target.key in p.linear_keys]
    assert prs and prs[0].merge_commit_sha in shipped
    extra = [i for i in synth_ctx(extra_incident_unlinked=True).issues if "incident" in i.labels]
    assert len(extra) == 2
    new = next(i for i in extra if i.id != incidents[0].id)
    assert not new.relations and not new.pr_urls and synth.week_of(new.created_at) == "2026-W46"


def test_edge_cases_present():
    ctx = synth_ctx()
    tls = ctx.timelines
    assert sum(1 for t in tls.values() if t.canceled) == 1
    reopened = [t for t in tls.values()
                if [c for _, c in t.categories].count("done") >= 2 and t.categories[-1][1] == "done"]
    assert len(reopened) == 1
    assert any(e.kind == "cycle" and e.from_value and e.to_value for e in ctx.events)  # moved
    assert any(not p.linear_keys for p in ctx.prs)  # PR without a ticket
    assert any(t.done_at is None and not t.canceled for t in tls.values())  # open WIP


def test_extra_prs_and_store(tmp_path):
    pr = synth_team().prs[0].model_copy(update={"id": "example-org/app#999", "number": 999})
    assert len(synth_ctx(extra_prs=[pr]).prs) == len(synth_team().prs) + 1
    store = synth_store(tmp_path)
    assert isinstance(store, JsonlStore)
    assert len(store.load(Issue)) == len(synth_team().issues)
    assert len(store.load(PullRequest)) == len(synth_team().prs)
    assert len(store.load(Deploy)) == len(synth_team().deploys)


def test_docstring_table_matches_data():
    assert render_table(synth_team()) in synth.__doc__
