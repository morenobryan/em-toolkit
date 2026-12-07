"""The planning page's JavaScript simulation must match em.plan.sim (spec §7.8: within 2 points;
in practice bit-for-bit, since both use one Mulberry32 stream in the same draw order)."""

import json
import shutil
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from em.plan.config import PlanningConfig, TrackedProject
from em.plan.forecasts import capacity_weeks, forecast_project
from em.plan.page import _page_inputs, mvp_prefix, unified_ranked
from em.plan.sim import (
    amount_percentiles,
    chance_within,
    cut_chance,
    finish_percentiles,
    item_chances,
    simulate_by_date,
    simulate_scope,
)
from em.plan.sprint import plan_sprint
from fixtures.planfix import plan_ctx

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

WHATIF = Path(__file__).resolve().parent.parent / "src" / "em" / "plan" / "whatif.js"
TOL = 1e-9
SPEC_TOL = 0.02
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)

HARNESS = """
const w = require(process.argv[2]);
const cases = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
const r = w.mulberry32(1);
const out = {floats: [r(), r(), r()], scope: [], bydate: [], project: null, sprint: null};
for (const c of cases.scope) {
  const s = w.simulateScope(c.remaining, c.done, c.add, c.ratios, c.trials, c.seed, c.horizon, c.growth);
  out.scope.push({chances: c.weeks.map(k => w.chanceWithin(s, k)), pct: w.finishPercentiles(s),
                  added_mean: s.addedMean});
}
for (const c of cases.bydate) {
  const s = w.simulateByDate(c.initial, c.done, c.add, c.ratios, c.weeks, c.trials, c.seed, c.growth);
  out.bydate.push({items: w.itemChances(s, c.sizes), cut: w.cutChance(s, c.sizes, c.cut),
                   amounts: w.amountPercentiles(s)});
}
const p = cases.project;
let t0 = Date.now();
const res = w.projectWhatIf(p.inputs, p.ctl);
out.project_ms = Date.now() - t0;
out.project = {chance: res.chance, mvp: res.mvpChance, ratios: res.ratios, items: res.items,
               finish: res.finish.map(k => k === null ? null : w.addWeeks(p.inputs.today, k))};
out.sprint = w.sprintWhatIf(cases.sprint.inputs, cases.sprint.out_days);
out.partial = cases.partial.map(c => {
  const r = w.projectWhatIf(c.inputs, c.ctl);
  return {chance: r.chance, mvp: r.mvpChance, ratios: r.ratios, items: r.items,
          finish: r.finish.map(k => k === null ? null : w.addWeeks(c.inputs.today, k))};
});
console.log(JSON.stringify(out));
"""

SCOPE = [
    dict(remaining=20.0, done=[1.0, 2.0, 3.0, 0.0, 4.0], add=[0.0, 1.0, 0.0, 2.0], ratios=[1.0, 0.5, 0.8],
         trials=2000, seed=20261124, horizon=104, growth=1.0, weeks=[4, 8, 12]),
    dict(remaining=7.5, done=[0.5, 1.5, 2.5], add=[], ratios=[], trials=1500, seed=7, horizon=104,
         growth=0.5, weeks=[1, 3, 5]),
    dict(remaining=60.0, done=[0.0, 0.2], add=[3.0], ratios=[0.9], trials=300, seed=1, horizon=104,
         growth=1.0, weeks=[10]),  # mostly never finishes: None percentiles
]
BYDATE = [
    dict(initial=15.0, done=[1.0, 2.0, 3.0, 5.0], add=[0.0, 0.5, 1.0], ratios=[1.0, 0.6], weeks=5,
         trials=2000, seed=20261124, growth=1.0, sizes=[1.0, 2.0, 3.0, 1.0, 5.0, 3.0], cut=3),
    dict(initial=0.0, done=[2.0], add=[], ratios=[], weeks=3, trials=500, seed=3, growth=2.0,
         sizes=[1.0, 1.0, 8.0], cut=0),
    dict(initial=10.0, done=[0.0, 1.0, 4.0], add=[2.0, 0.0], ratios=[0.25, 0.0, 1.5], weeks=4,
         trials=1000, seed=99, growth=0.7, sizes=[3.0, 3.0, 4.0], cut=2),
]


