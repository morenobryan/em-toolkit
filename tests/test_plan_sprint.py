import dataclasses
import json
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from em.model import Cycle, Issue
from em.plan.sprint import next_sprint, plan_sprint, rank_issues
from em.plan.timeoff import TimeOff, add_time_off
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx
from fixtures.synth import CATALOGUE, VETERANS, TEAM_ID, TZ, synth_config

runner = CliRunner()
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
CYCLE = dict(id="cyc-next", team_id=TEAM_ID, number=14,
             starts_at=datetime(2026, 11, 30, tzinfo=ZoneInfo(TZ)).astimezone(UTC),
             ends_at=datetime(2026, 12, 14, tzinfo=ZoneInfo(TZ)).astimezone(UTC))


def _issue(iid, **kw):
    base = dict(id=iid, key=f"EXA-{iid}", team_id=TEAM_ID, title=iid, state_id="state-todo",
                created_at=NOW, updated_at=NOW)
    return Issue(**{**base, **kw})


def _project(per_week=10, weeks=12, open_in_cycle=0):
    done = [{"id": f"d{w}-{n}", "created_week": -w - 1, "done_week": -w}
            for w in range(1, weeks + 1) for n in range(per_week)]
    open_ = [{"id": f"o{n}", "created_week": -1, "sort": float(n)} for n in range(open_in_cycle)]
    return [{"id": "p1", "issues": done + open_}]


def _ctx(open_in_cycle=0, store_root=None):
    ctx, store = plan_ctx(_project(open_in_cycle=open_in_cycle), NOW, store_root)
    issues = [i.model_copy(update={"cycle_id": "cyc-next"}) if i.id.startswith("o") else i
              for i in ctx.issues]
    # Veterans only, so history and the sprint are at the same, fully ramped capacity.
    team = ctx.team.model_copy(update={"people": [p for p in ctx.team.people if p.id in VETERANS]})
    return dataclasses.replace(ctx, issues=issues, cycles=[Cycle(**CYCLE)], team=team), store


def test_rank_issues_order():
    a = _issue("a", sort_order=2.0, priority=1)
    b = _issue("b", sort_order=1.0, priority=4)
    c = _issue("c", sort_order=None, priority=2)
    d = _issue("d", sort_order=None, priority=None)
    e = _issue("e", sort_order=None, priority=0, created_at=datetime(2026, 1, 1, tzinfo=UTC))
    f = _issue("f", sort_order=None, priority=2, created_at=datetime(2026, 1, 1, tzinfo=UTC))
    assert [i.id for i in rank_issues([d, e, a, c, b, f])] == ["b", "a", "f", "c", "e", "d"]


def test_next_sprint_cycle_and_weeks():
    ctx, _ = _ctx()
    start, end, source, cid = next_sprint(ctx, ctx.catalogue.params)
    assert (start, end, source, cid) == (date(2026, 11, 30), date(2026, 12, 14), "cycle", "cyc-next")
    # Without cycles: next Monday plus plan_sprint_weeks weeks.
    nocyc = dataclasses.replace(ctx, cycles=[], team=ctx.team.model_copy(
        update={"cycles": ctx.team.cycles.model_copy(update={"enabled": False})}))
    assert next_sprint(nocyc, ctx.catalogue.params) == (date(2026, 11, 30), date(2026, 12, 14), "weeks", None)
    # With only the current cycle, that one is used.
    cur = dataclasses.replace(ctx, cycles=[Cycle(**{**CYCLE, "starts_at": datetime(2026, 11, 16, tzinfo=UTC)})])
    assert next_sprint(cur, ctx.catalogue.params)[3] == "cyc-next"


def test_sprint_range_and_overcommit():
    ctx, store = _ctx(open_in_cycle=25)
    plan = plan_sprint(ctx, store, [], [])
    assert plan.weeks == 2 and plan.source == "cycle" and plan.cycle_number == 14
    assert plan.low == plan.high == 20
    assert plan.pulled_in == 25 and plan.status == "over"
    assert [c.key for c in plan.candidates][:2] == ["EXA-o0", "EXA-o1"]
    ctx, store = _ctx(open_in_cycle=20)
    assert plan_sprint(ctx, store, [], []).status == "comfortable"
    ctx, store = _ctx(open_in_cycle=0)
    assert plan_sprint(ctx, store, [], []).status == "no_candidates"


