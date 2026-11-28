import hashlib
from dataclasses import replace
from datetime import timedelta
from statistics import median

import pytest

from conftest import NOW
from em.compare.values import COMPARED, REQUIRES, TeamValue, comparison_headcount, our_values, team_values
from em.compare import values as values_mod
from em.compare.values import weekly_headcount, window_periods
from em.compute import compute_team
from em.model import PullRequest, PrReview
from fixtures.comparefix import compare_world, world_ctx
from fixtures.synth import REPO, at, synth_ctx

WINDOW, MIN_WEEKS = 12, 6


@pytest.fixture(autouse=True, scope="module")
def memo_compute_team():
    """compute_team is the slow part; identical (config, data) inputs give identical rows."""
    import em.compute as compute_mod
    cache, real = {}, values_mod.compute_team
    from dataclasses import replace as dc_replace
    saved = compute_mod.compute_estimation

    def quick_estimation(ctx):  # the bootstrap CI is the slow part; rho (the compared value) ignores it
        params = ctx.catalogue.params.model_copy(update={"bootstrap_resamples": 10})
        return saved(dc_replace(ctx, catalogue=ctx.catalogue.model_copy(update={"params": params})))

    compute_mod.compute_estimation = quick_estimation

    def digest(records) -> str:
        """Ids plus updated_at (where a record has one): an edited record changes the key, not only a
        changed count."""
        h = hashlib.sha256()
        for line in sorted(f"{r.id}|{getattr(r, 'updated_at', '')}" for r in records):
            h.update(line.encode() + b"\n")
        return h.hexdigest()

    def cached(ctx):
        key = (ctx.team.model_dump_json(), ctx.now, tuple(w.id for w in ctx.weeks), digest(ctx.issues),
               digest(ctx.events), digest(ctx.reviews), digest(ctx.deploys), digest(ctx.cycles),
               tuple((p.id, p.updated_at, p.merged_at, tuple(p.linear_keys)) for p in ctx.prs),
               tuple(sorted(ctx.series_start.items())))
        if key not in cache:
            cache[key] = real(ctx)
        return cache[key]

    values_mod.compute_team = cached
    yield
    values_mod.compute_team = real
    compute_mod.compute_estimation = saved


def vals(ctx, cfg=None, confirmed=frozenset(), has_linear=True, headcount=None, shared=(), window=WINDOW):
    out = team_values(ctx, cfg or ctx.team, set(confirmed), has_linear, window, MIN_WEEKS, headcount,
                      shared_repos=set(shared))
    return {v.metric: v for v in out}


def extra_pr(n, author, merged, key="EXA-1"):
    return PullRequest(id=f"{REPO}#{n}", repo=REPO, number=n, author=author, title="t", body="", head_ref="x",
                       created_at=merged - timedelta(hours=5), merged_at=merged, merge_commit_sha=f"sha{n}",
                       first_commit_at=merged - timedelta(hours=6), additions=1, deletions=1,
                       linear_keys=[key], updated_at=merged)


def test_compared_covers_ten_metrics_in_order():
    assert len(COMPARED) == 10 and COMPARED[0] == "team.throughput_per_engineer"
    assert set(REQUIRES) == set(COMPARED)
    assert {v.metric for v in our_values(synth_ctx(), synth_ctx().team, WINDOW, MIN_WEEKS)} == set(COMPARED)


def test_headcount_max_of_linear_and_github_no_reviewers():
    # W46: 4 Linear completers; 7 extra attributed PR authors merge that week, plus 9 reviewers who count for nothing.
    merged = [extra_pr(900 + i, f"author{i}", at(46, 1, 8 + i)) for i in range(7)]
    revs = [PrReview(id=f"r{i}", pr_id=merged[0].id, author=f"rev{i}", state="APPROVED",
                     submitted_at=at(46, 2)) for i in range(9)]
    ctx = synth_ctx(extra_prs=merged, extra_reviews=revs)
    w46 = next(w for w in ctx.weeks if w.id == "2026-W46")
    w45 = next(w for w in ctx.weeks if w.id == "2026-W45")
    done46 = {t.assignee_id for t in ctx.timelines.values() if t.done_at and w46.start <= t.done_at < w46.end}
    authors46 = {p.author for p in ctx.prs if p.merged_at and w46.start <= p.merged_at < w46.end}
    assert len(done46) <= 4 and len(authors46) >= 7
    assert weekly_headcount(ctx, w46) == len(authors46) > len(done46)
    raw = [weekly_headcount(ctx, w) for w in ctx.weeks if w.id in ("2026-W43", "2026-W44", "2026-W45", "2026-W46")]
    smoothed = comparison_headcount(ctx, [w45, w46])
    assert smoothed[1] == pytest.approx(sum(raw) / 4)
    assert len(smoothed) == 2


