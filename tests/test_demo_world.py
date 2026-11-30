"""The fake issue worlds: deterministic, event-sourced, and carrying the stories' signals."""

from pathlib import Path
from datetime import UTC, datetime, timedelta
from statistics import median

from em.compute import build_context
from em.config import SECTIONS, load_catalogue
from em.demo.projects import tracked_projects
from em.demo.stories import COMPARISON_TEAMS, OWN_TEAMS, SLIPPING
from em.demo.github import merge_sha
from em.demo.world import build_team, history_start, issue_as_of, poisson, rng_for, world_as_of
from em.metrics.timeline import build_timelines
from em.metrics.pr import compute_pr
from em.metrics.wellbeing import compute_wellbeing
from em.model import Deploy, Issue, IssueComment, IssueEvent, Project, PrReview, PullRequest
from em.plan.config import resolve_milestone
from em.plan.history import project_series
from em.store.jsonl import JsonlStore

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
CATALOGUE = Path(__file__).resolve().parent.parent / "config" / "metrics.yaml"


def test_build_team_is_deterministic():
    a, b = build_team(OWN_TEAMS[0], 1, NOW), build_team(OWN_TEAMS[0], 1, NOW)
    assert [r.model_dump_json() for r in a.records()] == [r.model_dump_json() for r in b.records()]


def test_seed_changes_details_not_people():
    a, b = build_team(OWN_TEAMS[0], 1, NOW), build_team(OWN_TEAMS[0], 2, NOW)
    assert [p.id for p in a.team.people] == [p.id for p in b.team.people]
    assert [i.created_at for i in a.issues] != [i.created_at for i in b.issues]


def test_team_sizes_and_confirmed_sections():
    for s in OWN_TEAMS:
        w = build_team(s, 1, NOW)
        assert 4 <= len(w.team.people) <= 7
        assert all(w.team.section_status(sec) == "confirmed" for sec in SECTIONS)
    assert build_team(OWN_TEAMS[3], 1, NOW).team.estimates.scale == "none"


def test_names_are_obviously_fake():
    for s in OWN_TEAMS:
        for p in build_team(s, 1, NOW).team.people:
            assert p.email.endswith("@demo.invalid") and p.github.endswith("-demo")


def test_nothing_after_now():
    w = build_team(OWN_TEAMS[1], 1, NOW)
    assert max(e.at for e in w.events) <= NOW and max(i.updated_at for i in w.issues) <= NOW
    assert max(c.created_at for c in w.comments) <= NOW


def test_timelines_build_without_error():
    for s in (*OWN_TEAMS, COMPARISON_TEAMS[0]):
        w = build_team(s, 1, NOW)
        timelines = build_timelines(w.issues, w.events, w.team, NOW, w.states)
        assert len(timelines) == len(w.issues)


def test_issue_as_of_rewinds_state():
    w = build_team(OWN_TEAMS[0], 1, NOW)
    done = next(i for i in w.issues if i.completed_at and i.completed_at < NOW - timedelta(days=30))
    evs = [e for e in w.events if e.issue_id == done.id]
    before = issue_as_of(done, evs, done.completed_at - timedelta(hours=1), w.team)
    assert before.completed_at is None and w.team.workflow.states[before.state_id] in ("active", "waiting")
    assert issue_as_of(done, evs, done.created_at - timedelta(seconds=1), w.team) is None


def test_world_as_of_drops_later_records():
    at = NOW - timedelta(weeks=3)
    view = world_as_of([build_team(OWN_TEAMS[0], 1, NOW)], at)
    assert all(i.created_at <= at for i in view[Issue]) and all(e.at <= at for e in view[IssueEvent])
    assert all(c.created_at <= at for c in view[IssueComment])


def _weekly_done(world, person_id):
    zone_start = history_start(NOW, world.team.timezone)
    counts = [0] * 52
    for i in world.issues:
        if i.assignee_id == f"lin-{person_id}" and i.completed_at:
            idx = (i.completed_at.astimezone(zone_start.tzinfo).date() - zone_start.date()).days // 7
            if 0 <= idx < 52:
                counts[idx] += 1
    return counts


def test_slipping_person_drops_in_the_window():
    w = build_team(OWN_TEAMS[1], 1, NOW)
    weekly = _weekly_done(w, SLIPPING[1])  # closed weeks, oldest first; weekly[-1] is week -1
    window = median(weekly[-4:])
    baseline = median(weekly[-20:-4])
    assert window <= 0.7 * baseline


def test_every_non_cycle_event_has_an_actor():
    assert all(e.actor_id for e in build_team(OWN_TEAMS[3], 1, NOW).events if e.kind != "cycle")


def test_stuck_person_has_a_stuck_issue_and_no_recent_done():
    w = build_team(OWN_TEAMS[3], 1, NOW)
    stuck = next(i for i in w.issues if i.key == w.stuck_issue_key)
    assert stuck.assignee_id == "lin-still-starling" and stuck.completed_at is None
    assert stuck.started_at < NOW - timedelta(days=14)
    assert not any(i.assignee_id == "lin-still-starling" and i.completed_at and i.completed_at > NOW - timedelta(days=21)
                   for i in w.issues)


