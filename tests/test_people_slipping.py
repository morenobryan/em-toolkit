import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from typer.testing import CliRunner

from em.cli import app
from em.compute import write_snapshots
from em.config import save_team
from em.metrics.rows import MetricRow
from em.people.availability import TimeOffCoverage
from em.people.config import PeopleConfig
from em.people.questions import SLIPPING_QUESTIONS, pick
from em.people.roles import RoleChange
from em.people.slipping import signals, slipping, slipping_dict
from em.plan.timeoff import active_time_off
from fixtures.peoplefix import people_ctx, synced
from fixtures.synth import CATALOGUE

runner = CliRunner()
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)  # Friday; the last closed week starts Mon 16 Nov
LAST_WEEK = date(2026, 11, 16)
CONFIG_DIR = Path(CATALOGUE).parent
WINDOW = ["2026-W44", "2026-W45", "2026-W46", "2026-W47"]


def monday(i: int, n: int) -> date:
    """Monday of week i of n closed weeks, oldest first."""
    return LAST_WEEK - timedelta(weeks=n - 1 - i)


def series(values: list[float], person: str = "ada", unit: str = "items") -> list[dict]:
    """Done issues per closed week, oldest first: `v` items, or one issue of `v` points."""
    out = []
    for i, v in enumerate(values):
        wed = datetime.combine(monday(i, len(values)) + timedelta(days=2), datetime.min.time(), UTC)
        wed = wed.replace(hour=10)
        counts = [(1, v)] if unit == "points" else [(int(v), 1)]
        for n, pts in counts:
            for k in range(n):
                out.append({"id": f"{person}-{i}-{k}", "assignee": person, "points": pts,
                            "started": wed - timedelta(days=1), "done": wed + timedelta(minutes=k)})
    return out


def covered(person: str = "ada", end: date = date(2026, 11, 27)) -> list[TimeOffCoverage]:
    return [TimeOffCoverage(id=f"calendar:{person}:x", person=person, source="calendar",
                            start=date(2026, 1, 1), end=end, recorded_at=NOW)]


def _cal(segment: str, value: float) -> MetricRow:
    at = datetime(2026, 11, 16, tzinfo=UTC)
    return MetricRow(metric_id="forecast.backtest_calibration", team="EXA", segment=segment,
                     period_kind="window", period="2026-W47", period_start=at, value=value, n=6,
                     coverage=1.0, method_version=1, data_as_of=at, computed_at=at, status="ok")


def _setup(values, unit="items", specs=None, points_calibrated=None, store_root=None):
    ctx, store = people_ctx({"issues": series(values, unit=unit), "snapshots": False, **(specs or {})},
                            NOW, store_root=store_root)
    if points_calibrated if points_calibrated is not None else unit == "points":
        write_snapshots(store, [_cal("items", 0.6), _cal("points", 0.84)])
    return ctx, store


def run(values, unit="items", specs=None, coverage=None, changes=(), points_calibrated=None, person="ada"):
    ctx, store = _setup(values, unit, specs, points_calibrated)
    return slipping(ctx, store, PeopleConfig(), person, [], active_time_off(store),
                    covered() if coverage is None else coverage, list(changes))


def test_single_bad_week_never_fires():
    for window in ([3, 3, 0, 3], [0, 3, 3, 3], [3, 3, 3, 0]):
        s = run([3] * 12 + window)
        assert (s.status, s.firing, s.rule, s.question) == ("ok", False, None, None)
        assert s.baseline_median == 3 and s.baseline_n == 12 and s.window_median == 3


def test_fires_on_drop_and_rule():
    s = run([3] * 12 + [1.5, 1.5, 2, 1.5], unit="points")
    assert (s.status, s.firing, s.unit, s.rule) == ("ok", True, "points", "3_of_4_below_q1")
    assert (s.baseline_median, s.baseline_q1, s.baseline_n, s.window_median) == (3, 3, 12, 1.5)
    assert [w["week"] for w in s.window] == WINDOW
    assert [w["value"] for w in s.window] == [1.5, 1.5, 2, 1.5]
    assert all(w["known"] and not w["excluded"] and w["availability"] == 1.0 for w in s.window)
    assert s.question == pick(SLIPPING_QUESTIONS, "ada") and s.question in SLIPPING_QUESTIONS