def _project():
    done = [{"id": f"d{w}-{n}", "created_week": -11, "done_week": w} for w in range(-10, 0) for n in range(1 + w % 2)]
    grown = [{"id": f"g{w}", "created_week": w, "sort": 50.0 - w} for w in range(-9, 0, 3)]
    open_ = [{"id": f"o{n}", "created_week": -11, "sort": float(n), "milestone": "m1" if n in (0, 2) else None}
             for n in range(9)]
    return {"id": "p1", "name": "Alpha", "status": "started", "issues": done + grown + open_,
            "milestones": [{"id": "m1", "name": "MVP", "target": TODAY + timedelta(weeks=4)}]}


def _run(cases: dict, tmp_path) -> dict:
    (tmp_path / "cases.json").write_text(json.dumps(cases))
    (tmp_path / "harness.js").write_text(HARNESS)
    r = subprocess.run(["node", str(tmp_path / "harness.js"), str(WHATIF), str(tmp_path / "cases.json")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _check_project(p, want):
    assert p["ratios"] == want.inputs["ratios"]
    _close(p["chance"], want.chance)
    _close(p["mvp"], want.mvp.chance)
    assert p["finish"] == [d.isoformat() if d else None for d in want.finish]
    # The page's ranked chances: MVP-only prefix from the MVP run, the rest from the project run.
    for got, row in zip(p["items"], unified_ranked(want), strict=True):
        _close(got, row["chance"])


def _close(a, b):
    assert a is None and b is None or abs(a - b) <= TOL and abs(a - b) <= SPEC_TOL, (a, b)


def test_whatif_js_matches_python(tmp_path):
    ctx, store = plan_ctx([_project()], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date")
    cfg = PlanningConfig(projects=[tp])
    base = forecast_project(ctx, store, cfg, tp, [], [])
    params = ctx.catalogue.params
    week_days, typical = capacity_weeks(ctx, TODAY, params.plan_horizon_weeks, [], [])
    target = TODAY + timedelta(weeks=7)
    sprint = plan_sprint(ctx, store, [], [])

    # Partial final weeks (Ruling Q14): targets 1-6 days into a week, one with a holiday in it.
    holiday = TODAY + timedelta(weeks=2, days=1)
    hol_days, hol_typical = capacity_weeks(ctx, TODAY, params.plan_horizon_weeks, [holiday], [])
    hol_base = forecast_project(ctx, store, cfg, tp, [holiday], [])
    partial = [(TODAY + timedelta(days=3), [], 0.0, 1.0), (TODAY + timedelta(weeks=2, days=2), [holiday], 1.5, 1.0),
               (TODAY + timedelta(weeks=4, days=4), [], 0.0, 0.0)]
    partial_cases = [
        {"inputs": _page_inputs(hol_base if hols else base, hol_days if hols else week_days,
                                hol_typical if hols else typical, 0.85, 0.40, hols),
         "ctl": {"target": t.isoformat(), "outDays": out_days, "growth": g}}
        for t, hols, out_days, g in partial]

    out = _run({"scope": SCOPE, "bydate": BYDATE,
                "project": {"inputs": _page_inputs(base, week_days, typical, 0.85, 0.40),
                            "ctl": {"target": target.isoformat(), "outDays": 3.0, "growth": 0.5}},
                "sprint": {"inputs": sprint.inputs, "out_days": 2.0}, "partial": partial_cases}, tmp_path)

    assert out["floats"] == [0.6270739405881613, 0.002735721180215478, 0.5274470399599522]

    for c, js in zip(SCOPE, out["scope"]):
        sim = simulate_scope(c["remaining"], c["done"], c["add"], c["ratios"], c["trials"], c["seed"],
                             c["horizon"], c["growth"])
        for k, got in zip(c["weeks"], js["chances"]):
            _close(got, chance_within(sim, k))
        assert tuple(js["pct"]) == finish_percentiles(sim)
        _close(js["added_mean"], sim.added_mean)
    assert out["scope"][2]["pct"][2] is None  # the case that mostly never finishes

    for c, js in zip(BYDATE, out["bydate"]):
        sim = simulate_by_date(c["initial"], c["done"], c["add"], c["ratios"], c["weeks"], c["trials"],
                               c["seed"], c["growth"])
        for got, want in zip(js["items"], item_chances(sim, c["sizes"]), strict=True):
            _close(got, want)
        _close(js["cut"], cut_chance(sim, c["sizes"], c["cut"]))
        for got, want in zip(js["amounts"], amount_percentiles(sim)):
            _close(got, want)

    # The page's what-if equals the server forecast run with the same overrides.
    want = forecast_project(ctx, store, cfg, tp, [], [], growth_mult=0.5, extra_out_days=3.0, target_override=target)
    _check_project(out["project"], want)
    for (t, hols, out_days, g), js in zip(partial, out["partial"], strict=True):
        want = forecast_project(ctx, store, cfg, tp, hols, [], growth_mult=g, extra_out_days=out_days,
                                target_override=t)
        assert want.inputs["final_fraction"] < 1.0  # each case really has a partial final week
        _check_project(js, want)
    assert out["project_ms"] < 5000  # generous; a recompute is far below a second in practice

    want_sprint = plan_sprint(ctx, store, [], [], extra_out_days=2.0)
    _close(out["sprint"]["low"], want_sprint.low)
    _close(out["sprint"]["high"], want_sprint.high)
    assert out["sprint"]["status"] == want_sprint.status


EDGE_HARNESS = """
const w = require(process.argv[2]);
const c = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
const far = w.projectWhatIf(c.project, {target: c.far, outDays: 2.0, growth: 1.0});
const none = w.projectWhatIf(c.project, {target: null, outDays: 2.0, growth: 1.0});
const nan = (o) => JSON.stringify(o, (k, v) => (typeof v === "number" && isNaN(v)) ? "NaN!" : v).includes("NaN!");
console.log(JSON.stringify({
  nan: nan(far) || nan(none),
  far: {beyond: far.beyondHorizon, chance: far.chance, mvp: far.mvpChance, items: far.items,
        ratios: far.ratios, finish: far.finish},
  none: {finish: none.finish},
  sprint: w.sprintWhatIf(c.sprint, 1.0)}));
"""


def test_whatif_target_beyond_horizon_and_current_sprint(tmp_path):
    from em.model import Cycle
    from fixtures.synth import TEAM_ID, TZ
    from zoneinfo import ZoneInfo
    import dataclasses

    ctx, store = plan_ctx([_project()], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date")
    cfg = PlanningConfig(projects=[tp])
    base = forecast_project(ctx, store, cfg, tp, [], [])
    params = ctx.catalogue.params
    week_days, typical = capacity_weeks(ctx, TODAY, params.plan_horizon_weeks, [], [])
    # Only the current cycle (16 to 30 Nov): the sprint is today to the end, a partial week.
    cur = Cycle(id="cyc-cur", team_id=TEAM_ID, number=13,
                starts_at=datetime(2026, 11, 16, tzinfo=ZoneInfo(TZ)).astimezone(UTC),
                ends_at=datetime(2026, 11, 30, tzinfo=ZoneInfo(TZ)).astimezone(UTC))
    cctx = dataclasses.replace(ctx, cycles=[cur])
    sprint = plan_sprint(cctx, store, [], [])
    assert sprint.days_left == 6 and sprint.inputs["final_fraction"] < 1.0
    far = TODAY + timedelta(weeks=params.plan_horizon_weeks + 10)

    (tmp_path / "c.json").write_text(json.dumps({
        "project": _page_inputs(base, week_days, typical, 0.85, 0.40), "far": far.isoformat(),
        "sprint": sprint.inputs}))
    (tmp_path / "h.js").write_text(EDGE_HARNESS)
    r = subprocess.run(["node", str(tmp_path / "h.js"), str(WHATIF), str(tmp_path / "c.json")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["nan"] is False
    assert out["far"]["beyond"] is True
    assert out["far"]["chance"] is None and out["far"]["mvp"] is None and out["far"]["items"] == []
    assert out["far"]["finish"] == out["none"]["finish"]  # the finish range without a target

    want = plan_sprint(cctx, store, [], [], extra_out_days=1.0)
    _close(out["sprint"]["low"], want.low)
    _close(out["sprint"]["high"], want.high)
    assert out["sprint"]["status"] == want.status


def test_sprint_whatif_with_no_history_matches_python(tmp_path):
    """Sweep I2 / Ruling S10: with no history the JS sprint reads "no history yet", as Python does."""
    from em.store.jsonl import JsonlStore
    from fixtures.synth import synth_ctx
    ctx = synth_ctx()
    ctx.series_start = dict.fromkeys(("flow", "estimation", "velocity", "engineers", "forecast"), None)
    plan = plan_sprint(ctx, JsonlStore(tmp_path / "s"), [], [], extra_out_days=1.0)
    (tmp_path / "c.json").write_text(json.dumps(plan.inputs))
    (tmp_path / "h.js").write_text(
        'const w = require(process.argv[2]);'
        'const c = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));'
        'console.log(JSON.stringify(w.sprintWhatIf(c, 1.0)));')
    r = subprocess.run(["node", str(tmp_path / "h.js"), str(WHATIF), str(tmp_path / "c.json")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"low": plan.low, "high": plan.high, "status": plan.status}


def _hist(finish_weeks, target):
    script = (f"const w = require({json.dumps(str(WHATIF))});"
              f"process.stdout.write(w.histogram({{finishWeeks: {json.dumps(finish_weeks)}}}, '2026-11-30', "
              f"{json.dumps(target)}));")
    return subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True).stdout


def test_histogram_when_no_trial_finishes_says_so():
    out = _hist([None, None, None], "2026-12-28")
    assert "<svg" not in out and "No trial finishes within 2 years" in out


def test_histogram_bins_and_caption_are_honest():
    out = _hist([1, 2, 2, None], "2027-06-01")  # the target lies past the last finish week: no line
    assert out.count('class="bar"') == 2 and out.count('class="beyond"') == 1
    assert "line: target" not in out and "2026-12-07 to 2026-12-14" in out
    assert "line: target" in _hist([1, 2, 3, None], "2026-12-14")


def test_mvp_prefix_takes_the_mvp_run():
    ctx, store = plan_ctx([_project()], NOW)
    tp = TrackedProject(linear_project_id="p1", kind="fixed_date")
    fc = forecast_project(ctx, store, PlanningConfig(projects=[tp]), tp, [], [])
    k = mvp_prefix(fc.issues)
    assert k >= 1 and fc.mvp.ranked
    rows = unified_ranked(fc)
    for i in range(k):  # the MVP-only prefix: the MVP's own run (Ruling Q16)
        assert rows[i]["chance"] == fc.mvp.ranked[i][1] and rows[i]["band"] == fc.mvp.ranked[i][2]
    for i in range(k, len(rows)):  # below the first non-MVP issue: the project's run
        assert rows[i]["chance"] == fc.ranked[i][1]


def _node(expr):
    script = f"const w = require({json.dumps(str(WHATIF))}); process.stdout.write(JSON.stringify({expr}));"
    return json.loads(subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True).stdout)


def test_whatif_state_round_trips_through_the_url():
    h = _node('w.formatHash({"wi-0": {t: "2027-01-11", o: 2, g: 1.5, v: "date", c: 4}, "wi-sprint": {o: 3}, "wi-1": {}})')
    assert h == "wi-0=c:4,g:1.5,o:2,t:2027-01-11,v:date&wi-sprint=o:3"  # empty panels leave no trace
    assert _node(f"w.parseHash({json.dumps('#' + h)})") == {
        "wi-0": {"c": "4", "g": "1.5", "o": "2", "t": "2027-01-11", "v": "date"}, "wi-sprint": {"o": "3"}}


def test_hand_edited_url_values_are_ignored_not_thrown():
    assert _node('[w.hashDays("3"), w.hashDays("x"), w.hashDays("-1"), w.hashDays("2.5"), w.hashDays("999")]') == [
        3, None, None, None, None]
    assert _node('[w.hashDate("2027-01-04", "2027-06-01"), w.hashDate("2027-1-4"), w.hashDate("2028-01-01", "2027-06-01")]') == [
        "2027-01-04", None, None]
    assert _node('[w.hashGrowth("none"), w.hashGrowth("0"), w.hashGrowth("1.5"), w.hashGrowth("-4"), w.hashGrowth("x")]') == [
        "none", 0, 1.5, None, None]
    assert _node('w.parseHash("#garbage&=x&wi-0")') == {}


def test_round_display_matches_python():
    from em.render import round_display
    cases = [(23.0233, "items"), (29.3023, "points"), (2.3456, "weeks"), (9.8765, "weeks"), (1234.5, "days"), (2.3, "weeks")]
    got = _node("[" + ",".join(f"w.roundDisplay({x}, {json.dumps(u)})" for x, u in cases) + "]")
    assert got == [round_display(x, u) for x, u in cases]


def test_finish_line_collapses_when_every_trial_is_beyond_two_years():
    from em.plan.page import FINISH_ALL_BEYOND
    script = (f"const w = require({json.dumps(str(WHATIF))});"
              "console.log(JSON.stringify([w.finishAllBeyond([null,null,null]), w.finishAllBeyond([3,null,null]),"
              "w.finishAllBeyond([3,5,9]), w.FINISH_ALL_BEYOND, w.isoEcho('2027-01-11'), w.isoEcho('')]))")
    out = json.loads(subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True).stdout)
    assert out == [True, False, False, FINISH_ALL_BEYOND, "ISO 2027-01-11", "no date"]
