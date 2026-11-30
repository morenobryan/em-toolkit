import json
from datetime import UTC, date, datetime
from pathlib import Path

from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from em.model import IssueComment, TimeOffCoverage
from em.people.config import PeopleConfig, StuckConfig, save_people, writable_people_path
from em.people.questions import SLIPPING_QUESTIONS, STUCK_QUESTIONS, pick
from em.people.stuck import last_movement, person_status, stuck_issues, waiting_issues
from em.plan.timeoff import active_time_off
from fixtures.peoplefix import people_ctx
from fixtures.synth import CATALOGUE

runner = CliRunner()
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)  # Friday
CONFIG_DIR = Path(CATALOGUE).parent
# 8 done size-3 issues of 7.0 calendar days (5 working days): P85 by size is 7.0.
SIZE3 = {"count": 8, "points": 3, "cycle_days": 7.0}


def at(day: int, hour: int = 10) -> datetime:
    return datetime(2026, 11, day, hour, 0, tzinfo=UTC)


def _long(iid="a1", assignee="ada", points=3, **kw) -> dict:
    """In progress since Thu 19 Nov: 8.2 calendar days, 6 working days by Friday 27."""
    return {"id": iid, "assignee": assignee, "points": points, "started": at(19, 8), **kw}


def covered(person: str = "ada") -> list[TimeOffCoverage]:
    """Time off for `person` was read for all of 2026: no record means no time off."""
    return [TimeOffCoverage(id=f"calendar:{person}:2026", person=person, source="calendar",
                            start=date(2026, 1, 1), end=date(2026, 12, 31), recorded_at=NOW)]


def _run(specs, cfg=None, person=None, holidays=(), coverage=None):
    ctx, store = people_ctx({"history": [SIZE3], **specs}, NOW)
    return stuck_issues(ctx, store, cfg or PeopleConfig(), list(holidays), active_time_off(store), person=person,
                        coverage=covered() if coverage is None else coverage)


def _one(specs, **kw):
    out = _run(specs, **kw)
    assert len(out) == 1, out
    return out[0]


def test_long_vs_long_and_quiet_thresholds():
    quiet3 = _one({"issues": [_long(comments=[{"at": at(23), "by": "ada"}])]})  # Mon; Tue-Thu quiet
    assert (quiet3.level, quiet3.days_in_progress, quiet3.usual_days, quiet3.usual_basis) == (
        "long_and_quiet", 6, 7.0, "size")
    assert (quiet3.last_movement, quiet3.quiet_days, quiet3.movement_known) == (date(2026, 11, 23), 3, True)
    assert quiet3.person == "ada" and quiet3.key == "EXA-a1"

    quiet2 = _one({"issues": [_long(comments=[{"at": at(24), "by": "ada"}])]})  # Tue; Wed-Thu quiet
    assert (quiet2.level, quiet2.quiet_days) == ("long", 2)

    # within the usual time: no signal at all, however quiet
    assert _run({"issues": [{"id": "a2", "assignee": "ada", "points": 3, "started": at(23, 8)}]}) == []


def test_others_activity_does_not_reset_quiet():
    base = _long(comments=[{"at": at(23), "by": "ada"}, {"at": at(26), "by": "lin-bryan"}],
                 events=[{"at": at(25), "kind": "cycle", "from": "c1", "to": "c2", "by": None},  # rollover
                         {"at": at(26), "kind": "project", "from": None, "to": "p1", "by": "lin-linear-bot"},
                         {"at": at(26, 11), "kind": "project", "from": "p1", "to": "p2", "by": "lin-bryan"}])
    prs = [{"number": 1, "author": "renovate[bot]", "keys": ["EXA-a1"], "created": at(26), "updated": at(26)},
           {"number": 2, "author": "bryan-gh", "keys": ["EXA-a1"], "created": at(26), "updated": at(26)}]
    reviews = [{"pr": 2, "author": "bo-synth", "at": at(26)}]
    s = _one({"issues": [base], "prs": prs, "reviews": reviews})
    assert (s.level, s.last_movement, s.quiet_days) == ("long_and_quiet", date(2026, 11, 23), 3)


