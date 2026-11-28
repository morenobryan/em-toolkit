import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from em.health.page import STALE_SCRIPT
from em.model import Issue
from em.plan.config import PlanningConfig, TrackedProject, save_planning, writable_planning_path
from em.plan.page import build_planning_model, render_planning_html, render_planning_json
from em.plan.timeoff import add_time_off
from em.plan.track import PlanSnapshot
from em.runlog import RunRecord, append_run
from em.sources import SyncResult
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx
from fixtures.synth import VETERANS, synth_config

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
EXPECTED = ROOT / "tests" / "fixtures" / "plan" / "expected.html"
runner = CliRunner()
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)  # a Tuesday
TODAY = date(2026, 11, 24)
NOTE = "dentist appointment"


def _alpha(title_of=lambda n: f"Ticket o{n}"):
    """Fixed date: an MVP milestone (3 of 8 open issues) due in 3 weeks."""
    done = [{"id": f"d{w}-{n}", "created_week": -11, "done_week": w} for w in range(-10, 0) for n in range(2)]
    open_ = [{"id": f"o{n}", "key": f"EXA-{10 + n}", "title": title_of(n), "created_week": -11,
              "sort": float(n), "milestone": "m1" if n in (0, 1, 3) else None} for n in range(8)]
    return {"id": "p1", "name": "Alpha", "status": "started", "issues": done + open_,
            "milestones": [{"id": "m1", "name": "MVP", "target": TODAY + timedelta(weeks=3)}]}


def _beta():
    """Fixed scope with scope growth: 1-2 done and 1 added most weeks, target in 6 weeks."""
    done = [{"id": f"bd{w}-{n}", "created_week": -11, "done_week": w} for w in range(-10, 0)
            for n in range(1 + (w % 2))]
    grown = [{"id": f"bg{w}", "key": f"EXA-{60 - w}", "title": f"Found in week {w}", "created_week": w,
              "sort": 100.0 - w} for w in range(-9, 0, 2)]
    open_ = [{"id": f"bo{n}", "key": f"EXA-{30 + n}", "title": f"Beta work {n}", "created_week": -11,
              "sort": float(n)} for n in range(6)]
    return {"id": "p2", "name": "Beta & <Co>", "status": "started", "target": TODAY + timedelta(weeks=6),
            "issues": done + grown + open_}


def _snap(day, mvp_chance, chance, pid="p1", kind="fixed_date"):
    return PlanSnapshot(
        id=f"EXA:{pid}:{day.isoformat()}", team="EXA", project_id=pid, name="Alpha", kind=kind, day=day,
        target=TODAY + timedelta(weeks=3), unit="items", chance=chance, mvp_chance=mvp_chance,
        p50=TODAY + timedelta(weeks=4), p85=TODAY + timedelta(weeks=5), p95=TODAY + timedelta(weeks=6),
        remaining=10.0, mvp_remaining=3.0, added_4w=0.0, done_4w=8.0, basis_done="own",
        basis_growth="own", mvp_basis_growth="own", bands={"will": 3, "coin": 2, "wont": 3})


def _data(tmp_path, alpha=None):
    data = tmp_path / "data"
    plan_ctx([alpha or _alpha(), _beta()], NOW, store_root=data)
    store = JsonlStore(data)
    store.upsert([i.model_copy(update={"assignee_id": "lin-ada"}) for i in store.load(Issue)])
    (data / "config" / "teams").mkdir(parents=True)
    team = synth_config().model_copy(update={"people": [p for p in synth_config().people if p.id in VETERANS]})
    save_team(team, data / "config" / "teams" / "exa.yaml")
    save_planning(PlanningConfig(projects=[
        TrackedProject(linear_project_id="p1", kind="fixed_date"),
        TrackedProject(linear_project_id="p2", kind="fixed_scope")]), writable_planning_path(data))
    add_time_off(store, team, "bo", TODAY + timedelta(days=7), TODAY + timedelta(days=9), False, NOW, NOTE)
    # A trend with gaps: older snapshots for Alpha only; today's come from `em plan snapshot`.
    store.upsert([_snap(TODAY - timedelta(days=d), 0.5 + d / 100, 0.3) for d in (27, 20, 19, 18, 10, 3, 1)])
    t = NOW - timedelta(hours=1)
    append_run(store, RunRecord("r0", t, t, "ok", {"linear": SyncResult("linear", True),
                                                  "github": SyncResult("github", True)}, 0, []))
    r = runner.invoke(app, ["plan", "snapshot", *_base(data)])
    assert r.exit_code == 0, r.output
    return data, team


def _base(data):
    return ["--config", str(CONFIG), "--data", str(data), "--now", NOW.isoformat()]