def test_leave_person_has_no_open_work():
    w = build_team(OWN_TEAMS[3], 1, NOW)
    assert not any(i.assignee_id == "lin-roaming-albatross" and i.completed_at is None
                   and w.team.workflow.states[i.state_id] in ("active", "waiting") for i in w.issues)


def test_helpers():
    assert rng_for(1, "a", "b").random() == rng_for(1, "a", "b").random()
    assert poisson(rng_for(1), 0) == 0
    start = history_start(NOW, "Europe/Berlin")
    assert start.weekday() == 0 and start.hour == 0 and (NOW - start).days // 7 in (52, 53)


def test_comparison_keys():
    w = build_team(COMPARISON_TEAMS[0], 1, NOW)
    assert w.issues[0].key.startswith("t1-") and w.team.linear_team_key == "t1"
    assert w.projects == []


def store_with(world, path):
    store = JsonlStore(path)
    store.upsert(world.records())
    return store


def project(world, pid):
    return next(p for p in world.projects if p.id == pid)


def test_aurora_scope_outruns_done(tmp_path):
    w = build_team(OWN_TEAMS[1], 1, NOW)
    ctx = build_context(store_with(w, tmp_path), w.team, load_catalogue(CATALOGUE), NOW, {"linear": NOW, "github": NOW})
    s = project_series(ctx, "proj-bor-aurora", "items", start_date=project(w, "proj-bor-aurora").start_date)
    assert all(a > d for a, d in zip(s.added[-3:], s.done[-3:]))


def test_open_counts_match_the_story():
    for story in OWN_TEAMS:
        w = build_team(story, 1, NOW)
        for ps in story.projects:
            open_ = [i for i in w.issues if i.project_id == ps.id and i.completed_at is None and i.canceled_at is None]
            assert len(open_) == ps.open_at_now


def test_fixed_date_projects_have_an_mvp():
    for story in OWN_TEAMS:
        w = build_team(story, 1, NOW)
        for ps in story.projects:
            m = resolve_milestone(w.milestones, ps.id, None)
            if ps.kind == "fixed_scope":
                assert m is None
                continue
            assert m is not None and m.target_date == w.today + timedelta(weeks=ps.target_weeks_ahead)
            members = [i for i in w.issues if i.project_milestone_id == m.id and i.completed_at is None]
            assert len(members) == ps.mvp_open


def test_stuck_issue_is_long_and_quiet_shaped():
    w = build_team(OWN_TEAMS[3], 1, NOW)
    i = next(x for x in w.issues if x.key == w.stuck_issue_key)
    evs = [e for e in w.events if e.issue_id == i.id]
    assert i.assignee_id == "lin-still-starling" and (NOW - i.started_at).days >= 15
    assert max(e.at for e in evs) == i.started_at
    assert i.project_id is None and not any(c.issue_id == i.id for c in w.comments)


def test_tracked_projects_carry_the_team():
    bor = build_team(OWN_TEAMS[1], 1, NOW)
    tps = tracked_projects(bor)
    assert len(tps) == 2 and all(tp.team == "BOR" and tp.mvp_milestone is None for tp in tps)


def test_completed_projects_and_as_of_views():
    w = build_team(OWN_TEAMS[0], 1, NOW)
    done = [p for p in w.projects if p.status == "completed"]
    assert len(done) == 2
    for p in done:
        mine = [i for i in w.issues if i.project_id == p.id]
        assert len(mine) == 12 and all(i.completed_at and i.completed_at < NOW - timedelta(weeks=12) for i in mine)
    at = NOW - timedelta(weeks=5)
    view = world_as_of([w], at)
    assert all(p.start_date <= at.date() for p in view[Project])
    assert all(i.created_at <= at for i in view[Issue])


def test_prs_link_and_ship():
    w = build_team(OWN_TEAMS[0], 1, NOW)
    keys = {i.key for i in w.issues}
    assert all(set(p.linear_keys) <= keys for p in w.prs)
    shipped = {s for d in w.deploys for s in d.commit_shas}
    merged = [p for p in w.prs if p.merged_at]
    assert merged and sum(p.merge_commit_sha in shipped for p in merged) >= 0.8 * len(merged)
    assert all(p.merge_commit_sha == merge_sha(p.repo, p.number) for p in merged)
    by_key = {i.key: i for i in w.issues}
    for p in w.prs:
        assert f"https://github.com/{p.repo}/pull/{p.number}" in by_key[p.linear_keys[0]].pr_urls


def _metric_rows(world, tmp_path, fn, metric_id):
    ctx = build_context(store_with(world, tmp_path), world.team, load_catalogue(CATALOGUE), NOW,
                        {"linear": NOW, "github": NOW})
    return sorted((r for r in fn(ctx) if r.metric_id == metric_id and r.value is not None), key=lambda r: r.period_start)