def test_xmr_rule_named_when_quartile_rule_does_not_hold():
    # Baseline median 3, q1 3, lower limit about 2.84. The window median 2 is 30% below 3 and only
    # 2 weeks are below q1, but the zeros are beyond the lower limit. The 4s above the upper limit
    # are not a drop, so they never count.
    s = run([3] * 11 + [4] + [0, 4, 4, 0])
    assert (s.window_median, s.baseline_q1) == (2, 3)
    assert (s.status, s.firing, s.rule) == ("ok", True, "xmr:beyond_limit")
    # When both hold, the quartile rule is named.
    s = run([3] * 11 + [4] + [2, 2, 6, 2])
    assert s.window_median == 2 and s.baseline_q1 == 3
    assert (s.firing, s.rule) == (True, "3_of_4_below_q1")


def test_drop_without_rule_does_not_fire():
    # Baseline median 3 and q1 1; limits 3 +/- 10.6 (floor 0); the window sits just below the centre.
    s = run([1, 5] * 6 + [2, 2, 2, 2])
    assert (s.baseline_median, s.baseline_q1, s.window_median) == (3, 1, 2)
    assert (s.status, s.firing, s.rule, s.question) == ("ok", False, None, None)


def test_not_enough_history_below_12_weeks():
    s = run([3] * 11 + [1, 1, 1, 1])
    assert (s.status, s.firing, s.baseline_n, s.rule) == ("not_enough_history", False, 11, None)
    assert [w["week"] for w in s.window] == WINDOW
    assert run([3] * 12 + [1, 1, 1, 1]).firing


def test_unknown_time_off_blocks_firing():
    s = run([3] * 12 + [1, 1, 1, 1], coverage=covered(end=date(2026, 11, 8)))  # W46, W47 not covered
    assert [w["known"] for w in s.window] == [True, True, False, False]
    assert [w["reason"] for w in s.window] == [None, None, "availability unknown", "availability unknown"]
    assert (s.status, s.firing, s.rule, s.question) == ("not_enough_time_off_data", False, None, None)
    assert any("availability unknown" in c for c in s.context)
    # A manual time-off record also makes its week known.
    off = {"time_off": [{"person": "ada", "start": date(2026, 11, 16), "end": date(2026, 11, 16), "half_day": True}]}
    s = run([3] * 12 + [1, 1, 1, 1], specs=off, coverage=covered(end=date(2026, 11, 8)))
    assert [w["known"] for w in s.window] == [True, True, False, True]
    assert (s.status, s.firing) == ("ok", True)


def test_low_availability_week_excluded():
    # Window week W46 with 4 of 5 days off: availability 0.2, excluded; W45 with 3 off: 0.4, kept.
    off = {"time_off": [{"person": "ada", "start": date(2026, 11, 9), "end": date(2026, 11, 12)},
                        {"person": "ada", "start": date(2026, 11, 2), "end": date(2026, 11, 4)}]}
    s = run([3] * 12 + [3, 1, 0, 3], specs=off)
    w45, w46 = s.window[1], s.window[2]
    assert (w45["availability"], w45["excluded"], w45["value"]) == (0.4, False, 2.5)
    assert (w46["availability"], w46["excluded"], w46["value"], w46["reason"]) == (
        0.2, True, None, "availability under 0.4")
    assert s.window_median == 3 and not s.firing
    assert any("2 of the 4 weeks had time off" in c for c in s.context)
    # An excluded baseline week does not count towards the 12.
    off = {"time_off": [{"person": "ada", "start": date(2026, 8, 31), "end": date(2026, 9, 4)}]}
    s = run([3] * 12 + [1, 1, 1, 1], specs=off)
    assert (s.status, s.baseline_n) == ("not_enough_history", 11)
    s = run([3] * 13 + [1, 1, 1, 1], specs=off)
    assert (s.status, s.baseline_n, s.firing) == ("ok", 12, True)


