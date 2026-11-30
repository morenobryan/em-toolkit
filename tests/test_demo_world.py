"""The fake issue worlds: deterministic, event-sourced, and carrying the stories' signals."""

from datetime import UTC, datetime, timedelta
from statistics import median

from em.config import SECTIONS
from em.demo.stories import COMPARISON_TEAMS, OWN_TEAMS, SLIPPING
from em.demo.world import build_team, history_start, issue_as_of, poisson, rng_for, world_as_of
from em.metrics.timeline import build_timelines
from em.model import Issue, IssueComment, IssueEvent

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)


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
