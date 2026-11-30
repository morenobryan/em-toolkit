from datetime import UTC, datetime

from em.config import Estimates
from em.metrics.timeline import build_timelines, points
from em.model import IssueEvent
from conftest import example_team, issue


def dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


def ev(n: int, issue_id: str, at: str, kind: str, frm, to) -> IssueEvent:
    return IssueEvent(id=f"{issue_id}-e{n}", issue_id=issue_id, at=dt(at), kind=kind,
                      from_value=frm, to_value=to)


def reopened_case():
    iss = [issue("I1", created="2026-11-02", state_id="state-done", estimate=2.0)]
    evs = [
        ev(1, "I1", "2026-11-03T09:00:00Z", "state", "state-todo", "state-in-progress"),
        ev(2, "I1", "2026-11-05T12:00:00Z", "state", "state-in-progress", "state-done"),
        ev(3, "I1", "2026-11-06T09:00:00Z", "state", "state-done", "state-in-progress"),
        ev(4, "I1", "2026-11-10T12:00:00Z", "state", "state-in-progress", "state-done"),
    ]
    return iss, evs


def canceled_case():
    iss = [issue("I2", created="2026-11-02", state_id="state-canceled")]
    evs = [
        ev(1, "I2", "2026-11-03T09:00:00Z", "state", "state-todo", "state-in-progress"),
        ev(2, "I2", "2026-11-04T09:00:00Z", "state", "state-in-progress", "state-canceled"),
    ]
    return iss, evs


def active_waiting_case():
    iss = [issue("I3", created="2026-11-02", state_id="state-done")]
    evs = [
        ev(1, "I3", "2026-11-03T09:00:00Z", "state", "state-todo", "state-in-progress"),
        ev(2, "I3", "2026-11-05T09:00:00Z", "state", "state-in-progress", "state-in-review"),
        ev(3, "I3", "2026-11-06T09:00:00Z", "state", "state-in-review", "state-done"),
    ]
    return iss, evs


def moved_cycle_case():
    iss = [issue("I4", created="2026-11-01", state_id="state-todo", cycle_id="C2")]
    evs = [ev(1, "I4", "2026-11-09T01:00:00Z", "cycle", "C1", "C2")]
    return iss, evs


def test_reopened_issue_uses_final_done():
    tl = build_timelines(*reopened_case(), example_team())["I1"]
    assert tl.done_at == dt("2026-11-10T12:00:00Z")
    assert tl.first_active_at == dt("2026-11-03T09:00:00Z")
    # 2d3h before the first done + 4d3h after reopening; the time spent done is excluded
    assert tl.active_seconds == (2 * 86400 + 3 * 3600) + (4 * 86400 + 3 * 3600)
    assert tl.category_at(dt("2026-11-05T18:00:00Z")) == "done"
    assert tl.category_at(dt("2026-11-07T00:00:00Z")) == "active"


def test_done_to_done_keeps_first_done_at():
    # final finding 5: Done -> Released (both mapped done) must not push done_at later.
    team = example_team()
    team.workflow.states["state-released"] = "done"
    iss = [issue("I9", created="2026-11-02", state_id="state-released")]
    evs = [
        ev(1, "I9", "2026-11-03T09:00:00Z", "state", "state-todo", "state-in-progress"),
        ev(2, "I9", "2026-11-05T12:00:00Z", "state", "state-in-progress", "state-done"),
        ev(3, "I9", "2026-11-09T09:00:00Z", "state", "state-done", "state-released"),
    ]
    tl = build_timelines(iss, evs, team)["I9"]
    assert tl.done_at == dt("2026-11-05T12:00:00Z")
    assert [c for _, c in tl.categories] == ["todo", "active", "done"]
    assert tl.active_seconds == 2 * 86400 + 3 * 3600


def test_same_category_moves_merge_keeping_first_timestamp():
    # In Progress -> In Progress-like state (both active) keeps one active entry.
    team = example_team()
    team.workflow.states["state-doing"] = "active"
    iss = [issue("I8", created="2026-11-02", state_id="state-doing")]
    evs = [
        ev(1, "I8", "2026-11-03T09:00:00Z", "state", "state-todo", "state-in-progress"),
        ev(2, "I8", "2026-11-04T09:00:00Z", "state", "state-in-progress", "state-doing"),
    ]
    tl = build_timelines(iss, evs, team, now=dt("2026-11-06T09:00:00Z"))["I8"]
    assert tl.categories == [(dt("2026-11-02T00:00:00Z"), "todo"), (dt("2026-11-03T09:00:00Z"), "active")]


