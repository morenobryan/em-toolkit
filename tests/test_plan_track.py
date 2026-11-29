import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from typer.testing import CliRunner

from em.cli import app
from em.config import load_catalogue, save_team
from em.compute import write_snapshots
from em.dashboard_config import load_health
from em.health.page import build_model
from em.model import Issue
from em.plan.config import PlanFlags, PlanningConfig, TrackedProject, save_planning, writable_planning_path
from em.plan.history import ProjectSeries
from em.plan.timeoff import add_time_off
from em.plan.track import (
    Flag,
    PlanSnapshot,
    last_week_snapshot,
    flags_for,
    projects_at_risk_row,
    status,
    tracked_chance,
)
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx
from fixtures.synth import CATALOGUE, VETERANS, synth_config

ROOT = Path(__file__).resolve().parent.parent
runner = CliRunner()
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)  # a Tuesday
TODAY = date(2026, 11, 24)
CFG = PlanFlags()
EMPTY = ProjectSeries(weeks=[], done=[], added=[])


def snap(day=TODAY, chance=0.9, *, pid="p1", kind="fixed_scope", target=TODAY + timedelta(weeks=8),
         mvp_chance=None, mvp_remaining=None, remaining=10.0, basis_done="own", basis_growth="own",
         mvp_basis_growth=None, found=True):
    return PlanSnapshot(
        id=f"EXA:{pid}:{day.isoformat()}", team="EXA", project_id=pid, name="Alpha", kind=kind, day=day,
        found=found, target=target, unit="items", chance=chance, mvp_chance=mvp_chance,
        p50=TODAY + timedelta(weeks=4), p85=TODAY + timedelta(weeks=5), p95=TODAY + timedelta(weeks=6),
        remaining=remaining, mvp_remaining=mvp_remaining, added_4w=2.0, done_4w=8.0,
        basis_done=basis_done, basis_growth=basis_growth, mvp_basis_growth=mvp_basis_growth,
        bands={"will": 1, "coin": 0, "wont": 0})


def kinds(history, series=EMPTY, today=TODAY, holidays=()):
    return [f.kind for f in flags_for(history, series, CFG, today, list(holidays))]


# ------------------------------------------------------------------ flags, one rule at a time


def test_flag_low_chance_threshold():
    assert kinds([snap(chance=0.69)]) == ["low_chance"]
    assert kinds([snap(chance=0.70)]) == []
    assert kinds([snap(chance=None, target=None)]) == ["no_target"]


def test_flag_sharp_drop_threshold():
    then = TODAY - timedelta(days=14)
    flags = flags_for([snap(then, 0.80), snap(TODAY, 0.59)], EMPTY, CFG, TODAY, [])
    drop = [f for f in flags if f.kind == "sharp_drop"]
    assert len(drop) == 1 and drop[0].text == "Chance fell from 80% to 59% in 14 days"
    assert "sharp_drop" not in kinds([snap(then, 0.80), snap(TODAY, 0.61)])
    assert "sharp_drop" in kinds([snap(then, 0.80), snap(TODAY, 0.60)])  # exactly 20 points
    # A peak outside the window doesn't count.
    assert "sharp_drop" not in kinds([snap(TODAY - timedelta(days=15), 0.80), snap(TODAY, 0.59)])


def test_flag_scope_outrunning():
    outrun = ProjectSeries(weeks=["a", "b", "c", "d"], done=[5, 1, 1, 1], added=[0, 3, 3, 3])
    flags = flags_for([snap()], outrun, CFG, TODAY, [])
    assert [f.kind for f in flags] == ["scope_outrunning"]
    assert flags[0].text == "Scope added exceeded work done in each of the last 3 weeks"
    equal_last = ProjectSeries(weeks=["a", "b", "c"], done=[1, 1, 1], added=[3, 3, 1])
    assert kinds([snap()], equal_last) == []
    short = ProjectSeries(weeks=["a", "b"], done=[1, 1], added=[3, 3])
    assert kinds([snap()], short) == []


def test_flag_no_target():
    flags = flags_for([snap(chance=None, target=None)], EMPTY, CFG, TODAY, [])
    assert [(f.kind, f.text) for f in flags] == [("no_target", "No target date set")]


