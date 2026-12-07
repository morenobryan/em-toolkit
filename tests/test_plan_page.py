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
from dataclasses import replace

from em.plan.history import ProjectSeries
from em.plan.page import build_planning_model, burnup, render_planning_html, render_planning_json
from em.plan.timeoff import add_time_off
from em.plan.track import PlanSnapshot
from em.render import FONT_LINK
from em.runlog import RunRecord, append_run
from em.sources import SyncResult
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx
from fixtures.planworld import NOTE, NOW, TODAY, _alpha, _beta, _snap
from fixtures.synth import VETERANS, synth_config

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
EXPECTED = ROOT / "tests" / "fixtures" / "plan" / "expected.html"
runner = CliRunner()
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
    assert page.startswith("<!doctype html>") and "<title>Example Synthetic Team · Planning</title>" in page
    assert page.count(FONT_LINK) == 1
    rest = page.replace(FONT_LINK, "")
    assert "<script src" not in rest and "http://" not in rest and "https://" not in rest and "<link" not in rest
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
        assert f'<span class="key">{key}</span> <span class="ttl">{title}</span>' in page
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
    assert 'aria-label="Alpha: tracked chance over the last 28 days"' in page and 'data-mode="mvp"' in page and 'data-mode="will"' in page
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
    reason = "not enough finished projects to compare items and points yet"
    assert page.count(f"Counted in items: {reason}") == len(model.projects)
    assert page.count(f"The sprint is counted in items: {reason}") == 1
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
    assert ("How well this forecast has done before (items): checked at 8 moments across 2 finished projects, "
            "the “almost certainly by” date held 88% of the time with scope growth modelled, 25% without. "
            "Few finished projects so far: treat this as a rough check.") in page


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
    assert ("How well this forecast has done before (items): checked at 8 moments across 2 finished projects, "
            "the “almost certainly by” date held 88% of the time with scope growth modelled, 25% without.") in page
    assert ("How well this forecast has done before (points): checked at 8 moments across 2 finished projects, "
            "the “almost certainly by” date held 75% of the time with scope growth modelled, 50% without.") in page


def test_page_sprint_with_no_history_reads_no_history_yet(tmp_path):
    """Sweep I2 / Ruling S10: the sprint card says "no history yet" instead of a range."""
    model, _ = _build(tmp_path)
    model.sprint.update(low=None, high=None, status="no_history", note="no history yet")
    page = render_planning_html(model)
    card = page[page.index('id="sprint"'):]
    card = card[:card.index("</section>")]
    assert "No history yet" in card and "no history yet" in card and "Commit None" not in card


def test_burnup_scope_reconstructs_from_remaining():
    s = ProjectSeries(weeks=["2026-W40", "2026-W41", "2026-W42"], done=[1.0, 2.0, 0.0], added=[0.0, 1.0, 2.0])
    desc = ProjectSeries(weeks=["a", "b"], done=[1.0, 0.0], added=[0.0, 5.0])
    assert burnup(desc, 1.0)["scope"] == [0.0, 2.0] and min(burnup(desc, -9.0)["done"]) >= 0
    assert burnup(s, 4.0) == {"weeks": s.weeks, "done": [1.0, 3.0, 3.0], "scope": [4.0, 5.0, 7.0]}
    assert burnup(ProjectSeries(weeks=[], done=[], added=[]), 3.0) == {"weeks": [], "done": [], "scope": []}


def test_project_sections_have_charts(tmp_path):
    model, page = _build(tmp_path)
    assert page.count('<section class="project') == len(model.projects) == 2
    assert page.count('<svg class="chart fbar"') == 2 and page.count('<svg class="chart burnup"') == 2
    assert 'aria-label="Alpha: tracked chance over the last 28 days"' in page
    assert 'id="pj-0">' in page and "Alpha</h2>" in page and "<summary>What-if: Alpha</summary>" in page and "●" not in page


def test_burnups_never_reach_json_or_the_data_block(tmp_path):
    model, page = _build(tmp_path)
    assert len(model.burnups) == 2 and "burnups" not in render_planning_json(model)
    assert set(json.loads(_data_block(page))) == {"sprint", "projects"}


def test_chart_labels_escape_project_names(tmp_path):
    _, page = _build(tmp_path)
    assert 'aria-label="Beta &amp; &lt;Co&gt;: burn-up over' in page
    assert "<Co>" not in page.replace(_data_block(page), "")