def test_time_off_shrinks_range():
    ctx, store = _ctx(open_in_cycle=5)
    ctx = dataclasses.replace(ctx, team=ctx.team.model_copy(
        update={"people": [p for p in ctx.team.people if p.id in ("ada", "bo", "cy")]}))
    off = TimeOff(id="m:ada", person="ada", start=date(2026, 11, 30), end=date(2026, 12, 11),
                  half_day=False, source="manual", recorded_at=NOW)
    plan = plan_sprint(ctx, store, [], [off])
    assert plan.ratio == pytest.approx(2 / 3)
    assert plan.high == pytest.approx(40 / 3)
    assert plan.capacity.people_out == 1 and plan.capacity.sources == {"manual": 1}
    assert plan.adjusted_since == date(2026, 11, 30)
    # Extra days out are spread evenly over the weeks.
    base, _ = _ctx(open_in_cycle=5)
    assert plan_sprint(base, store, [], [], extra_out_days=4.0).ratio == pytest.approx(0.9)  # (20 - 2) / 20


def test_sprint_json_names_sources_not_people(tmp_path):
    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    team = synth_config()
    save_team(team, data / "config" / "teams" / "exa.yaml")
    ctx, store = _ctx(open_in_cycle=3, store_root=data)
    store.upsert([Cycle(**CYCLE), *(i for i in ctx.issues if i.id.startswith("o"))])
    add_time_off(store, team, "ada", date(2026, 12, 1), date(2026, 12, 2), False, NOW)
    r = runner.invoke(app, ["plan", "sprint", "--json", "--config", str(CATALOGUE.parent),
                            "--data", str(data), "--now", NOW.isoformat()])
    assert r.exit_code == 0, r.output
    assert "ada" not in r.output.lower()
    out = json.loads(r.output)
    assert out["capacity"]["sources"] == {"manual": 1}
    assert out["status"] in ("comfortable", "stretch", "over")
    assert out["start"] == "2026-11-30"
    assert {c["key"] for c in out["candidates"]} == {"EXA-o0", "EXA-o1", "EXA-o2"}


def test_stretch_status():
    # Alternating 5 and 15 a week: the 2-week range is wide, so pulling in low + 1 is a stretch.
    done = [{"id": f"d{w}-{n}", "created_week": -w - 1, "done_week": -w}
            for w in range(1, 13) for n in range(5 if w % 2 else 15)]
    ctx, store = plan_ctx([{"id": "p1", "issues": done}], NOW)
    ctx = dataclasses.replace(ctx, cycles=[Cycle(**CYCLE)])
    probe = plan_sprint(ctx, store, [], [])
    assert probe.low < probe.high
    n = int(probe.low) + 1
    assert n <= probe.high
    extra = [_issue(f"s{i}", cycle_id="cyc-next", sort_order=float(i)) for i in range(n)]
    ctx = dataclasses.replace(ctx, issues=ctx.issues + extra)
    assert plan_sprint(ctx, store, [], []).status == "stretch"


def test_sprint_text_names_time_off_sources_not_people(tmp_path):
    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    team = synth_config()
    save_team(team, data / "config" / "teams" / "exa.yaml")
    _ctx(open_in_cycle=1, store_root=data)
    args = ["plan", "sprint", "--config", str(CATALOGUE.parent), "--data", str(data), "--now", NOW.isoformat()]
    JsonlStore(data).upsert([Cycle(**CYCLE)])
    r = runner.invoke(app, args)
    assert r.exit_code == 0, r.output
    assert "time off: no data" in r.output
    add_time_off(JsonlStore(data), team, "ada", date(2026, 12, 1), date(2026, 12, 2), False, NOW)
    r = runner.invoke(app, args)
    assert "time off: manual 1 (1 out)" in r.output
    assert "history not adjusted for time off before 2026-12-01" in r.output
    assert "ada" not in r.output.lower()


