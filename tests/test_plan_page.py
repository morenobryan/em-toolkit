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
    assert page.count("Unit: items · not enough backtests") == 1 + len(model.projects)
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
                 '<li class="cut" role="slider"', 'class="cut-label"', 'class="pc"', 'class="band"'):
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


def test_fixed_date_bar_is_labelled_all_scope_and_never_late(tmp_path):
    model, _ = _build(tmp_path)
    svg, html = _late_page(model, "fixed_scope")
    assert 'class="finish late"' in svg and "All scope" not in html
    svg, html = _late_page(model, "fixed_date")
    assert "finish late" not in svg and 'class="finish"' in svg
    assert "all scope" in svg
    assert ('<p class="scope-note">Full scope likely lands after the target; the headline chance is for the MVP only</p>'
            in html)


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
    m = re.search(r'<li class="cut"[^>]*aria-valuetext="([^"]+)"', page)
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


def test_unit_reason_names_both_numbers():
    from em.plan.page import _unit_line
    line = _unit_line({"unit": "items", "unit_reason": "items: points not better calibrated (90% vs 87%)"})
    assert "(points 90%, items 87%)" in line and "85% goal" in line and " vs " not in line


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
    assert nav.count("<li>") == len(model.projects) + 1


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
