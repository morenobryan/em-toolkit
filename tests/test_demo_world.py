"""The fake issue worlds: deterministic, event-sourced, and carrying the stories' signals."""

from pathlib import Path
from datetime import UTC, datetime, timedelta
from statistics import median

from em.compute import build_context
from em.config import SECTIONS, load_catalogue
from em.demo.projects import tracked_projects
from em.demo.stories import COMPARISON_TEAMS, OWN_TEAMS, SLIPPING
from em.demo.world import build_team, history_start, issue_as_of, poisson, rng_for, world_as_of
from em.metrics.timeline import build_timelines
from em.model import Issue, IssueComment, IssueEvent, Project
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
    assert w.projects == [] and w.prs == []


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