def test_project_without_forecast_has_no_bar(tmp_path):
    model, _ = _build(tmp_path)
    p = {**model.projects[1], "inputs": {}, "notes": ["No forecast"]}
    html = render_planning_html(replace(model, projects=[p], burnups=(model.burnups[1],)))
    assert '<svg class="chart fbar"' not in html and '<section class="project' in html


def test_whatif_hooks_survive(tmp_path):
    _, page = _build(tmp_path)
    for hook in ('<details class="whatif" id="wi-0" data-project="0"', 'id="wi-sprint"', 'data-out="-1"',
                 'data-o="out"', 'data-o="range"', 'data-o="status"', 'data-o="chance"', 'data-o="target"',
                 'data-o="p50"', 'data-o="p85"', 'data-o="p95"', 'data-o="cut"', 'data-o="hist"',
                 'class="wi" hidden', 'class="wi wi-scope" hidden', 'class="wi wi-cut" hidden', "data-reset",
                 '<input type="date"', "<select>", '<input type="number"', '<ol class="ranked">',
                 '<li class="cut" role="presentation"><div class="cut-handle" role="slider"', 'class="cut-label"', 'class="pc"', 'class="band"'):
        assert hook in page, hook


def test_every_status_mark_sits_beside_its_word(tmp_path):
    _, page = _build(tmp_path)
    body = page.split("<main>", 1)[1].split("</main>", 1)[0]
    marks = body.count('<svg class="mark"')
    assert marks >= 2
    found = re.findall(r'<span class="st (?:red|yellow|green|grey)"><svg class="mark".*?</svg> [a-zA-Z ]+</span>', body)
    assert len(found) == marks


def test_project_section_layout_and_caption(tmp_path):
    _, page = _build(tmp_path)
    assert page.count('<div class="pj-text">') == 2 and page.count('<div class="pj-charts">') == 2
    assert page.count("Scope reconstructed from work remaining now and scope added each week · last ") == 2
    assert " closed weeks since 20" in page


def _late_page(model, kind, i=0):
    today = date.fromisoformat(model.projects[i]["today"])
    p = {**model.projects[i], "kind": kind, "target": today.isoformat(),
         "finish": {"p50": (today + timedelta(days=10)).isoformat(), "p85": (today + timedelta(days=40)).isoformat(),
                    "p95": None}}
    html = render_planning_html(replace(model, projects=[p], burnups=(model.burnups[i],)))
    return html[html.index('<svg class="chart fbar"'):html.index("</svg>", html.index('<svg class="chart fbar"'))], html


def test_fixed_date_bar_draws_the_mvp_range_and_full_scope_lighter(tmp_path):
    model, _ = _build(tmp_path)
    svg, html = _late_page(model, "fixed_scope")
    assert 'class="finish late"' in svg and "MVP" not in svg and "full scope" not in svg
    svg, html = _late_page(model, "fixed_date")
    p = model.projects[0]
    assert p["mvp"]["found"] and p["mvp"]["finish"]["p50"]
    assert "MVP likely" in svg and "full scope: " in svg
    assert 'class="finish full"' in svg or 'class="finish-tick full"' in svg
    assert "MVP finish 50% by" in svg and "full scope 50% by" in svg
    note = re.search(r'<p class="scope-note">(MVP: .*?)</p>', html).group(1)
    assert note.startswith(f"MVP: {p['tracked_chance']:.0%} by the target · full scope: ")
    assert "likely" in note or "beyond 2 years" in note


def test_fixed_date_without_an_mvp_milestone_says_the_bar_is_all_scope(tmp_path):
    model, _ = _build(tmp_path)
    today = date.fromisoformat(model.projects[0]["today"])
    p = {**model.projects[0], "mvp": {**model.projects[0]["mvp"], "found": False, "finish": None},
         "target": today.isoformat(),
         "finish": {"p50": (today + timedelta(days=10)).isoformat(), "p85": (today + timedelta(days=40)).isoformat(),
                    "p95": None}}
    html = render_planning_html(replace(model, projects=[p], burnups=(model.burnups[0],)))
    svg = html[html.index('<svg class="chart fbar"'):html.index("</svg>", html.index('<svg class="chart fbar"'))]
    assert "finish late" not in svg and 'class="finish"' in svg and "all scope" in svg
    assert ('<p class="scope-note">Full scope likely lands after the target; the headline chance is for the MVP only</p>'
            in html)