def test_assignee_prs_reviews_and_events_count_as_movement():
    ctx, store = people_ctx({"history": [SIZE3], "issues": [_long(
        events=[{"at": at(24), "kind": "project", "from": None, "to": "p1", "by": "ada"}])],
        "prs": [{"number": 3, "author": "ADA-synth", "keys": ["exa-a1"], "created": at(20),
                 "first_commit": at(19), "updated": at(25)},
                {"number": 4, "author": "ada-synth", "keys": ["EXA-a1"], "created": at(21)}],
        "reviews": [{"pr": 4, "author": "ada-synth", "at": at(26)}]}, NOW)
    issue = next(i for i in ctx.issues if i.id == "a1")
    ada = next(p for p in ctx.team.people if p.id == "ada")
    comments = store.load(IssueComment)
    assert last_movement(issue, ada, ctx, comments, ctx.prs, ctx.reviews) == date(2026, 11, 26)  # own PR reply
    assert last_movement(issue, ada, ctx, comments, ctx.prs, []) == date(2026, 11, 25)  # PR updated
    # a PR authored by someone else is not the assignee's movement, even when linked
    others = [p.model_copy(update={"author": "bryan-gh"}) for p in ctx.prs]
    assert last_movement(issue, ada, ctx, comments, others, []) == date(2026, 11, 24)  # ada's own event
    bo = next(p for p in ctx.team.people if p.id == "bo")
    assert last_movement(issue, bo, ctx, comments, ctx.prs, ctx.reviews) is None


def test_time_off_does_not_count_as_quiet_and_shows_as_context():
    # Started Tue 17: 10.2 calendar days, less 2 days off, is still above the usual 7.0.
    s = _one({"issues": [_long(started=at(17, 8), comments=[{"at": at(23), "by": "ada"}])],
              "time_off": [{"person": "ada", "start": date(2026, 11, 25), "end": date(2026, 11, 26)}]})
    assert (s.level, s.quiet_days) == ("long", 1)
    assert "2 days of time off in this period" in s.context


def test_stale_sync_is_not_long_and_quiet():
    # Ruling P11: last sync Tue 24 (3 working days before Fri 27). Ada last moved it on Fri 20;
    # Mon 23 is the only quiet day the data can see, and the level stays long.
    stale = {"linear": at(24, 12), "github": at(25, 12)}
    s = _one({"issues": [_long(comments=[{"at": at(20), "by": "ada"}])], "data_as_of": stale})
    assert (s.level, s.quiet_days) == ("long", None)  # unknown, not a count the stale data cannot back
    assert "data last synced 2026-11-24" in s.context
    from em.people.cli import _stuck_dict, _stuck_text
    assert "quiet days unknown (data last synced 2026-11-24)" in "\n".join(_stuck_text(_stuck_dict(s)))
    # Stale data and a movement newer than the sync: still unknown, never 0.
    s = _one({"issues": [_long(comments=[{"at": at(25, 9), "by": "ada"}])], "data_as_of": stale})
    assert s.quiet_days is None
    # Synced the day before: not stale, and the days before it count as quiet.
    s = _one({"issues": [_long(comments=[{"at": at(20), "by": "ada"}])],
              "data_as_of": {"linear": at(26, 12), "github": at(26, 12)}})
    assert (s.level, s.quiet_days) == ("long_and_quiet", 3)
    assert not any("last synced" in c for c in s.context)


def test_full_days_off_not_counted_as_in_progress():
    # Ruling P13: started Thu 19; off Fri 20 - Thu 26 (5 working days, 7 calendar days). 8.2 calendar
    # days less 7 days off is 1.2, well inside the usual 7.0.
    off = [{"person": "ada", "start": date(2026, 11, 20), "end": date(2026, 11, 26)}]
    assert _run({"issues": [_long(comments=[{"at": at(27, 9), "by": "ada"}])], "time_off": off}) == []
    # Half days are not subtracted, but still show as context.
    half = [{"person": "ada", "start": date(2026, 11, 20), "end": date(2026, 11, 20), "half_day": True}]
    s = _one({"issues": [_long(comments=[{"at": at(26), "by": "ada"}])], "time_off": half})
    assert (s.level, s.calendar_days_in_progress) == ("long", 8.2)
    assert "0.5 days of time off in this period" in s.context
    # Another person's time off changes nothing for Ada.
    bo_off = [{"person": "bo", "start": date(2026, 11, 20), "end": date(2026, 11, 26)}]
    assert _one({"issues": [_long()], "time_off": bo_off}).calendar_days_in_progress == 8.2