def test_sprint_shows_calendar_coverage_count_only(tmp_path):
    # Ruling Q17: "calendar not readable for N members", a count, never names.
    from em.plan.timeoff import TimeOffEntry, import_time_off

    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    team = synth_config()
    save_team(team, data / "config" / "teams" / "exa.yaml")
    _ctx(open_in_cycle=1, store_root=data)
    store = JsonlStore(data)
    store.upsert([Cycle(**CYCLE)])
    args = ["plan", "sprint", "--config", str(CATALOGUE.parent), "--data", str(data), "--now", NOW.isoformat()]
    out = json.loads(runner.invoke(app, [*args, "--json"]).output)
    assert out["calendars_not_read"] == 0
    assert "calendar not readable" not in runner.invoke(app, args).output
    import_time_off(store, team, [TimeOffEntry(person="ada", start=date(2026, 12, 1), end=date(2026, 12, 1))],
                    "calendar", (date(2026, 11, 24), date(2027, 3, 24)), NOW, people=["ada", "bo"])
    r = runner.invoke(app, [*args, "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["calendars_not_read"] == 3  # cy, di and ed
    text = runner.invoke(app, args).output
    assert "calendar not readable for 3 members" in text
    for p in team.people:
        assert p.name not in r.output + text and f'"{p.id}"' not in r.output


def test_unknown_candidate_keys_fail(tmp_path):
    ctx, store = _ctx(open_in_cycle=2)
    with pytest.raises(ValueError, match="unknown candidate keys: EXA-nope, EXA-zz"):
        plan_sprint(ctx, store, [], [], candidate_keys=["EXA-o0", "EXA-zz", "EXA-nope"])
    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")
    _ctx(open_in_cycle=1, store_root=data)
    r = runner.invoke(app, ["plan", "sprint", "--candidates", "EXA-o0,EXA-zz", "--config", str(CATALOGUE.parent),
                            "--data", str(data), "--now", NOW.isoformat()])
    assert r.exit_code == 1 and "unknown candidate keys: EXA-zz" in r.output and "Traceback" not in r.output


def test_current_cycle_fallback_simulates_the_days_left(tmp_path):
    # Only the current cycle (16 to 30 Nov) is known: plan what is left of it, today (Tue 24 Nov)
    # to the end, with the partial-week rule (Ruling Q14): Tue-Fri of a Tue-Mon week is 4/5.
    ctx, store = _ctx(open_in_cycle=3)
    cur = {**CYCLE, "starts_at": datetime(2026, 11, 16, tzinfo=ZoneInfo(TZ)).astimezone(UTC),
           "ends_at": datetime(2026, 11, 30, tzinfo=ZoneInfo(TZ)).astimezone(UTC)}
    ctx = dataclasses.replace(ctx, cycles=[Cycle(**cur)])
    plan = plan_sprint(ctx, store, [], [])
    assert (plan.start, plan.end, plan.source, plan.days_left) == (date(2026, 11, 24), date(2026, 11, 30), "cycle", 6)
    assert plan.weeks == 1 and plan.inputs["ratios"] == [0.8] and plan.inputs["final_fraction"] == 0.8
    assert plan.high == 8.0  # 10 a week x 0.8
    assert plan.capacity.person_days == 16.0  # 4 veterans x Tue-Fri
    from em.plan.sprint import sprint_json
    assert sprint_json(plan)["days_left"] == 6
    # The next cycle is a whole sprint: no days_left.
    whole = plan_sprint(_ctx(open_in_cycle=3)[0], store, [], [])
    assert whole.days_left is None and whole.inputs["final_fraction"] == 1.0

    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")
    _ctx(open_in_cycle=1, store_root=data)
    JsonlStore(data).upsert([Cycle(**cur)])
    r = runner.invoke(app, ["plan", "sprint", "--config", str(CATALOGUE.parent), "--data", str(data),
                            "--now", NOW.isoformat()])
    assert r.exit_code == 0, r.output
    assert "current sprint, 6 days left" in r.output


def test_unestimated_team_sprint_is_in_items(monkeypatch):
    """Sweep I1 / Ruling S9: a `scale: none` team never gets a points sprint."""
    from em.config import Estimates, Review
    import em.plan.history as history
    monkeypatch.setattr(history, "_latest_calibration", lambda store, team: {"items": 0.6, "points": 1.0})
    ctx, store = _ctx(open_in_cycle=5)
    ctx = dataclasses.replace(ctx, team=ctx.team.model_copy(
        update={"estimates": Estimates(scale="none", review=Review(status="detected"))}))
    plan = plan_sprint(ctx, store, [], [])
    assert plan.unit == "items" and plan.high > 0


def test_sprint_with_no_history_reads_no_history_yet(tmp_path):
    """Sweep I2 / Ruling S10: an empty history gives no range and a note, not a crash."""
    from fixtures.synth import synth_ctx
    ctx = synth_ctx()
    ctx.series_start = dict.fromkeys(("flow", "estimation", "velocity", "engineers", "forecast"), None)
    plan = plan_sprint(ctx, JsonlStore(tmp_path), [], [])
    assert plan.low is None and plan.high is None
    assert plan.note == "no history yet" and plan.status == "no_history"
    assert plan.inputs["done_samples"] == []