def test_mvp_finish_is_the_forecasts_own_simulation(tmp_path):
    # No new maths: the MVP finish is the same run as the MVP chance, so the chance within the weeks
    # to the target agrees with the model's MVP chance.
    from em.plan.sim import chance_within, simulate_scope
    model, _ = _build(tmp_path)
    p = model.projects[0]
    i = p["inputs"]
    sim = simulate_scope(p["mvp"]["remaining"], i["done_samples"], i["mvp"]["add_samples"], i["ratios"], i["trials"], i["seed"], i["horizon"])
    assert chance_within(sim, i["weeks_to_target"]) == p["mvp"]["chance"]
    f = p["mvp"]["finish"]
    assert f["p50"] <= f["p85"] and (f["p95"] is None or f["p85"] <= f["p95"])


def test_sprint_headline_and_whatif_range_round_alike(tmp_path):
    model, _ = _build(tmp_path)
    model.sprint.update(low=23.0233, high=29.3023, unit="items", status="comfortable")
    card = render_planning_html(model)
    card = card[card.index('id="sprint"'):]
    assert "Commit 23 to 29 items" in card
    assert "85% likely to finish 23, 50% likely to finish 29" in card
    assert '<b data-o="range">23 to 29</b>' in card
    model.sprint.update(low=2.3456, high=9.8765, unit="weeks")
    card = render_planning_html(model)
    assert "Commit 2.35 to 9.88 weeks" in card


def test_whatif_results_are_live_and_the_cut_speaks_its_value(tmp_path):
    _, page = _build(tmp_path)
    assert page.count('aria-live="polite"') >= 4 and '<p class="banner" role="alert"' not in page
    m = re.search(r'<div class="cut-handle"[^>]*aria-valuetext="([^"]+)"', page)
    assert m and ", chance " in m.group(1) and 'aria-orientation="vertical"' in page
    assert "min-height:44px" in page and "min-height:36px" in page


def test_project_summary_chance_meaning_and_whatif_inside_project(tmp_path):
    model, page = _build(tmp_path)
    assert re.search(r'<small>2 projects · \d \w+ \w+', page)
    assert "Chance the MVP is done by the target" in page and "Chance all scope is done by the target" in page
    sec = page[page.index('<section class="project'):page.index("</section>", page.index('<section class="project'))]
    assert 'id="wi-0"' in sec and "data-reset-all" in sec and "<h2>What-if</h2>" not in page


def test_custom_growth_has_a_visible_error_tied_to_the_input(tmp_path):
    _, page = _build(tmp_path)
    assert 'aria-describedby="growth-err-0"' in page and 'id="growth-err-0" role="alert" hidden' in page


def test_off_track_projects_come_before_the_sprint_and_say_what_they_count(tmp_path):
    model, page = _build(tmp_path)
    if any(p["status"] in ("off_track", "at_risk") for p in model.projects):
        assert page.index('id="pj-0"') < page.index('id="sprint"')
    else:
        assert page.index('id="sprint"') < page.index('id="pj-0"')
    assert "Items with only MVP items above them use the MVP’s own scope growth, like the MVP chance" in page
    assert re.search(r'<span data-o="cut-what">Chance for the (MVP items|items above the cut)</span>', page)
    assert '<p class="meta">—</p>' not in page


def test_flat_trend_reads_as_a_sentence():
    from em.plan.page import _trend_block
    assert _trend_block({"trend": [0.0, 0.0, 0.01, 0.0]}) == (
        '<p class="meta trend-label">Steady at 0% over the last 4 weeks</p>')
    moved = _trend_block({"trend": [0.5, 0.6, 0.9, 1.0], "name": "P", "project_id": "p", "status": "on_track"})
    assert "4 weeks: 50% to 100%" in moved and "<svg" in moved


def test_sprint_without_candidates_offers_room_not_a_commitment(tmp_path):
    model, _ = _build(tmp_path)
    model.sprint.update(low=23.0, high=26.0, unit="items", status="no_candidates", candidates=[])
    card = render_planning_html(model)
    card = card[card.index('id="sprint"'):]
    assert "Room for 23 to 26 items" in card and "Commit 23 to 26" not in card.split("<details")[0]
    assert "add issues to it to see whether they fit" in card and "Pulled in:" not in card
    assert '<span data-o="verb">Room for</span>' in card