def test_reassigned_measured_from_the_assignment():
    # Ruling P14: Bo worked it from Thu 19; Bryan reassigned it to Ada on Thu 26.
    spec = _long(iid="r1", assignee="ada", started_by="bo",
                 events=[{"at": at(26, 9), "kind": "assignee", "from": "lin-bo", "to": "lin-ada", "by": "lin-bryan"}])
    assert _run({"issues": [spec]}) == []
    # Reassigned on Thu 19 after Bo started it on Tue 10: long for Ada, from her assignment.
    spec = {"id": "r2", "assignee": "ada", "points": 3, "started": at(10, 8), "started_by": "bo",
            "events": [{"at": at(19, 8), "kind": "assignee", "from": "lin-bo", "to": "lin-ada", "by": "lin-bryan"}]}
    s = _one({"issues": [spec]})
    assert (s.days_in_progress, s.calendar_days_in_progress) == (6, 8.2)
    assert "assigned to them on 2026-11-19; in progress since 2026-11-10" in s.context
    # Waiting days are counted from the assignment too.
    spec = {"id": "r3", "assignee": "ada", "points": 3, "started": at(10, 8), "started_by": "bo", "state": "waiting",
            "events": [{"at": at(26, 9), "kind": "assignee", "from": "lin-bo", "to": "lin-ada", "by": "lin-bryan"}]}
    ctx, store = people_ctx({"history": [SIZE3], "issues": [spec]}, NOW)
    assert [w.days_in_progress for w in waiting_issues(ctx, store, PeopleConfig(), [], [])] == [1]


def test_unknown_time_off_keeps_level_long():
    # Ruling P15: Ada may have been on unrecorded leave from Mon 23; no time-off source covers it.
    spec = _long(iid="v1", comments=[{"at": at(20), "by": "ada"}])
    s = _one({"issues": [spec]}, coverage=[])
    assert (s.level, s.quiet_days) == ("long", 4)
    assert "time off not known for this period" in s.context
    s = _one({"issues": [spec]})  # time off read for the period, none recorded
    assert s.level == "long_and_quiet" and "time off not known for this period" not in s.context
    # Coverage ending before the quiet days doesn't make them known.
    early = [TimeOffCoverage(id="calendar:ada:x", person="ada", source="calendar", start=date(2026, 1, 1),
                             end=date(2026, 11, 20), recorded_at=NOW)]
    assert _one({"issues": [spec]}, coverage=early).level == "long"