def test_cobalt_review_waits_jump_recently(tmp_path):
    w = build_team(OWN_TEAMS[2], 1, NOW)
    rows = _metric_rows(w, tmp_path, compute_pr, "pr.time_to_first_review")
    monday = history_start(NOW, w.team.timezone) + timedelta(weeks=(NOW - history_start(NOW, w.team.timezone)).days // 7)
    wk = lambda r: round((monday - r.period_start).days / 7)  # noqa: E731 - weeks before the current one
    recent = median(r.value for r in rows if 1 <= wk(r) <= 3)
    before = median(r.value for r in rows if 8 <= wk(r) <= 20)
    assert recent >= 2.5 * before


def test_after_hours_share_by_team(tmp_path):
    latest = {}
    for story in (OWN_TEAMS[2], OWN_TEAMS[0]):
        w = build_team(story, 1, NOW)
        rows = _metric_rows(w, tmp_path / story.key, compute_wellbeing, "wellbeing.after_hours_share")
        latest[story.key] = [r for r in rows if r.period_start < NOW - timedelta(days=NOW.weekday() + 1)][-1].value
    assert latest["COB"] > 0.3 and latest["ATL"] < 0.15


def test_atlas_has_no_recent_incident():
    w = build_team(OWN_TEAMS[0], 1, NOW)
    incidents = [i for i in w.issues if "incident" in i.labels]
    assert len(incidents) == OWN_TEAMS[0].incidents
    assert all(i.created_at < NOW - timedelta(weeks=6) for i in incidents)
    assert all("Bug" in i.labels and i.completed_at for i in incidents)


def test_incidents_are_spread_and_related():
    for story in (OWN_TEAMS[1], OWN_TEAMS[2]):
        w = build_team(story, 1, NOW)
        incidents = [i for i in w.issues if "incident" in i.labels]
        assert len(incidents) == story.incidents
        assert any(i.created_at > NOW - timedelta(weeks=1, days=2) for i in incidents)  # one in the last closed week
        assert all(i.relations and i.relations[0].type == "related" for i in incidents)


def test_incidents_attribute_to_deploys(tmp_path):
    from em.metrics.dora import failures
    w = build_team(OWN_TEAMS[2], 1, NOW)
    ctx = build_context(store_with(w, tmp_path), w.team, load_catalogue(CATALOGUE), NOW, {"linear": NOW, "github": NOW})
    inc = [f for f in failures(ctx) if f.kind == "incident"]
    assert len(inc) == OWN_TEAMS[2].incidents and all(f.deploy_id for f in inc)


def test_pr_order_is_consistent():
    for p in build_team(OWN_TEAMS[2], 1, NOW).prs:
        assert p.first_commit_at < p.created_at and (p.merged_at is None or p.merged_at > p.created_at)


def test_reviews_and_deploys_are_ordered():
    w = build_team(OWN_TEAMS[1], 1, NOW)
    prs = {p.id: p for p in w.prs}
    for r in w.reviews:
        p = prs[r.pr_id]
        assert r.submitted_at > p.created_at and (p.merged_at is None or r.submitted_at < p.merged_at)
        assert r.author != p.author and r.submitted_at <= NOW
    assert max(p.updated_at for p in w.prs) <= NOW and max(d.at for d in w.deploys) <= NOW
    assert sum(d.baseline for d in w.deploys) == 1 and w.deploys[0].baseline and not w.deploys[0].commit_shas
    done = {i.key: i for i in w.issues}
    assert all(done[p.linear_keys[0]].completed_at >= p.merged_at for p in w.prs if p.merged_at)


def test_as_of_views_never_leak_later_state():
    for story in OWN_TEAMS:
        w = build_team(story, 1, NOW)
        for weeks in range(1, 8):
            at = NOW - timedelta(weeks=weeks)
            view = world_as_of([w], at)
            for i in view[Issue]:
                for t in (i.started_at, i.completed_at, i.canceled_at):
                    assert t is None or t <= at
                assert i.created_at <= i.updated_at <= at
            for p in view[PullRequest]:
                assert p.created_at <= at and p.updated_at <= at
                assert p.merged_at is None or p.merged_at <= at
                assert (p.merged_at is None) == (p.merge_commit_sha is None)
            assert all(r.submitted_at <= at for r in view[PrReview])
            assert all(d.at <= at for d in view[Deploy])
            urls = {f"https://github.com/{p.repo}/pull/{p.number}" for p in view[PullRequest]}
            every = {f"https://github.com/{p.repo}/pull/{p.number}" for p in w.prs}
            assert all(u in urls for i in view[Issue] for u in i.pr_urls if u in every)
            shipped = {s for d in view[Deploy] for s in d.commit_shas}
            merged = {p.merge_commit_sha for p in view[PullRequest] if p.merged_at}
            assert not {merge_sha(p.repo, p.number) for p in w.prs} & shipped - merged