def test_flag_thin_data():
    assert kinds([snap(basis_done="assumed")]) == ["thin_data"]
    assert kinds([snap(basis_growth="unknown")]) == ["thin_data"]
    assert kinds([snap(basis_growth="borrowed")]) == []
    fixed = dict(kind="fixed_date", mvp_chance=0.9, mvp_remaining=3.0)
    assert kinds([snap(**fixed, mvp_basis_growth="unknown")]) == ["thin_data"]
    assert kinds([snap(**fixed, mvp_basis_growth="own")]) == []


def test_flag_stale():
    monday = date(2026, 11, 30)
    assert kinds([snap(date(2026, 11, 27))], today=monday) == []  # Friday is the previous working day
    assert kinds([snap(date(2026, 11, 26))], today=monday) == ["stale"]
    assert kinds([snap(date(2026, 11, 26))], today=monday, holidays=[date(2026, 11, 27)]) == []
    flags = flags_for([snap(date(2026, 11, 26))], EMPTY, CFG, monday, [])
    assert flags[0].text == "Latest snapshot is from 2026-11-26"


def test_flag_no_mvp():
    flags = flags_for([snap(kind="fixed_date", mvp_chance=None, mvp_remaining=None)], EMPTY, CFG, TODAY, [])
    assert [(f.kind, f.text) for f in flags] == [("no_mvp", "No MVP milestone set")]


def test_flag_target_passed():
    flags = flags_for([snap(chance=0.0, target=TODAY - timedelta(days=1))], EMPTY, CFG, TODAY, [])
    assert [f.kind for f in flags] == ["low_chance", "target_passed"]
    assert flags[1].text == "Target date 2026-11-23 has passed"
    assert kinds([snap(chance=1.0, remaining=0.0, target=TODAY - timedelta(days=1))]) == []


def test_flags_empty_history():
    assert flags_for([], EMPTY, CFG, TODAY, []) == []


# ------------------------------------------------------------------ status


def test_status_mapping():
    def fl(*ks):
        return [_flag(k) for k in ks]

    assert status(0.75, []) == "on_track"
    assert status(0.75, fl("sharp_drop")) == "at_risk"
    assert status(0.75, fl("scope_outrunning")) == "at_risk"
    assert status(0.75, fl("no_target", "thin_data")) == "on_track"
    assert status(0.70, []) == "on_track"
    assert status(0.55, fl("low_chance")) == "at_risk"
    assert status(0.40, fl("low_chance")) == "at_risk"
    assert status(0.39, fl("low_chance")) == "off_track"
    assert status(0.39, fl("low_chance", "sharp_drop")) == "off_track"
    assert status(None, fl("no_mvp")) == "mvp_undefined"
    assert status(None, []) == "unknown"


def _flag(kind):
    return Flag(project_id="p1", kind=kind, text=kind)


def test_fixed_date_flags_use_mvp_chance():
    s = snap(chance=0.2, kind="fixed_date", mvp_chance=0.9, mvp_remaining=3.0, mvp_basis_growth="own")
    assert tracked_chance(s) == 0.9
    assert tracked_chance(snap(chance=0.2)) == 0.2
    flags = flags_for([s], EMPTY, CFG, TODAY, [])
    assert "low_chance" not in [f.kind for f in flags]
    assert status(tracked_chance(s), flags) == "on_track"
    # A sharp drop is judged on the MVP chance too.
    then = snap(TODAY - timedelta(days=3), chance=0.9, kind="fixed_date", mvp_chance=0.95, mvp_remaining=3.0,
                mvp_basis_growth="own")
    now = snap(chance=0.9, kind="fixed_date", mvp_chance=0.72, mvp_remaining=3.0, mvp_basis_growth="own")
    assert kinds([then, now]) == ["sharp_drop"]


# ------------------------------------------------------------------ dashboard metric