def _build(tmp_path, alpha=None):
    data, team = _data(tmp_path, alpha)
    model = build_planning_model(JsonlStore(data), CONFIG, data, team, NOW)
    return model, render_planning_html(model)


def _data_block(page: str) -> str:
    m = re.search(r'<script type="application/json" id="plan-data">(.*?)</script>', page, re.S)
    assert m
    return m.group(1)


def test_page_snapshot(tmp_path):
    data, _ = _data(tmp_path)
    out = tmp_path / "site" / "planning.html"
    r = runner.invoke(app, ["plan", "build", "--out", str(out), *_base(data)])
    assert r.exit_code == 0, r.output
    assert out.read_text(encoding="utf-8") == EXPECTED.read_text(encoding="utf-8")


def test_page_self_contained(tmp_path):
    _, page = _build(tmp_path)
    assert page.startswith("<!doctype html>") and "<title>Team planning</title>" in page
    assert "<script src" not in page and "http://" not in page and "https://" not in page
    assert page.count("<script") == 2
    assert page.count("<script>") == 1 and page.count('<script type="application/json" id="plan-data">') == 1
    assert STALE_SCRIPT.removeprefix("<script>").removesuffix("</script>") in page
    assert 'id="stale-check"' in page  # fresh data: the client-side banner waits for stale_after
    assert "module.exports" in page and "function simulateScope" in page


def test_page_escapes_titles(tmp_path):
    evil = "<img onerror=x></script><!--"
    model, page = _build(tmp_path, _alpha(lambda n: evil if n == 2 else f"Ticket o{n}"))
    assert "&lt;img onerror=x&gt;&lt;/script&gt;&lt;!--" in page
    block = _data_block(page)
    assert "<img" not in page.replace(block, "")  # raw only inside the JSON data block
    assert "</script" not in block and "<!--" not in block and "<img onerror=x><\\/script>" in block
    data = json.loads(block)
    assert evil in [i["title"] for i in data["projects"][0]["issues"]]
    assert "Beta &amp; &lt;Co&gt;" in page


def test_page_no_names_or_assignees(tmp_path):
    data, _ = _data(tmp_path)
    model = build_planning_model(JsonlStore(data), CONFIG, data, synth_config(), NOW)
    texts = [render_planning_html(model), render_planning_json(model)]
    r = runner.invoke(app, ["plan", "build", "--json", *_base(data)])
    assert r.exit_code == 0, r.output
    texts.append(r.output)
    for text in texts:
        for p in synth_config().people:
            for planted in (p.name, p.email, p.github, p.linear_id, f'"{p.id}"'):
                assert planted not in text, planted
        assert NOTE not in text and "assignee" not in text.lower()
    out = json.loads(r.output)
    assert out["sprint"]["capacity"]["sources"] == {"manual": 1}  # counts only
    assert out["sprint"]["capacity"]["people_out"] == 1


def test_page_shows_ticket_keys_and_titles(tmp_path):
    model, page = _build(tmp_path)
    for key, title in (("EXA-10", "Ticket o0"), ("EXA-17", "Ticket o7"), ("EXA-30", "Beta work 0")):
        assert f'<span class="key">{key}</span> {title}' in page
    assert page.count('<span class="mvp">MVP</span>') == 3