def test_canceled_not_done():
    tl = build_timelines(*canceled_case(), example_team())["I2"]
    assert tl.done_at is None and tl.canceled


def test_active_waiting_split():
    tl = build_timelines(*active_waiting_case(), example_team())["I3"]   # 2 days In Progress, 1 day In Review
    assert tl.active_seconds == 2*86400 and tl.waiting_seconds == 86400


def test_cycle_membership_over_time():
    tl = build_timelines(*moved_cycle_case(), example_team())["I4"]
    assert tl.cycle_at(dt("2026-11-03T00:00:00Z")) == "C1" and tl.cycle_at(dt("2026-11-12T00:00:00Z")) == "C2"
    assert tl.cycle_at(dt("2026-10-30T00:00:00Z")) is None  # before the issue existed


def test_tshirt_mapping():
    assert points(3.0, Estimates(scale="tshirt", mapping={"3.0": 5})) == 5


def test_points_none_scale_and_passthrough():
    assert points(3.0, Estimates(scale="none")) is None
    assert points(None, Estimates(scale="fibonacci")) is None
    assert points(8.0, Estimates(scale="fibonacci")) == 8.0


def test_estimate_replay_and_reestimated_flag():
    iss = [issue("I5", created="2026-11-02", state_id="state-in-progress", estimate=5.0)]
    evs = [
        ev(1, "I5", "2026-11-03T09:00:00Z", "state", "state-todo", "state-in-progress"),
        ev(2, "I5", "2026-11-04T09:00:00Z", "estimate", 3.0, 5.0),
    ]
    tl = build_timelines(iss, evs, example_team(), now=dt("2026-11-05T09:00:00Z"))["I5"]
    assert tl.points_at(dt("2026-11-03T12:00:00Z")) == 3.0
    assert tl.points_at(dt("2026-11-04T12:00:00Z")) == 5.0
    assert tl.points == 5.0 and tl.reestimated
    assert tl.done_at is None and tl.active_seconds == 2 * 86400  # open item runs to `now`


def test_no_events_uses_current_state_and_timestamps():
    iss = [issue("I6", created="2026-11-02", state_id="state-done", labels=["Other", "Bug"],
                 started_at=dt("2026-11-03T00:00:00Z"), completed_at=dt("2026-11-04T12:00:00Z"))]
    tl = build_timelines(iss, [], example_team())["I6"]
    assert tl.first_active_at == dt("2026-11-03T00:00:00Z")
    assert tl.done_at == dt("2026-11-04T12:00:00Z")
    assert tl.active_seconds == 1.5 * 86400 and tl.waiting_seconds == 0
    assert tl.work_type == "defect" and tl.category_at(dt("2026-11-05T00:00:00Z")) == "done"


def test_work_type_default():
    iss = [issue("I7", state_id="state-todo", labels=["Other"])]
    assert build_timelines(iss, [], example_team())["I7"].work_type == "feature"


def test_tshirt_mapping_keys_match_however_they_are_written():
    """Sweep M1: detect writes keys like "4", the lookup used "4.0"; both spellings now match."""
    from em.config import Estimates, Review

    est = Estimates(scale="tshirt", mapping={"4": 8.0, "5.0": 13.0}, review=Review(status="detected"))
    assert points(4.0, est) == 8 and points(5.0, est) == 13 and points(3.0, est) == 3.0


def test_issue_moved_in_from_an_unsynced_team_is_active_from_its_arrival():
    """The unknown foreign origin reads as todo; the arrival event is kept (F1)."""
    iss = [issue("I8", created="2026-01-01", state_id="state-done",
                 started_at=dt("2026-01-20T10:00:00Z"), completed_at=dt("2026-03-05T10:00:00Z"))]
    evs = [ev(0, "I8", "2026-01-20T10:00:00Z", "state", "foreign-todo", "foreign-prog"),
           ev(1, "I8", "2026-03-01T10:00:00Z", "state", "foreign-prog", "state-in-progress"),
           ev(2, "I8", "2026-03-05T10:00:00Z", "state", "state-in-progress", "state-done")]
    from em.model import State
    states = [State(id=s, team_id=iss[0].team_id, name=s, type="started") for s in example_team().workflow.states]
    tl = build_timelines(iss, evs, example_team(), now=dt("2026-03-10T00:00:00Z"), states=states)["I8"]
    assert tl.first_active_at == dt("2026-03-01T10:00:00Z")
    assert tl.done_at == dt("2026-03-05T10:00:00Z")
    assert tl.active_seconds == 4 * 86400