def test_text_notes_missing_comment_data(tmp_path):
    # Ruling P17: comment freshness can't be checked offline, so the text says when a long issue
    # has no comment records at all.
    data = tmp_path / "data"
    ctx, _ = people_ctx({"history": [SIZE3], "issues": [
        _long("a1"), _long("a2", comments=[{"at": at(26), "by": "ada"}])]}, NOW, store_root=data)
    (data / "config" / "teams").mkdir(parents=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    r = runner.invoke(app, ["person", "stuck", "--config", str(CONFIG_DIR), "--data", str(data), "--now",
                            NOW.isoformat(), "--person", "ada"])
    assert r.exit_code == 0, r.output
    a1, a2 = r.output.split("EXA-a2  Task a2", 1)
    assert "no comment data" in a1 and "no comment data" not in a2


def test_context_blocked_and_estimate_changed():
    s = _one({"issues": [
        _long(comments=[{"at": at(26), "by": "ada"}],
              events=[{"at": at(20), "kind": "estimate", "from": 2.0, "to": 3.0, "by": "ada"}]),
        {"id": "b9", "key": "EXA-9", "assignee": None, "state": "todo", "relations": [("blocks", "a1")]},
        {"id": "b8", "key": "EXA-8", "assignee": None, "state": "done", "done": at(20), "started": at(18),
         "relations": [("blocks", "a1")]},
    ]})
    assert "blocked by EXA-9" in s.context
    assert not any("EXA-8" in c for c in s.context)
    assert "estimate changed after start" in s.context


def test_size_fallback_all_sizes():
    one = {"count": 8, "points": 1, "cycle_days": 2.0}
    out = {s.issue_id: s for s in _run({"history": [SIZE3, one], "issues": [
        _long("a1", points=5), _long("a2", points=3), _long("a3", points=None)]})}
    assert out["a1"].usual_basis == "all_sizes" and out["a1"].usual_days == 7.0  # P85 of 8x2.0 + 8x7.0
    assert out["a2"].usual_basis == "size"
    assert out["a3"].usual_basis == "all_sizes"
    # estimates off: every issue uses the all-sizes P85
    off = _run({"estimates": "none", "issues": [_long("a2", points=3)]})
    assert [(s.usual_basis, s.usual_days) for s in off] == [("all_sizes", 7.0)]
    # sizes come from the stored estimation rows: without them, a P85 run uses all sizes
    no_rows = _run({"snapshots": False, "issues": [_long("a2", points=3)]})
    assert [s.usual_basis for s in no_rows] == ["all_sizes"]
    # a percentile the rows don't carry comes from the timelines, size by size
    p50 = PeopleConfig(stuck=StuckConfig(size_percentile=50))
    assert [s.usual_basis for s in _run({"snapshots": False, "issues": [_long("a2", points=3)]}, cfg=p50)] == ["size"]
    # too little history overall: no signal
    assert _run({"history": [{"count": 3, "points": 3, "cycle_days": 1.0}], "issues": [_long()]}) == []


def test_no_signal_in_ramp_or_waiting_state():
    specs = {"issues": [_long("e1", assignee="ed"),  # ed joined 2026-10-09: inside the 90-day ramp
                        _long("a1", state="waiting")]}
    ctx, _ = people_ctx({"history": [SIZE3], **specs}, NOW)
    assert person_status(ctx, "ed") == "ramping"
    assert _run(specs) == []  # ed is ramping; In Review is a waiting state by workflow category
    cfg = PeopleConfig(stuck=StuckConfig(waiting_states=["in review"]))
    assert _run(specs, cfg=cfg) == []


def test_in_review_waiting_by_default_config():
    # Ruling P12: the team workflow maps In Review to the `waiting` category, so with the default
    # people config it shows under waiting, never under stuck.
    specs = {"history": [SIZE3], "issues": [_long("w1", state="waiting", comments=[{"at": at(20), "by": "ada"}])]}
    ctx, store = people_ctx(specs, NOW)
    args = (ctx, store, PeopleConfig(), [], active_time_off(store))
    assert stuck_issues(*args) == []
    assert [(w.key, w.state) for w in waiting_issues(*args)] == [("EXA-w1", "In Review")]
    # A state named in waiting_states is waiting too, whatever its category.
    cfg = PeopleConfig(stuck=StuckConfig(waiting_states=["In Progress"]))
    ctx, store = people_ctx({"history": [SIZE3], "issues": [_long("a1")]}, NOW)
    assert stuck_issues(ctx, store, cfg, [], []) == []
    assert [w.key for w in waiting_issues(ctx, store, cfg, [], [])] == ["EXA-a1"]


def test_waiting_issues_shown_as_context_only():
    specs = {"history": [SIZE3], "issues": [
        _long("a1", state="waiting"), _long("a2"), _long("e1", assignee="ed", state="waiting"),
        _long("b1", assignee="bo", state="waiting")]}
    ctx, store = people_ctx(specs, NOW)
    cfg = PeopleConfig(stuck=StuckConfig(waiting_states=["In Review"]))
    args = (ctx, store, cfg, [], active_time_off(store))
    waiting = waiting_issues(*args)
    assert [(w.key, w.person, w.state, w.days_in_progress) for w in waiting] == [
        ("EXA-a1", "ada", "In Review", 6), ("EXA-b1", "bo", "In Review", 6)]  # ed is ramping
    assert [w.key for w in waiting_issues(*args, person="ada")] == ["EXA-a1"]
    assert [s.key for s in stuck_issues(*args)] == ["EXA-a2"]
    assert [w.key for w in waiting_issues(ctx, store, PeopleConfig(), [], [])] == ["EXA-a1", "EXA-b1"]


def test_old_events_without_actor_movement_unknown():
    s = _one({"issues": [_long(legacy=True)]})
    assert (s.level, s.movement_known, s.quiet_days) == ("long", False, None)
    assert "last attributable movement unknown" in s.context


def test_mixed_legacy_history_is_unknown_not_quiet():
    # Ruling P4: started before actors were synced, an actor-less edit on the 25th, then
    # someone else's attributed edit on the 26th. The 25th edit may be the assignee's.
    s = _one({"issues": [_long(started_by=None, events=[
        {"at": at(25), "kind": "project", "from": None, "to": "p1", "by": None},
        {"at": at(26), "kind": "project", "from": "p1", "to": "p2", "by": "lin-bryan"}])]})
    assert (s.level, s.movement_known, s.quiet_days) == ("long", False, None)
    assert "last attributable movement unknown" in s.context
    # actor-less history before the assignment to the person doesn't make it unknown
    s = _one({"issues": [_long(started=at(12, 8), started_by=None, events=[
        {"at": at(16), "kind": "project", "from": None, "to": "p1", "by": None},
        {"at": at(17), "kind": "assignee", "from": None, "to": "lin-ada", "by": "lin-bryan"}])]})
    assert (s.level, s.movement_known, s.quiet_days) == ("long_and_quiet", True, 7)  # Wed 18 - Thu 26


def test_unmapped_person_not_configured():
    people = [{"id": "ada", "linear_id": None}, {"id": "bo", "team_end": date(2026, 11, 1)},
              {"id": "cy", "github": None}, {"id": "di"}]
    specs = {"people": people, "issues": [_long("a1", assignee="lin-ada"), _long("b1", assignee="bo"),
                                          _long("c1", assignee="cy"), _long("d1", assignee="di")]}
    ctx, _ = people_ctx({"history": [{**SIZE3, "assignee": "di"}], **specs}, NOW)
    assert [person_status(ctx, p) for p in ("ada", "bo", "cy", "di")] == [
        "not_configured", "not_member", "not_configured", "ok"]
    assert [s.issue_id for s in _run(specs | {"history": [{**SIZE3, "assignee": "di"}]})] == ["d1"]
    assert _run(specs | {"history": [{**SIZE3, "assignee": "di"}]}, person="ada") == []


def test_question_from_template_set():
    s = _one({"issues": [_long()]})
    assert s.question == pick(STUCK_QUESTIONS, "EXA-a1")
    assert s.question in {t.format(key="EXA-a1") for t in STUCK_QUESTIONS}
    assert pick(STUCK_QUESTIONS, "EXA-a1") == pick(STUCK_QUESTIONS, "EXA-a1")
    assert len({pick(STUCK_QUESTIONS, f"EXA-{n}") for n in range(40)}) > 1
    assert pick(SLIPPING_QUESTIONS, "ada") in SLIPPING_QUESTIONS


def test_stuck_json_no_other_people(tmp_path):
    data = tmp_path / "data"
    ctx, _ = people_ctx({"history": [SIZE3], "issues": [
        _long("a1"), _long("a3", state="waiting"),
        {**_long("b1", assignee="bo"), "key": "EXA-77", "title": "Other person's work"},
        {**_long("b2", assignee="bo", state="waiting"), "key": "EXA-78"}]},
        NOW, store_root=data)
    (data / "config" / "teams").mkdir(parents=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    save_people(PeopleConfig(stuck=StuckConfig(waiting_states=["In Review"])), writable_people_path(data))
    args = ["person", "stuck", "--config", str(CONFIG_DIR), "--data", str(data), "--now", NOW.isoformat()]
    r = runner.invoke(app, [*args, "--person", "ada", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out["status"] == "ok" and [i["key"] for i in out["stuck"]] == ["EXA-a1"]
    assert [w["key"] for w in out["waiting"]] == ["EXA-a3"]
    for other in ("EXA-77", "EXA-78", "Other person", "lin-bo", "bo-synth", "Bo Synth", '"bo"'):
        assert other not in r.output
    r = runner.invoke(app, [*args, "--person", "ada"])
    assert r.exit_code == 0 and "EXA-a1" in r.output and "EXA-77" not in r.output and "EXA-78" not in r.output
    # one unit for the comparison: 8.2 calendar days vs usual 7.0 calendar days
    assert "in progress 8.2 calendar days vs usual 7.0 calendar days" in r.output
    assert "Waiting" in r.output and "EXA-a3" in r.output
    r = runner.invoke(app, [*args, "--json"])
    out = json.loads(r.output)
    assert {i["key"] for i in out["stuck"]} == {"EXA-a1", "EXA-77"}
    assert {w["key"] for w in out["waiting"]} == {"EXA-a3", "EXA-78"}
    assert runner.invoke(app, [*args, "--person", "nobody"]).exit_code == 1


def test_gone_issues_get_no_stuck_or_waiting_signal():
    """Ruling S5: an issue archived, trashed or missing on recheck while open is kept for history,
    but never shown as stuck or waiting."""
    specs = {"history": [SIZE3], "issues": [_long("a1", gone=at(25)), _long("a2", state="waiting", gone=at(25)),
                                            _long("a3")]}
    ctx, store = people_ctx(specs, NOW)
    args = (ctx, store, PeopleConfig(), [], active_time_off(store))
    assert [s.key for s in stuck_issues(*args, coverage=covered())] == ["EXA-a3"]
    assert waiting_issues(*args) == []