def test_model_contents(tmp_path):
    model, page = _build(tmp_path)
    alpha, beta = model.projects
    assert (alpha["kind"], alpha["status"]) == ("fixed_date", "on_track")
    assert alpha["tracked_chance"] == alpha["mvp"]["chance"]
    assert len(alpha["trend"]) == 28 and alpha["trend"][-1] == alpha["mvp"]["chance"]
    assert alpha["trend"][0] == 0.77 and alpha["trend"][1] is None and alpha["trend"][-2] == 0.51
    assert beta["trend"][:-1] == [None] * 27 and beta["trend"][-1] == beta["chance"]
    for p in model.projects:
        i = p["inputs"]
        assert set(i) >= {"remaining", "done_samples", "add_samples", "ratios", "weeks_to_target", "sizes",
                          "mvp_flags", "seed", "trials", "horizon", "today", "week_days", "typical", "mvp"}
        assert i["trials"] == 10000 and len(i["week_days"]) == 104
        # The page rebuilds the server's ratios from the week person-days exactly.
        n = i["weeks_to_target"]
        assert [1.0 if i["typical"] == 0 else max(0.0, d - 0.0 / n) / i["typical"]
                for d in i["week_days"][:n]] == i["ratios"]
    assert alpha["inputs"]["mvp"]["remaining"] == 3.0 and beta["inputs"]["mvp"] is None
    s = model.sprint
    assert set(s["inputs"]) >= {"done_samples", "ratios", "weeks", "sizes", "seed", "trials", "week_days", "typical"}
    # The table, the what-if views and their opening view.
    assert 'data-project="0" data-view="date"' in page and 'data-project="1" data-view="scope"' in page
    assert 'aria-label="Last 28 days"' in page and 'data-mode="mvp"' in page and 'data-mode="will"' in page
    assert json.loads(render_planning_json(model))["projects"][0]["name"] == "Alpha"
    j = render_planning_json(model)
    assert j == json.dumps(json.loads(j), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def test_cli_build_json_writes_no_file(tmp_path):
    data, _ = _data(tmp_path)
    out = tmp_path / "planning.html"
    r = runner.invoke(app, ["plan", "build", "--json", "--out", str(out), *_base(data)])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["team"] == "Example Synthetic Team" and not out.exists()
    r = runner.invoke(app, ["plan", "build", *_base(data)])
    assert r.exit_code != 0 and "--out" in r.output


def test_page_shows_calendar_coverage_count_only(tmp_path):
    # Ruling Q17: the sprint card says how many calendars could not be read; never who.
    from em.plan.timeoff import TimeOffEntry, import_time_off

    data, team = _data(tmp_path)
    store = JsonlStore(data)
    import_time_off(store, team, [TimeOffEntry(person="ada", start=TODAY, end=TODAY)], "calendar",
                    (TODAY, TODAY + timedelta(days=120)), NOW, people=["ada", "bo"])
    model = build_planning_model(store, CONFIG, data, team, NOW)
    page = render_planning_html(model)
    assert model.sprint["calendars_not_read"] == 2  # cy and di (veterans only)
    assert "calendar not readable for 2 members" in page
    for p in synth_config().people:
        assert p.name not in page
    assert '"ada"' not in _data_block(page) and '"bo"' not in _data_block(page)


def test_page_shows_unit_reason_and_backtest(tmp_path):
    # The unit and why, on the sprint card and in each project what-if; the latest planning
    # backtest per segment as a short line.
    data, team = _data(tmp_path)
    store = JsonlStore(data)
    model = build_planning_model(store, CONFIG, data, team, NOW)
    page = render_planning_html(model)
    assert page.count("Unit: items (items: not enough backtests)") == 1 + len(model.projects)
    assert "Planning backtest: no completed projects to check yet." in page

    part = "snapshots/metrics/2026-11.jsonl"
    rows = store.read_partition(part)
    for seg, value, start in (("growth", 0.5, "2026-11-09T00:00:00+00:00"), ("no_growth", 0.1, "2026-11-09T00:00:00+00:00"),
                              ("growth", 0.875, "2026-11-16T00:00:00+00:00"),
                              ("no_growth", 0.25, "2026-11-16T00:00:00+00:00")):
        rows[f"bt-{seg}-{start}"] = {"id": f"bt-{seg}-{start}", "metric_id": "plan.backtest_calibration", "team": "EXA", "scope": "team",
                                     "segment": seg, "period_kind": "window", "period_start": start,
                                     "value": value, "n": 8, "extras": {"unit": "items", "projects": 2}}
    store.write_partition(part, rows)
    page = render_planning_html(build_planning_model(store, CONFIG, data, team, NOW))
    assert ("Planning backtest (items, 2 completed projects, 8 windows): the P85 finish held in 88% "
            "with scope growth modelled, 25% without.") in page


def test_page_shows_backtests_for_both_units(tmp_path):
    # Ruling Q18: segments are unit-qualified ("items:growth"), so both units' latest rows show.
    data, team = _data(tmp_path)
    store = JsonlStore(data)
    part = "snapshots/metrics/2026-11.jsonl"
    rows = store.read_partition(part)
    start = "2026-11-16T00:00:00+00:00"
    for unit, g, ng in (("items", 0.875, 0.25), ("points", 0.75, 0.5)):
        for seg, value in (("growth", g), ("no_growth", ng)):
            rid = f"bt-{unit}-{seg}"
            rows[rid] = {"id": rid, "metric_id": "plan.backtest_calibration", "team": "EXA", "scope": "team",
                         "segment": f"{unit}:{seg}", "period_kind": "window", "period_start": start,
                         "value": value, "n": 8, "extras": {"unit": unit, "projects": 2}}
    store.write_partition(part, rows)
    page = render_planning_html(build_planning_model(store, CONFIG, data, team, NOW))
    assert ("Planning backtest (items, 2 completed projects, 8 windows): the P85 finish held in 88% "
            "with scope growth modelled, 25% without.") in page
    assert ("Planning backtest (points, 2 completed projects, 8 windows): the P85 finish held in 75% "
            "with scope growth modelled, 50% without.") in page