def test_projects_at_risk_row_and_grey_reason(tmp_path):
    team = synth_config()
    flags = {"p1": [_flag("low_chance")], "p2": [_flag("no_target"), _flag("thin_data")],
             "p3": [_flag("sharp_drop"), _flag("scope_outrunning")]}
    row = projects_at_risk_row(team, TODAY, flags, 3, NOW)
    assert (row.metric_id, row.segment, row.status, row.value, row.period_kind) == (
        "plan.projects_at_risk", None, "ok", 2, "week")

    empty = projects_at_risk_row(team, TODAY, {}, 0, NOW)
    assert empty.status == "not_configured" and empty.extras == {"reason": "No tracked projects"}

    catalogue = load_catalogue(ROOT / "config" / "metrics.yaml")
    health = load_health(ROOT / "config" / "health.yaml", catalogue)
    planning = next(a for a in health.areas if a.id == "planning")
    ref = next(m for m in planning.metrics if m.id == "plan.projects_at_risk")
    assert (ref.direction, ref.role, ref.red_above, ref.yellow_above) == ("lower_better", "threshold", 1, 0)

    store = JsonlStore(tmp_path)
    write_snapshots(store, [empty])
    model = build_model(store, team, health, catalogue, NOW, [])
    area = next(a for a in model.areas if a.area_id == "planning")
    mc = next(m for m in area.metrics if m.metric_id == "plan.projects_at_risk")
    assert (mc.colour, mc.reason) == ("grey", "No tracked projects")

    write_snapshots(store, [row])
    model = build_model(store, team, health, catalogue, NOW, [])
    area = next(a for a in model.areas if a.area_id == "planning")
    mc = next(m for m in area.metrics if m.metric_id == "plan.projects_at_risk")
    assert (mc.colour, mc.reason) == ("red", "2 projects, above the red limit of 1")


# ------------------------------------------------------------------ CLI: snapshot, flags, report


def _mvp_project():
    done = [{"id": f"d{w}-{n}", "created_week": -11, "done_week": w} for w in range(-10, 0) for n in range(2)]
    open_ = [{"id": f"o{n}", "key": f"EXA-o{n}", "title": f"Ticket o{n}", "created_week": -11,
              "sort": float(n), "milestone": "m1" if n < 3 else None} for n in range(8)]
    return {"id": "p1", "name": "Alpha", "status": "started", "issues": done + open_,
            "milestones": [{"id": "m1", "name": "MVP", "target": TODAY + timedelta(weeks=3)}]}


def _data(tmp_path, tps):
    data = tmp_path / "data"
    plan_ctx([_mvp_project()], NOW, store_root=data)
    store = JsonlStore(data)
    store.upsert([i.model_copy(update={"assignee_id": "ada"}) for i in store.load(Issue)])
    (data / "config" / "teams").mkdir(parents=True)
    team = synth_config().model_copy(update={"people": [p for p in synth_config().people if p.id in VETERANS]})
    save_team(team, data / "config" / "teams" / "exa.yaml")
    save_planning(PlanningConfig(projects=tps), writable_planning_path(data))
    return data, team


def _base(data, now=NOW):
    return ["--config", str(CATALOGUE.parent), "--data", str(data), "--now", now.isoformat()]


def test_snapshot_with_mixed_units_writes_every_row(tmp_path):
    # Ruling Q18: one project forecast in items and another in points must not collide.
    data = tmp_path / "data"
    p2 = _mvp_project()
    p2 = {**p2, "id": "p2", "name": "Beta", "milestones": [],
          "issues": [{**i, "id": "b" + i["id"], **({"key": "EXB-" + i["key"]} if "key" in i else {}),
                      "milestone": None} for i in p2["issues"]]}
    plan_ctx([_mvp_project(), p2], NOW, store_root=data)
    (data / "config" / "teams").mkdir(parents=True)
    team = synth_config().model_copy(update={"people": [p for p in synth_config().people if p.id in VETERANS]})
    save_team(team, data / "config" / "teams" / "exa.yaml")
    save_planning(PlanningConfig(projects=[
        TrackedProject(linear_project_id="p1", kind="fixed_date", unit="items"),
        TrackedProject(linear_project_id="p2", kind="fixed_scope", unit="points")]), writable_planning_path(data))
    r = runner.invoke(app, ["plan", "snapshot", *_base(data)])
    assert r.exit_code == 0, r.output
    rows = [json.loads(line) for p in sorted((data / "snapshots" / "metrics").glob("*.jsonl"))
            for line in p.read_text().splitlines()]
    segs = {row["segment"] for row in rows if row["metric_id"] == "plan.backtest_calibration"}
    assert segs == {"items:growth", "items:no_growth", "points:growth", "points:no_growth"}
    assert any(row["metric_id"] == "plan.projects_at_risk" for row in rows)