def test_headcount_linear_side_wins_when_larger():
    ctx = synth_ctx()
    w45 = next(w for w in ctx.weeks if w.id == "2026-W45")
    done = {t.assignee_id for t in ctx.timelines.values() if t.done_at and w45.start <= t.done_at < w45.end}
    authors = {p.author for p in ctx.prs if p.merged_at and w45.start <= p.merged_at < w45.end}
    assert len(done) > len(authors)
    assert weekly_headcount(ctx, w45) == len(done)


def test_needs_review_section_excludes_team():
    ctx = synth_ctx()
    ctx.team.estimates.review.status = "needs_review"
    out = vals(ctx)
    for m in ("commitment.say_do", "velocity.cv", "estimation.signal_strength"):
        assert not out[m].eligible and "estimates" in out[m].reason
    assert out["flow.cycle_time"].eligible
    # Bryan confirming the section brings the team back for those metrics
    again = vals(ctx, confirmed={"estimates"})
    assert again["estimation.signal_strength"].eligible


def test_no_cycles_excludes_say_do_and_cv():
    ctx = synth_ctx(cycles_enabled=False)
    out = vals(ctx)
    assert not out["commitment.say_do"].eligible and out["commitment.say_do"].reason == "no cycles"
    assert not out["velocity.cv"].eligible and out["velocity.cv"].reason == "no cycles"
    assert out["flow.cycle_time"].eligible and out["estimation.signal_strength"].eligible


def test_github_only_team_only_pr_metrics():
    ctx = synth_ctx(attribution="whole_repo")
    out = vals(ctx, has_linear=False)
    assert {m for m, v in out.items() if v.eligible} == {
        "pr.time_to_first_review", "pr.time_to_merge", "dora.deploy_frequency"}
    assert out["flow.cycle_time"].reason == "Linear not readable"
    # in a shared repo, even those need Linear-key attribution
    shared = vals(ctx, has_linear=False, shared={REPO})
    assert not any(v.eligible for v in shared.values())
    assert "shared repo" in shared["pr.time_to_merge"].reason
    assert "shared repo" in shared["dora.deploy_frequency"].reason
    assert out["dora.change_failure_rate"].reason == "Linear not readable"


def test_incident_label_required_for_cfr_and_recovery():
    ctx = synth_ctx()
    ctx.team.incidents.review.status = "detected"
    out = vals(ctx)
    for m in ("dora.change_failure_rate", "dora.recovery_time"):
        assert not out[m].eligible and out[m].reason == "incident label not confirmed"
    assert out["dora.deploy_frequency"].eligible
    assert vals(ctx, confirmed={"incidents"})["dora.change_failure_rate"].eligible


def test_deploy_source_must_be_confirmed():
    ctx = synth_ctx()
    ctx.team.repos[0].review.status = "detected"
    out = vals(ctx)
    assert not out["dora.deploy_frequency"].eligible and out["dora.deploy_frequency"].reason == "deploy source not confirmed"


def test_thin_data_not_eligible():
    ctx = synth_ctx()
    ctx.series_start = {a: "2026-W43" for a in ("flow", "estimation", "velocity", "engineers", "forecast", "pr")}
    ctx.weeks = [w for w in ctx.weeks if w.id >= "2026-W43"]
    out = vals(ctx)
    ct = out["flow.cycle_time"]
    assert ct.weeks_with_data == 5 and not ct.eligible and ct.reason == "not enough weeks"
    assert ct.value is not None  # still reported, just not eligible for a range