def test_flags_name_the_bar_not_the_headline():
    from em.plan.page import flag_text
    assert flag_text({"kind": "low_chance", "text": "Chance 0% is below 70%"}) == (
        "Below the 70% chance needed to count as on track")
    assert flag_text({"kind": "scope_outrunning", "text": "Scope grows"}) == "Scope grows"


def test_unit_reason_says_how_often_forecasts_came_true():
    from em.plan.page import _unit_line, sprint_unit_line
    line = _unit_line({"unit": "items", "unit_reason": "items: points not better calibrated (90% vs 87%)"})
    assert ("Counted in items: on past projects, forecasts in items came true 87% of the time and in story "
            "points 90%; items sat closer to the 85% aim") in line and " vs " not in line
    assert "less accurate" not in line
    assert "both sat equally close to the 85% aim" in _unit_line(
        {"unit": "items", "unit_reason": "items: points not better calibrated (87% vs 87%)"})
    assert "points sat only slightly closer to the 85% aim, not enough to switch" in _unit_line(
        {"unit": "items", "unit_reason": "items: points not better calibrated (84% vs 70%)"})
    assert ("Counted in points: on past projects, forecasts in story points came true 90% of the time and in "
            "items 70%; points sat closer to the 85% aim") in _unit_line(
        {"unit": "points", "unit_reason": "points: better calibrated (90% vs 70%)"})
    sprint = {"unit": "items", "unit_reason": "items: points not better calibrated (90% vs 87%)"}
    proj = {"inputs": {"x": 1}, "unit": "points", "unit_reason": "points: requested"}
    both = sprint_unit_line(sprint, [proj])
    assert "The sprint is counted in items: on past projects" in both
    assert "Projects use points, as set in the team config" in both
    assert "Projects use" not in sprint_unit_line(sprint, [{**proj, "unit": "items"}])
    assert sprint_unit_line(sprint, [])  # the full comparison sits in a details element, the line stays short
    assert '<p class="meta">Counted in items (more reliable than points here)</p>' in sprint_unit_line(sprint, [])
    assert "<details" in both and "How the unit was chosen" in both
    assert "Counted in items (set in the team config)" in _unit_line(
        {"unit": "items", "unit_reason": "items: requested"})
    assert "Counted in items: the team does not estimate" in _unit_line(
        {"unit": "items", "unit_reason": "items: the team does not estimate"})


def test_trend_sits_under_the_hero_chance_in_the_left_column(tmp_path):
    _, page = _build(tmp_path)
    left = page.split('<div class="pj-text">', 1)[1].split('<div class="pj-charts">', 1)[0]
    assert 'trend-label' in left
    assert 'trend-label' not in page.split('<div class="pj-charts">', 1)[1].split("</section>", 1)[0]


def test_whatif_radios_have_a_light_accent_in_dark_mode(tmp_path):
    _, page = _build(tmp_path)
    assert "@media (prefers-color-scheme:dark){details.whatif{accent-color:#c9a3c4}}" in page


def test_phone_burnup_labels_and_ranked_rows_and_reset_controls(tmp_path):
    _, page = _build(tmp_path)
    assert ".sheet svg.burnup .end-label{font-size:19px}" in page
    assert 'class="row-main"' in page and 'class="ttl"' in page and "grid-template-columns:minmax(0,1fr) auto" in page
    assert ".iso{font-size:.875rem;color:var(--muted)}" in page and "monospace;font-size:.875rem;color:var(--muted)" not in page
    # one reset in the date view and one beside the moved-cut note in the scope view
    assert page.count(">Reset cut line</button>") >= 2 and 'data-o="cut-moved"' in page


def test_burnup_carries_the_unit(tmp_path):
    model, page = _build(tmp_path)
    unit = model.projects[0]["unit"]
    assert re.search(rf">scope [\d.]+ {unit}<", page) and re.search(rf">done [\d.]+ {unit}<", page)
    assert f"Counted in {unit}. Scope reconstructed" in page