def test_snapshot_idempotent_same_day(tmp_path):
    data, _ = _data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_date")])
    r = runner.invoke(app, ["plan", "snapshot", *_base(data)])
    assert r.exit_code == 0, r.output
    assert r.output.startswith("1 projects tracked, ") and "0 rows changed" not in r.output
    r = runner.invoke(app, ["plan", "snapshot", *_base(data, NOW + timedelta(hours=3))])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "1 projects tracked, 0 rows changed"

    snaps = JsonlStore(data).load(PlanSnapshot)
    assert [s.id for s in snaps] == ["EXA:p1:2026-11-24"]
    s = snaps[0]
    assert s.kind == "fixed_date" and s.mvp_chance == 1.0 and s.mvp_remaining == 3.0 and s.remaining == 8.0
    assert s.done_4w == 8.0 and s.added_4w == 0.0 and s.target == TODAY + timedelta(weeks=3)
    assert sum(s.bands.values()) == 8 and set(s.bands) == {"will", "coin", "wont"}
    assert JsonlStore(data).read_state("plan_milestone_seen")  # milestone membership recorded

    rows = [json.loads(line) for p in sorted((data / "snapshots" / "metrics").glob("*.jsonl"))
            for line in p.read_text().splitlines()]
    risk = [r for r in rows if r["metric_id"] == "plan.projects_at_risk"]
    assert len(risk) == 1 and risk[0]["value"] == 0 and risk[0]["status"] == "ok"

    r = runner.invoke(app, ["plan", "flags", "--json", *_base(data)])
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert [p["project_id"] for p in out["projects"]] == ["p1"]
    assert out["projects"][0]["status"] == "on_track"


def test_snapshot_with_nothing_tracked(tmp_path):
    data, _ = _data(tmp_path, [])
    r = runner.invoke(app, ["plan", "snapshot", *_base(data)])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "0 projects tracked, 1 rows changed"


def test_report_changes_since_last_week_and_no_names(tmp_path):
    data, team = _data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_date")])
    store = JsonlStore(data)
    add_time_off(store, team, "bo", TODAY + timedelta(days=7), TODAY + timedelta(days=9), False, NOW)

    # No snapshot from last week yet: no deltas.
    assert runner.invoke(app, ["plan", "snapshot", *_base(data)]).exit_code == 0
    r = runner.invoke(app, ["plan", "report", "--json", *_base(data)])
    assert r.exit_code == 0, r.output
    p = json.loads(r.output)["projects"][0]
    assert p["changes"] is None and p["changes_note"] == "no snapshot from last week"

    # A snapshot 6 days back (within ±3 of a week) gives the deltas.
    last = snap(TODAY - timedelta(days=6), chance=0.1, kind="fixed_date", mvp_chance=0.6, mvp_remaining=5.0,
                remaining=12.0, mvp_basis_growth="own")
    store.upsert([last])
    r = runner.invoke(app, ["plan", "report", "--json", *_base(data)])
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert list(out) == sorted(out) and {"projects", "sprint", "data_as_of"} <= set(out)
    p = out["projects"][0]
    assert p["name"] == "Alpha" and p["kind"] == "fixed_date" and p["status"] == "on_track"
    assert p["changes"] == {"since": (TODAY - timedelta(days=6)).isoformat(), "chance_then": 0.6, "chance_now": 1.0,
                            "remaining_then": 12.0, "remaining_now": 8.0,
                            "mvp_remaining_then": 5.0, "mvp_remaining_now": 3.0, "scope_added": 0.0}
    assert p["changes_note"] is None
    assert p["mvp"]["chance"] == 1.0 and p["mvp"]["name"] == "MVP"
    assert [i["key"] for i in p["mvp"]["will"]][:3] == ["EXA-o0", "EXA-o1", "EXA-o2"]
    assert set(p["finish"]) == {"p50", "p85", "p95"}
    assert "sprint" in out and "capacity" in out["sprint"]

    for person in synth_config().people:
        assert person.name not in r.output and f'"{person.id}"' not in r.output
    assert "assignee" not in r.output.lower()


def test_scope_added_counts_weeks_ended_after_last_snapshot():
    from em.plan.track import _scope_added
    s = ProjectSeries(weeks=["2026-W45", "2026-W46", "2026-W47"], done=[0, 0, 0], added=[5, 2, 3])
    # W46 ends Monday 2026-11-16, W47 ends 2026-11-23 (Europe/Berlin).
    assert _scope_added(s, date(2026, 11, 18), "Europe/Berlin") == 3.0
    assert _scope_added(s, date(2026, 11, 15), "Europe/Berlin") == 5.0
    assert _scope_added(s, date(2026, 11, 23), "Europe/Berlin") == 0.0