def test_window_median_value():
    ctx = synth_ctx()
    out = vals(ctx, headcount=[2.0] * WINDOW)
    tp = out["team.throughput_per_engineer"]
    # weekly throughput W36..W47: 3 4 2 4 3 3 4 3 3 6 4 2 -> median 3 -> 3 / 2 engineers
    assert tp.value == pytest.approx(1.5) and tp.weeks_with_data == 12 and tp.eligible
    assert [round(x * 2) for x in tp.weekly] == [3, 4, 2, 4, 3, 3, 4, 3, 3, 6, 4, 2]
    rows = [r for r in compute_team(ctx) if r.metric_id == "flow.cycle_time" and r.period_kind == "week"
            and "2026-W36" <= r.period <= "2026-W47" and r.value is not None]
    ct = out["flow.cycle_time"]
    assert ct.value == pytest.approx(median(r.value for r in rows))
    assert len(ct.weekly) == WINDOW and ct.weeks_with_data == len(rows)


def test_headcount_length_must_match_window():
    with pytest.raises(ValueError):
        vals(synth_ctx(), headcount=[1.0, 2.0])


def test_window_periods_are_closed_weeks():
    ctx = synth_ctx()
    ps = window_periods(ctx, 12)
    assert [p.id for p in ps][0] == "2026-W36" and ps[-1].id == "2026-W47"


def test_shared_repo_dora_counts_only_attributed_deploys():
    ctx = synth_ctx(attribution="whole_repo")  # would count every deploy in the repo
    owned = vals(ctx)["dora.deploy_frequency"].weekly
    shared = vals(ctx, shared={REPO})["dora.deploy_frequency"]
    assert owned[-2] == 4.0  # W46: dep-7..10, whole repo
    assert shared.weekly[-2] == 1.0 and shared.weekly[-1] == 2.0  # only deploys shipping linked PRs
    assert shared.eligible


def test_compare_shaped_store_yields_metrics(tmp_path):
    ours, ours_cfg, teams = compare_world(1, NOW, root=tmp_path)
    t1 = teams["t1"]
    ctx = world_ctx(t1.store, t1.cfg, NOW)
    assert ctx.team.linear_team_key == "t1"
    hc = comparison_headcount(ctx, window_periods(ctx, WINDOW))
    out = vals(ctx, headcount=hc)
    for m in ("team.throughput_per_engineer", "flow.cycle_time", "pr.time_to_first_review", "pr.time_to_merge",
              "dora.deploy_frequency", "dora.change_failure_rate", "commitment.say_do"):
        assert out[m].value is not None and out[m].eligible, (m, out[m])
    assert out["team.throughput_per_engineer"].value > 0
    # same shape as our own store: neutral keys and opaque authors change nothing
    ours_out = vals(world_ctx(ours, ours_cfg, NOW))
    assert out["flow.cycle_time"].value == pytest.approx(ours_out["flow.cycle_time"].value)
    assert out["pr.time_to_merge"].value == pytest.approx(ours_out["pr.time_to_merge"].value)
    assert out["dora.deploy_frequency"].value == pytest.approx(ours_out["dora.deploy_frequency"].value)


def test_compare_world_variants(tmp_path):
    _, _, teams = compare_world(3, NOW, {"t2": {"weeks": 5}, "t3": {"cycles": False}}, root=tmp_path)
    thin = vals(world_ctx(teams["t2"].store, teams["t2"].cfg, NOW))
    assert not thin["flow.cycle_time"].eligible and thin["flow.cycle_time"].weeks_with_data == 5
    nocyc = vals(world_ctx(teams["t3"].store, teams["t3"].cfg, NOW))
    assert nocyc["commitment.say_do"].reason == "no cycles"


def test_our_values_uses_real_config():
    ctx = synth_ctx()
    out = {v.metric: v for v in our_values(ctx, ctx.team, WINDOW, MIN_WEEKS)}
    assert out["team.throughput_per_engineer"].value is not None
    assert all(isinstance(v, TeamValue) for v in out.values())


def test_shared_repo_recovery_not_attributable_but_cfr_stays():
    ctx = synth_ctx()
    out = vals(ctx, shared={REPO})
    assert out["dora.recovery_time"].reason == "shared repo: recovery not attributable"
    assert not out["dora.recovery_time"].eligible
    assert out["dora.deploy_frequency"].eligible and out["dora.change_failure_rate"].eligible
    assert vals(ctx)["dora.recovery_time"].reason != "shared repo: recovery not attributable"