def test_role_change_restarts_baseline():
    change = RoleChange(id="ada:2026-09-14", person="ada", on=date(2026, 9, 14), level="L4", recorded_at=NOW)
    s = run([3] * 16 + [1, 1, 1, 1], changes=[change])
    assert (s.status, s.baseline_n, s.firing) == ("not_enough_history", 6, False)  # Sep 14 .. Oct 19
    assert run([3] * 16 + [1, 1, 1, 1]).baseline_n == 16
    # Allocation from a role change is read per week: half allocation doubles the per-available-week value.
    half = RoleChange(id="ada:2026-01-05", person="ada", on=date(2026, 1, 5), allocation=0.5, recorded_at=NOW)
    s = run([3] * 12 + [3, 3, 3, 3], changes=[half])
    assert s.window[0]["availability"] == 0.5 and s.window[0]["value"] == 6 and s.baseline_median == 6


def test_points_when_unit_points_else_items():
    pts = [5] * 12 + [5, 5, 5, 5]
    assert run(pts, unit="points").unit == "points"
    assert run(pts, unit="points").baseline_median == 5
    s = run(pts, unit="points", points_calibrated=False)
    assert (s.unit, s.baseline_median) == ("items", 1)  # one 5-point issue per week
    # Estimates off (scale: none): items, even when points backtest better.
    s = run(pts, unit="points", specs={"estimates": "none"}, points_calibrated=True)
    assert (s.unit, s.baseline_median) == ("items", 1)


def test_ineligible_people_get_no_signal():
    people = {"people": [{"id": "ada", "github": None}, {"id": "bo", "team_end": date(2026, 10, 1)},
                         {"id": "ed", "team_start": date(2026, 10, 1)}]}
    for person, status in (("ada", "not_configured"), ("bo", "not_member"), ("ed", "ramping")):
        s = run([3] * 12 + [1, 1, 1, 1], specs=people, person=person)
        assert (s.status, s.firing, s.window, s.question, s.rule) == (status, False, [], None, None)


def test_slipping_context():
    reviews = [{"pr": 1, "author": "ada-synth", "at": datetime(2026, 11, d, 10, tzinfo=UTC)} for d in (3, 4, 10, 17)]
    specs = {"prs": [{"number": 1, "author": "bo-synth", "created": datetime(2026, 7, 1, tzinfo=UTC)}],
             "reviews": reviews,
             "issues": [*series([3] * 12 + [1, 1, 1, 1], unit="points"),
                        {"id": "big", "assignee": "ada", "points": 8,
                         "started": datetime(2026, 11, 2, 9, tzinfo=UTC), "done": datetime(2026, 11, 6, 9, tzinfo=UTC)}]}
    ctx, store = people_ctx({**specs, "snapshots": False}, NOW)
    s = slipping(ctx, store, PeopleConfig(), "ada", [], active_time_off(store), covered(), [])
    assert s.unit == "items"
    assert "1 of 5 tickets in the window were 8+ points" in s.context
    assert "reviews given: 1.0 per week in the window vs 0.0 per week in the baseline" in s.context