def test_last_week_snapshot_within_three_days():
    hist = [snap(TODAY - timedelta(days=d)) for d in (11, 5, 1)]
    assert last_week_snapshot(hist, TODAY).day == TODAY - timedelta(days=5)
    assert last_week_snapshot([snap(TODAY - timedelta(days=11)), snap(TODAY)], TODAY) is None
    # Equally close on both sides: the earlier one.
    tie = [snap(TODAY - timedelta(days=9)), snap(TODAY - timedelta(days=5))]
    assert last_week_snapshot(tie, TODAY).day == TODAY - timedelta(days=9)
    assert last_week_snapshot([snap(TODAY - timedelta(days=10))], TODAY).day == TODAY - timedelta(days=10)
    assert last_week_snapshot([snap(TODAY - timedelta(days=4))], TODAY).day == TODAY - timedelta(days=4)
    assert last_week_snapshot([snap(TODAY - timedelta(days=3))], TODAY) is None


def test_report_text_output(tmp_path):
    data, _ = _data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_date")])
    assert runner.invoke(app, ["plan", "snapshot", *_base(data)]).exit_code == 0
    r = runner.invoke(app, ["plan", "report", *_base(data)])
    assert r.exit_code == 0, r.output
    assert "Alpha" in r.output and "on_track" in r.output
    r = runner.invoke(app, ["plan", "flags", *_base(data)])
    assert r.exit_code == 0, r.output
    assert "Alpha" in r.output


# ------------------------------------------------------------------ update-due

def _due(tmp_path, day, holidays=()):
    data, _ = _data(tmp_path, [])
    if holidays:
        from em.ceremonies.config import CeremoniesConfig, save_ceremonies
        cfg = CeremoniesConfig.model_validate({"team": "EXA", "bryan_email": "b@example.com",
                                               "timezone": "Europe/Berlin", "holidays": holidays})
        save_ceremonies(cfg, data / "config" / "ceremonies.yaml")
    r = runner.invoke(app, ["plan", "update-due", "--json", *_base(data, day)])
    assert r.exit_code == 0, r.output
    return json.loads(r.output)


def test_update_due_on_the_weekday(tmp_path):
    out = _due(tmp_path, datetime(2026, 11, 26, 6, 0, tzinfo=UTC))  # Thursday 07:00 Berlin
    assert out == {"due": True, "week": "2026-W48", "weekday": "thu"}


def test_update_not_due_on_wednesday(tmp_path):
    out = _due(tmp_path, datetime(2026, 11, 25, 6, 0, tzinfo=UTC))
    assert out["due"] is False and out["week"] == "2026-W48"


def test_update_due_uses_team_local_date(tmp_path):
    # Wednesday 23:30 UTC is already Thursday in Berlin.
    assert _due(tmp_path, datetime(2026, 11, 25, 23, 30, tzinfo=UTC))["due"] is True


def test_update_shifts_to_next_working_day_after_holiday(tmp_path):
    hol = ["2026-11-26"]
    assert _due(tmp_path / "a", datetime(2026, 11, 26, 6, 0, tzinfo=UTC), hol)["due"] is False
    assert _due(tmp_path / "b", datetime(2026, 11, 27, 6, 0, tzinfo=UTC), hol) == {
        "due": True, "week": "2026-W48", "weekday": "thu"}


def test_update_week_id_is_iso_week_at_year_end():
    from em.plan.track import update_due
    assert update_due(date(2026, 12, 31), "thu", [])["week"] == "2026-W53"
    assert update_due(date(2027, 1, 1), "thu", [])["week"] == "2026-W53"