def test_inputs_not_mutated():
    ctx = synth_ctx()
    ctx.team.estimates.review.status = "needs_review"
    before = ctx.team.model_dump()
    vals(ctx, confirmed={"estimates"}, shared={REPO})
    comparison_headcount(ctx, window_periods(ctx, WINDOW), confirmed={"estimates"}, shared_repos={REPO})
    our_values(ctx, ctx.team, WINDOW, MIN_WEEKS)
    assert ctx.team.model_dump() == before


def test_early_weeks_smooth_over_fewer_than_four():
    ctx = synth_ctx()
    first = ctx.weeks[:2]
    raw = [float(weekly_headcount(ctx, w)) for w in first]
    got = comparison_headcount(ctx, first)
    assert got[0] == pytest.approx(raw[0]) and got[1] == pytest.approx(sum(raw) / 2)


def test_zero_headcount_week_gives_none():
    ctx = synth_ctx()
    hc = [2.0] * WINDOW
    hc[3] = 0.0
    tp = vals(ctx, headcount=hc)["team.throughput_per_engineer"]
    assert tp.weekly[3] is None and tp.weekly[2] is not None and tp.weeks_with_data == 11


def test_repo_scope_dora_rows_ignored(monkeypatch):
    ctx = synth_ctx()
    real = values_mod.compute_team

    def with_repo_rows(c):
        rows = real(c)
        extra = [r.model_copy(update={"scope": "repo", "value": 999.0})
                 for r in rows if r.metric_id == "dora.deploy_frequency"]
        return [*rows, *extra]

    monkeypatch.setattr(values_mod, "compute_team", with_repo_rows)
    out = vals(ctx)["dora.deploy_frequency"]
    assert out.value is not None and out.value < 10 and 999.0 not in out.weekly


def test_workflow_needs_review_excludes_throughput_and_cycle_time():
    ctx = synth_ctx()
    ctx.team.workflow.review.status = "needs_review"
    out = vals(ctx, headcount=[2.0] * WINDOW)
    for m in ("team.throughput_per_engineer", "flow.cycle_time"):
        assert not out[m].eligible and out[m].reason == "workflow needs review"


def test_repos_needs_review_excludes_pr_and_dora():
    ctx = synth_ctx()
    ctx.team.repos[0].review.status = "needs_review"
    out = vals(ctx)
    for m in ("pr.time_to_merge", "pr.time_to_first_review", "dora.deploy_frequency", "dora.change_failure_rate"):
        assert not out[m].eligible
    assert out["pr.time_to_merge"].reason == "repos needs review"


def test_running_cycle_never_enters_cycle_metrics():
    from fixtures.synth import at
    ctx = synth_ctx(now=at(47, 2))  # Wed W47: cycle-13 (W46-W47) is still running
    rows = compute_team(ctx)
    running = [r for r in rows if r.period_kind == "cycle" and r.period == "cycle-13"]
    assert running and all(r.extras.get("open_period") for r in running)
    out = vals(ctx)
    closed = {r.period for r in rows if r.metric_id == "commitment.say_do" and r.period_kind == "cycle"
              and not r.extras.get("open_period") and r.value is not None}
    assert "cycle-13" not in closed
    assert len([x for x in out["commitment.say_do"].weekly if x is not None]) <= len(closed)
    assert out["commitment.say_do"].weekly == [r.value for r in sorted(
        (r for r in rows if r.metric_id == "commitment.say_do" and r.period_kind == "cycle"
         and not r.extras.get("open_period") and r.period_start >= window_periods(ctx, WINDOW)[0].start),
        key=lambda r: r.period_start)]


def test_memo_key_sees_edited_records():
    """M-7: the compute_team memo is keyed on ids plus updated_at, so an edited issue (same count) is
    a cache miss, while the unchanged context still hits."""
    ctx = synth_ctx()
    first = values_mod.compute_team(ctx)
    assert values_mod.compute_team(ctx) is first
    issue = ctx.issues[0]
    edited = replace(ctx, issues=[issue.model_copy(update={"updated_at": issue.updated_at + timedelta(seconds=1)}),
                                  *ctx.issues[1:]])
    assert len(edited.issues) == len(ctx.issues)
    assert values_mod.compute_team(edited) is not first