def test_sprint_action_line_is_body_text_and_capacity_is_meta(tmp_path):
    model, _ = _build(tmp_path)
    model.sprint.update(low=23.0, high=26.0, unit="items", status="no_candidates", candidates=[])
    card = render_planning_html(model)
    card = card[card.index('id="sprint"'):]
    assert '<p>Nothing is in cycle' in card and '<p class="meta">Capacity:' in card


def test_whatif_panels_say_the_address_keeps_them(tmp_path):
    from em.plan.page import LINK_NOTE
    _, page = _build(tmp_path)
    assert page.count(LINK_NOTE) == page.count('<details class="whatif')


def test_rail_has_one_entry_per_project_and_the_sprint(tmp_path):
    model, page = _build(tmp_path)
    nav = page[page.index('<nav class="rail"'):page.index("</nav>")]
    assert "Planning" in nav and 'class="verdict"' in nav and '<svg class="mark"' in nav
    for i, p in enumerate(model.projects):
        assert f'href="#pj-{i}"' in nav and f'id="pj-{i}"' in page
        assert f'{p["tracked_chance"]:.0%}' in nav and p["kind"].replace("_", " ") in nav
    assert 'href="#sprint"' in nav and 'id="sprint"' in page and "Next sprint" in nav
    assert len(re.findall(r"<li[ >]", nav)) == len(model.projects) + 1


def test_h1_is_the_verdict_sentence():
    from em.plan.page import _headline, _worst
    mk = lambda *st: [{"status": s} for s in st]
    assert _headline(mk("off_track", "off_track", "on_track")) == "2 projects off track"
    assert _headline(mk("off_track", "at_risk")) == "1 project off track, 1 at risk"
    assert _headline(mk("at_risk")) == "1 project at risk"
    assert _headline(mk("on_track", "on_track")) == "All projects on track"
    assert _headline(mk("on_track", "unknown")) == "1 on track, 1 without a forecast"
    assert (_worst(mk("on_track", "at_risk")), _worst(mk("on_track")), _worst([])) == ("yellow", "green", "grey")


def test_page_h1_matches_headline(tmp_path):
    model, page = _build(tmp_path)
    from em.plan.page import _headline
    assert f"<h1>{_headline(model.projects)}</h1>" in page


def test_finish_line_says_beyond_2_years_once_server_side(tmp_path):
    from em.plan.page import FINISH_ALL_BEYOND
    model, page = _build(tmp_path)
    p0 = model.projects[0]
    assert not all(v is None for v in p0["finish"].values())
    assert re.search(r'<span data-o="finish-all" hidden>', page) and "data-o=\"finish-parts\">" in page
    p = {**p0, "finish": {"p50": None, "p85": None, "p95": None}}
    html = render_planning_html(replace(model, projects=[p], burnups=(model.burnups[0],)))
    assert f'<span data-o="finish-all">{FINISH_ALL_BEYOND}</span>' in html
    assert '<span data-o="finish-parts" hidden>' in html and 'data-o="p50"' in html


def test_whatif_wording_is_plain(tmp_path):
    model, page = _build(tmp_path)
    assert '<option value="learned">from past weeks</option>' in page
    assert '<option value="none">none</option>' in page and '<option value="custom">custom ×</option>' in page
    assert ">learned<" not in page
    assert page.count("Each item’s chance includes every item above it. Drag the cut line, or focus it and use the "
                      "arrow keys.") == len(model.projects)
    assert page.count('<details class="how"><summary>How this is worked out</summary>') == len(model.projects)
    key = "Will make it: 85% or more · uncertain: 40% to 85% · won’t make it: under 40%"
    assert page.count(key) == len(model.projects)  # once per what-if panel, in plain words
    assert "≥85%" not in page and "Unit:" not in page


def test_target_date_is_echoed_in_iso_form(tmp_path):
    model, page = _build(tmp_path)
    t = model.projects[0]["target"]
    assert f'<output class="iso" data-o="target-iso" aria-label="Target date as year-month-day">ISO {t}</output>' in page
    assert page.count('data-o="target-iso"') == len(model.projects)