def test_signals_combined_json(tmp_path):
    data = tmp_path / "data"
    ctx, store = _setup([3] * 12 + [1, 1, 1, 1], store_root=data)
    store.upsert(covered())
    out = signals(ctx, store, PeopleConfig(), "ada", [], active_time_off(store), covered(), [])
    assert list(out) == sorted(out) == ["data_as_of", "person", "slipping", "stuck", "waiting"]
    assert out["person"] == "ada" and out["stuck"] == [] and out["waiting"] == []
    assert out["slipping"]["firing"] is True and out["slipping"]["status"] == "ok"
    json.dumps(out)

    (data / "config" / "teams").mkdir(parents=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    args = ["--config", str(CONFIG_DIR), "--data", str(data), "--now", NOW.isoformat()]
    r = runner.invoke(app, ["person", "slipping", *args, "--person", "ada", "--json"])
    assert json.loads(r.output)["status"] == "stale_data"  # never synced: no judgement
    synced(store, NOW)
    r = runner.invoke(app, ["person", "signals", *args, "--person", "ada", "--json"])
    assert r.exit_code == 0, r.output
    cli = json.loads(r.output)
    assert sorted(cli) == ["data_as_of", "person", "slipping", "stuck", "waiting"] and cli["slipping"]["firing"] is True
    assert "bo" not in cli["slipping"]["window"].__repr__()
    r = runner.invoke(app, ["person", "slipping", *args, "--person", "ada", "--json"])
    assert r.exit_code == 0 and json.loads(r.output)["rule"] == "3_of_4_below_q1"
    r = runner.invoke(app, ["person", "slipping", *args, "--person", "ada"])
    assert r.exit_code == 0, r.output
    assert "Items done per available week: 1 over the last 4 weeks vs about 3 usually (12-week baseline)" in r.output
    r = runner.invoke(app, ["person", "signals", *args, "--person", "ada"])
    assert r.exit_code == 0 and "no stuck work" in r.output and "Items done per available week" in r.output
    assert runner.invoke(app, ["person", "slipping", *args, "--person", "nobody"]).exit_code == 1


def test_vacation_then_one_bad_week_does_not_fire():
    # Ruling P10: 3 weeks of recorded leave, then a 0 week on return. Only 1 window week is both
    # included and known, so there is nothing to judge.
    off = [{"person": "ada", "start": monday(12, 16), "end": monday(14, 16) + timedelta(days=4)}]
    s = run([3] * 12 + [0, 0, 0, 0], specs={"time_off": off})
    assert (s.status, s.firing, s.rule, s.question) == ("not_enough_available_weeks", False, None, None)
    assert s.reason == "not enough available weeks in the window to judge"


def test_stale_sync_does_not_fire():
    # Ruling P11: the sync stopped two weeks ago, so the last two closed weeks look empty.
    stale = {"linear": datetime(2026, 11, 13, 12, tzinfo=UTC), "github": datetime(2026, 11, 20, 12, tzinfo=UTC)}
    s = run([3] * 12 + [3, 1, 0, 0], specs={"data_as_of": stale})
    assert (s.status, s.firing, s.rule, s.question) == ("stale_data", False, None, None)
    assert "Linear/GitHub data last synced 2026-11-13" in s.context
    # Fresh data: the same series fires.
    assert run([3] * 12 + [3, 1, 0, 0]).firing


def test_signals_json_has_data_as_of():
    ctx, store = _setup([3] * 12 + [3, 3, 3, 3])
    out = signals(ctx, store, PeopleConfig(), "ada", [], active_time_off(store), covered(), [])
    assert out["data_as_of"] == {"github": NOW.isoformat(), "linear": NOW.isoformat()}


def test_facts_built_in_code():
    s = slipping_dict(run([3] * 12 + [1.5, 1.5, 2, 1.5], unit="points"))
    assert s["facts"] == "Points done per available week: 1.5 over the last 4 weeks vs about 3 usually (12-week baseline)."
    s = slipping_dict(run([3] * 12 + [1, 1, 1, 1]))
    assert s["facts"] == "Items done per available week: 1 over the last 4 weeks vs about 3 usually (12-week baseline)."
    # No judged weeks: n/a, never a made-up number.
    s = slipping_dict(run([3] * 11 + [1, 1, 1, 1]))
    assert s["facts"] == "Items done per available week: 1 over the last 4 weeks vs about 3 usually (11-week baseline)."
    people = {"people": [{"id": "ada", "github": None}]}
    assert slipping_dict(run([3] * 16, specs=people))["facts"] is None  # no signal, no facts


def test_points_context_counts_unestimated_items():
    extra = {"id": "noest", "assignee": "ada", "points": None,
             "started": datetime(2026, 11, 9, 9, tzinfo=UTC), "done": datetime(2026, 11, 10, 9, tzinfo=UTC)}
    s = run([3] * 12 + [3, 3, 3, 3], unit="points",
            specs={"issues": [*series([3] * 12 + [3, 3, 3, 3], unit="points"), extra]})
    assert s.unit == "points"
    assert "1 of 5 completed items unestimated" in s.context
    assert not any("unestimated" in c for c in run([3] * 16).context)  # items mode: not shown


def test_two_weeks_off_and_one_bad_week_does_not_fire():
    off = [{"person": "ada", "start": monday(14, 16), "end": monday(15, 16) + timedelta(days=4)}]
    s = run([3] * 12 + [3, 0, 0, 0], specs={"time_off": off})
    assert (s.status, s.firing, s.rule) == ("not_enough_available_weeks", False, None)
    assert s.reason == "not enough available weeks in the window to judge"