def test_report_mvp_will_is_mvp_issues_only(tmp_path):
    # Ruling Q16: mvp.will / mvp.at_risk list MVP issues only, banded in the MVP model (MVP issues,
    # MVP growth), from the same source as mvp.chance; the project's bands are separate.
    from em.plan.forecasts import forecast_project
    from em.plan.track import tracked_chance

    tp = TrackedProject(linear_project_id="p1", kind="fixed_date")
    data, _ = _data(tmp_path, [tp])
    assert runner.invoke(app, ["plan", "snapshot", *_base(data)]).exit_code == 0
    r = runner.invoke(app, ["plan", "report", "--json", *_base(data)])
    assert r.exit_code == 0, r.output
    p = json.loads(r.output)["projects"][0]
    mvp_keys = {"EXA-o0", "EXA-o1", "EXA-o2"}
    will = [i["key"] for i in p["mvp"]["will"]]
    at_risk = [i["key"] for i in p["mvp"]["at_risk"]]
    assert will and set(will) <= mvp_keys and set(at_risk) <= mvp_keys
    assert sorted(will + at_risk) == sorted(mvp_keys)
    assert all(set(i) == {"key", "title"} for i in p["mvp"]["will"] + p["mvp"]["at_risk"])
    assert p["tracked_chance"] == p["mvp"]["chance"]
    assert p["project_bands"] == {"will": 6, "coin": 0, "wont": 2}  # the whole project, counts only

    # Every mvp.will issue makes it (>= 85%) in the MVP model.
    store = JsonlStore(data)
    stored = store.load(PlanSnapshot)[0]
    assert stored.mvp_will == p["mvp"]["will"] and stored.mvp_at_risk == p["mvp"]["at_risk"]
    assert tracked_chance(stored) == p["mvp"]["chance"]
    from em.compute import build_context
    from em.config import load_catalogue
    ctx = build_context(store, synth_config().model_copy(update={"people": [
        x for x in synth_config().people if x.id in VETERANS]}), load_catalogue(CATALOGUE), NOW,
        {"linear": NOW, "github": NOW})
    fc = forecast_project(ctx, store, PlanningConfig(projects=[tp]), tp, [], [])
    chances = {r.key: c for r, c, _ in fc.mvp.ranked}
    assert set(chances) == mvp_keys
    assert all(chances[k] >= 0.85 for k in will) and all(chances[k] < 0.85 for k in at_risk)


def test_report_tracked_chance_fixed_scope(tmp_path):
    data, _ = _data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_scope",
                                              target=TODAY + timedelta(weeks=3))])
    assert runner.invoke(app, ["plan", "snapshot", *_base(data)]).exit_code == 0
    r = runner.invoke(app, ["plan", "report", "--json", *_base(data)])
    p = json.loads(r.output)["projects"][0]
    assert p["mvp"] is None and p["tracked_chance"] == p["chance"]


def test_plan_commands_report_a_bad_team_before_a_bad_now(tmp_path):
    data, _ = _data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_date")])
    for cmd in ("snapshot", "flags", "report"):
        args = ["plan", cmd, "--config", str(ROOT / "config"), "--data", str(data)]
        both = runner.invoke(app, [*args, "--team", "nope", "--now", "garbage"])
        assert both.exit_code == 1 and both.output.strip() == "error: unknown team: nope", cmd
        bad_now = runner.invoke(app, [*args, "--now", "garbage"])
        assert bad_now.exit_code == 1 and "garbage" in bad_now.output, cmd


def test_plan_commands_report_a_bad_config_before_a_bad_now(tmp_path):
    data, _ = _data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_date")])
    writable_planning_path(data).write_text("projects: [not-a-project]\n", encoding="utf-8")
    for cmd in ("snapshot", "flags", "report"):
        r = runner.invoke(app, ["plan", cmd, "--config", str(ROOT / "config"), "--data", str(data),
                                "--now", "garbage"])
        assert r.exit_code == 1 and "garbage" not in r.output and r.output.startswith("error: "), cmd


def test_report_and_sprint_with_no_history_say_so(tmp_path):
    """Sweep I2 / Ruling S10: a first run with nothing done yet does not crash planning."""
    data = tmp_path / "data"
    plan_ctx([], NOW, store_root=data)
    (data / "config" / "teams").mkdir(parents=True)
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")
    save_planning(PlanningConfig(projects=[]), writable_planning_path(data))
    r = runner.invoke(app, ["plan", "report", "--json", *_base(data)])
    assert r.exit_code == 0, r.output
    s = json.loads(r.output)["sprint"]
    assert s["low"] is None and s["high"] is None and s["note"] == "no history yet"
    r = runner.invoke(app, ["plan", "report", *_base(data)])
    assert r.exit_code == 0 and "no history yet" in r.output
    r = runner.invoke(app, ["plan", "sprint", *_base(data)])
    assert r.exit_code == 0 and "no history yet" in r.output


def test_report_sprint_has_no_note_key_with_history(tmp_path):
    """The sprint `note` appears only when set (no history), so a team with history reports as before."""
    data, _ = _data(tmp_path, [TrackedProject(linear_project_id="p1", kind="fixed_date")])
    r = runner.invoke(app, ["plan", "report", "--json", *_base(data)])
    assert r.exit_code == 0, r.output
    sprint = json.loads(r.output)["sprint"]
    assert sprint["low"] is not None and "note" not in sprint