def test_rail_sprint_box_is_a_word_not_the_cycle_number(tmp_path):
    model, page = _build(tmp_path)
    nav = page[page.index('<nav class="rail"'):page.index("</nav>")]
    sprint = nav[nav.index('href="#sprint"'):]
    sprint = sprint[:sprint.index("</li>")]
    cyc = model.sprint["cycle_number"]
    assert f"<b>#{cyc}</b>" not in sprint and f"cycle {cyc}" in sprint
    assert re.search(r"<b>(fits|tight|over|–)</b>", sprint)
    assert '<p class="cap">Chance by target (MVP for fixed-date projects)</p>' in nav
    assert nav.count('<li class="sep">') == 1 and nav.index('<li class="sep">') < nav.index("</ol>")
    assert nav.count('class="sr"') == len(model.projects) + 1
    assert "chance by the target, </span>" in nav


def test_estimate_coverage_note_is_hidden_at_100_and_explained_below():
    from em.plan.page import _note_text
    assert _note_text("estimate coverage 100%", 8) == ""
    assert _note_text("estimate coverage 75%", 8) == (
        "2 of 8 items have no estimate; the forecast counts them at the median size")
    assert _note_text("Target date has passed", 8) == "Target date has passed"


def test_plan_page_details_f8_f16_f22():
    from em.plan.page import BAND_TEXT, CSS, iso_echo
    assert BAND_TEXT["coin"] == "uncertain" and "coin flip" not in CSS
    assert iso_echo("2026-12-28") == "ISO 2026-12-28" and iso_echo(None) == "no date"
    assert ".lede{color:var(--muted);max-width:58ch" in CSS


def test_sprint_unit_note_is_one_short_line_for_every_reason():
    from em.plan.page import sprint_unit_line
    cases = {
        "items: requested": "Counted in items (set in the team config)",
        "items: not enough backtests (1 < 3)": "Counted in items (not enough history to compare it with the other unit)",
        "items: points not better calibrated (87% vs 87%)": "Counted in items (as reliable as points here)",
        "items: points not better calibrated (84% vs 70%)": "Counted in items (nearly as reliable as points here)",
        "items: points not better calibrated (90% vs 87%)": "Counted in items (more reliable than points here)",
    }
    for reason, line in cases.items():
        out = sprint_unit_line({"unit": "items", "unit_reason": reason}, [])
        assert f'<p class="meta">{line}</p>' in out, (reason, out)
        assert " vs " not in out.split("<details")[0] and "forecasts in" not in out.split("<details")[0]
    assert "forecasts in items came true" in sprint_unit_line(
        {"unit": "items", "unit_reason": "items: points not better calibrated (90% vs 87%)"}, [])


def test_rail_lists_projects_first_and_the_sprint_last_in_every_case(tmp_path):
    model, _ = _build(tmp_path)
    for status in ("on_track", "off_track"):
        projects = [{**p, "status": status} for p in model.projects]
        html = render_planning_html(replace(model, projects=projects))
        nav = html[html.index('<nav class="rail"'):html.index("</nav>")]
        assert nav.index('href="#pj-0"') < nav.index('href="#sprint"')
        assert nav.count('<li class="sep">') == 1 and nav.index('<li class="sep">') > nav.index('href="#pj-0"')
        assert nav.rindex('<li') == nav.rindex('<li class="sep">')  # the sprint is the last entry


def test_beyond_horizon_aria_label_does_not_say_by_beyond(tmp_path):
    from em.plan.page import _spoken_finish
    assert _spoken_finish({"p50": None, "p85": None}) == "no finish within 2 years in 50% or 85% of trials"
    assert _spoken_finish({"p50": "2027-03-01", "p85": None}) == "50% by 2027-03-01, 85% not within 2 years"
    model, _ = _build(tmp_path)
    p = {**model.projects[0], "kind": "fixed_scope", "finish": {"p50": None, "p85": None, "p95": None}}
    html = render_planning_html(replace(model, projects=[p], burnups=(model.burnups[0],)))
    label = re.search(r'<svg class="chart fbar"[^>]*aria-label="([^"]*)"', html).group(1)
    assert "no finish within 2 years" in label and "by beyond" not in label


def test_forecast_strip_text_is_larger_on_phones_and_haloed():
    from em.plan.page import CSS
    assert re.search(r"@media \(max-width:600px\)\{[^@]*\.sheet svg\.fbar \.axis-label\{font-size:20px\}", CSS)
    assert re.search(r"\.sheet svg\.fbar \.axis-label\{paint-order:stroke", CSS)
