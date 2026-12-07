import tempfile
import json
import re
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from typer.testing import CliRunner

from em.cli import app
from em.compute import write_snapshots
from em.config import load_catalogue, save_team
from em.dashboard_config import Area, HealthConfig, MetricRef
from em.render import FONT_LINK
from em.compute import BANDS_FILE
from em.health.page import build_model, dora_strip_bands, render_html, render_json
from em.stats.bands import Bands, load_bands
from em.runlog import RunRecord, append_run
from em.sources import SyncResult
from em.store.jsonl import JsonlStore
from fixtures.synth import synth_config, synth_store
from test_health_colour import hc_row, row

ROOT = Path(__file__).resolve().parent.parent
BANDS = load_bands(ROOT / "config" / BANDS_FILE)
EXPECTED = ROOT / "tests" / "fixtures" / "health" / "expected.html"
FIXED_NOW = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)
TEAM = "EXA"
runner = CliRunner()


def ref(mid, role="signal", direction="lower_better", **kw):
    return MetricRef(id=mid, direction=direction, role=role, **kw)


def cfg():
    return HealthConfig(areas=[
        Area(id="delivery", name="Delivery", order=1, metrics=[ref("flow.cycle_time")]),
        Area(id="reliability", name="Reliability", order=2,
             metrics=[ref("dora.deploy_frequency", "band", "higher_better")]),
        Area(id="planning", name="Planning", order=3,
             metrics=[ref("commitment.say_do", direction="higher_better"), ref("velocity.cv")]),
        Area(id="follow_through", name="Follow-through", order=4,
             metrics=[ref("followthrough.overdue_items", "threshold", red_above=5, yellow_above=0)]),
        Area(id="wellbeing", name="Wellbeing", order=5,
             metrics=[ref("health_check.fun", "health_check", "higher_better")]),
        Area(id="culture", name="Culture", order=6,
             metrics=[ref("health_check.teamwork", "health_check", "higher_better")]),
    ], health_check_topics=["Fun", "Teamwork"])


def cat():
    return load_catalogue(ROOT / "config" / "metrics.yaml")


def team(**kw):
    return synth_config().model_copy(update=kw)


def synth_dashboard_store(root: Path) -> JsonlStore:
    store = JsonlStore(root)
    rows = []
    for i in range(36, 48):  # W36..W47 closed weeks
        p = f"W{i}"
        bad = i == 47
        rows.append(row(p, 10.0 if bad else 5.0 + (i % 3), metric="flow.cycle_time", team=TEAM,
                        centre=5.0, upper=8.0, lower=2.0, signals=["beyond_limit"] if bad else []))
        rows.append(row(p, 0.8 + (i % 2) / 10, metric="commitment.say_do", team=TEAM, centre=0.8,
                        upper=1.0, lower=0.6))
    rows.append(row("W48", 99.0, metric="flow.cycle_time", team=TEAM, centre=5.0, upper=8.0, lower=2.0,
                    signals=["beyond_limit"], open_period=True))  # open period: must be ignored
    rows.append(row("W47", 3.0, metric="dora.deploy_frequency", team=TEAM, band="medium"))
    rows.append(row("W47", None, metric="velocity.cv", team=TEAM, status="insufficient_data", n=2))
    rows.append(row("W47", 3.0, metric="followthrough.overdue_items", team=TEAM, n=3))  # Q5: no open_period
    rows.append(hc_row(2, "flat", "2026-11-20").model_copy(update={"team": TEAM}))
    write_snapshots(store, rows)
    t = datetime(2026, 11, 25, 7, 10, tzinfo=UTC)
    append_run(store, RunRecord("r0", t, t, "ok", {"linear": SyncResult("linear", True),
                                                  "github": SyncResult("github", True)}, 0, []))
    return store


def model(tmp_path, team_name=None):
    t = team() if team_name is None else team(name=team_name)
    return build_model(synth_dashboard_store(Path(tmp_path)), t, cfg(), cat(), FIXED_NOW, [])


def test_snapshot_byte_identical(tmp_path):
    html = render_html(build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, []))
    assert html == EXPECTED.read_text(encoding="utf-8")


def test_self_contained_no_external(tmp_path):
    html = render_html(model(tmp_path))
    assert html.count(FONT_LINK) == 1
    rest = html.replace(FONT_LINK, "")
    assert "<script src" not in rest and "http://" not in rest and "https://" not in rest and "<link" not in rest
    assert html.count("<script") == 1 and "<script>" in html  # Q7: the one inline stale check
    assert "<title>Example Synthetic Team · Health</title>" in html and html.startswith("<!doctype html>")
    assert "prefers-color-scheme" in html and "max-width:900px" in html and 'class="sheet"' in html
    assert '<nav class="rail" aria-label="Areas">' in html


def test_escaping(tmp_path):
    html = render_html(model(tmp_path, team_name="<script>x</script>"))
    assert "&lt;script&gt;" in html and html.count("<script>") == 1  # only the page's own inline script


def test_ribbon_badges_match_ranking(tmp_path):
    m = model(tmp_path)
    assert [(i, a.area_id) for i, a, _ in m.address_first][0] == (1, "delivery")
    html = render_html(m)
    for i, a, _ in m.address_first:
        badge = "①②③"[i - 1]
        assert re.search(rf'>{re.escape(a.name)}<span class="sr"> \(address first, number {i}\)</span></h2>', html)  # on the tile
        assert re.search(rf'<li class="(?:red|yellow)"><span class="rk" aria-hidden="true">{i}</span>'
                         rf'<a class="area" href="#area-{a.area_id}"><svg class="ic"[^>]*>.*?</svg>{re.escape(a.name)}</a>', html)  # in Address first


def test_open_period_ignored_and_colours(tmp_path):
    m = model(tmp_path)
    colours = {a.area_id: a.colour for a in m.areas}
    assert colours == {"delivery": "red", "reliability": "yellow", "planning": "green",
                       "follow_through": "yellow", "wellbeing": "green", "culture": "grey"}
    assert m.overall == ("red", 1, 2)
    assert "99" not in render_html(m).split("</style>")[1]  # open-period value never shown


def test_health_check_note_and_no_person_names(tmp_path):
    html = render_html(model(tmp_path))
    assert "Health checks are the team&#x27;s own rating at the retro, not a measured score." in html  # html-escaped apostrophe
    for p in synth_config().people:
        assert p.name not in html and p.email not in html
        assert not re.search(rf"\b{p.name.split()[0]}\b", html.split("</style>")[1])


def test_stale_banner(tmp_path):
    m = build_model(JsonlStore(tmp_path), team(), cfg(), cat(), FIXED_NOW, [])
    html = render_html(m)
    assert "Data may be out of date: No successful run yet" in html
    assert "Data as of: no successful sync yet" in html


def test_client_side_stale_banner_hidden_until_stale_after(tmp_path):
    # Ruling Q7: built Wed 11:00 Berlin; the 2nd slot after it is 14:07 Berlin (13:07 UTC).
    m = model(tmp_path)
    assert not m.stale.stale and m.stale_after == datetime(2026, 11, 25, 13, 7, tzinfo=UTC)
    html = render_html(m)
    assert ('<p class="banner" id="stale-check" role="status" hidden '
            'data-stale-after="2026-11-25T14:07:00+01:00" data-built="2026-11-25 11:00 CET"></p>') in html
    script = html[html.index("<script>"):html.index("</script>")]
    assert "Data may be out of date: the page has not refreshed since " in script
    assert "Date.now()" in script and "staleAfter" in script and "hidden" in script
    later = render_html(replace(m, built_at=datetime(2026, 11, 26, 9, 0, tzinfo=UTC),
                                stale_after=datetime(2026, 11, 26, 13, 7, tzinfo=UTC)))
    assert later[later.index("<script>"):later.index("</script>")] == script  # constant script text
    assert json.loads(render_json(m))["stale_after"] == "2026-11-25T14:07:00+01:00"


def test_server_stale_page_has_no_client_banner(tmp_path):
    m = build_model(JsonlStore(tmp_path), team(), cfg(), cat(), FIXED_NOW, [])
    html = render_html(m)
    assert 'id="stale-check"' not in html and "<script>" in html


def test_no_emoji_and_every_status_has_mark_and_word(tmp_path):
    html = render_html(model(tmp_path))
    assert not any(e in html for e in "🔴🟡🟢⚪")
    for word in ("Red", "Yellow", "Green", "Grey"):
        assert re.search(rf'<svg class="mark"[^>]*>.*?</svg> {word}</span>', html)


def test_every_mark_sits_in_a_status_class(tmp_path):
    html = render_html(model(tmp_path))
    marks = html.count('<svg class="mark"')
    assert marks > 0
    in_status = len(re.findall(r'<span class="st (?:red|yellow|green|grey)"><svg class="mark"', html))
    in_scores = len(re.findall(r'<span class="score (?:red|yellow|green|grey)"[^>]*><svg class="mark"', html))
    assert in_status + in_scores == marks  # every mark sits beside its word, or in a rail score with its count


def test_metric_rows_have_trend_charts_with_ranges(tmp_path):
    m = model(tmp_path)
    html = render_html(m)
    assert re.search(r'aria-label="Cycle time, latest [^,"]+ days, normal range 2 days to 8 days, \d+ points? shown"', html)
    assert re.search(r'aria-label="Overdue follow-ups, latest \d+ items?, yellow above 0 items(?: and red above \d+ items?)?, 1 point shown"', html)
    assert html.count('<svg class="chart obs"') == sum(len(a.metrics) for a in m.areas)


def test_json_has_no_chart_fields(tmp_path):
    obj = json.loads(render_json(model(tmp_path)))
    for a in obj["areas"]:
        for m in a["metrics"]:
            assert "limits" not in m and "threshold" not in m


def test_json_sorted_and_stable(tmp_path):
    a, b = render_json(model(tmp_path / "a")), render_json(model(tmp_path / "b"))
    assert a == b
    obj = json.loads(a)
    assert list(obj) == sorted(obj) and obj["overall"]["colour"] == "red"


def test_built_only_difference(tmp_path):
    m = model(tmp_path)
    later = render_html(replace(m, built_at=datetime(2026, 11, 26, 9, 0, tzinfo=UTC)))
    base = render_html(m)

    def strip(s):
        return re.sub(r'Built (?:<span class="nowrap">)?[^<]*|data-stale-after="[^"]*"|data-built="[^"]*"', "", s)

    assert strip(base) == strip(later) and base != later


def _cli_setup(tmp_path):
    config = tmp_path / "config"
    shutil.copytree(ROOT / "config", config)
    (config / "teams" / "example.yaml").unlink()
    save_team(synth_config(), config / "teams" / "exa.yaml")
    data = tmp_path / "data"
    synth_store(data)
    return config, data


def test_cli_build_writes_file(tmp_path):
    config, data = _cli_setup(tmp_path)
    out = tmp_path / "site" / "health.html"
    r = runner.invoke(app, ["dashboard", "build", "--out", str(out), "--config", str(config),
                            "--data", str(data), "--now", "2026-11-25T10:00:00Z"])
    assert r.exit_code == 0, r.output
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_cli_build_json_writes_no_file(tmp_path):
    config, data = _cli_setup(tmp_path)
    out = tmp_path / "health.html"
    r = runner.invoke(app, ["dashboard", "build", "--json", "--out", str(out), "--config", str(config),
                            "--data", str(data), "--now", "2026-11-25T10:00:00Z"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["team"] == "Example Synthetic Team" and not out.exists()


# ------------------------------------------------- recency across metric kinds (Ruling Q8)

W47_MONDAY = datetime(2026, 11, 23, tzinfo=UTC)  # row() puts W47 here; W48 is the open week


def cycle_row(n, start, value, **kw):
    return row("W1", value, **kw).model_copy(update={"period_kind": "cycle", "period": f"cycle-{n}",
                                                      "period_start": start})


def old_yellow(metric="flow.cycle_time"):
    """Yellow (run of 8 on the wrong side) since W40: not recent."""
    return [row(f"W{i}", 6.0, metric=metric, team=TEAM, centre=5.0, upper=8.0, signals=["run_of_8"])
            for i in range(40, 48)]


def new_yellow_week(metric="commitment.say_do"):
    """Green in W46, yellow (near the lower limit) in W47: recent."""
    return [row("W46", 0.9, metric=metric, team=TEAM, centre=0.8, lower=0.6),
            row("W47", 0.65, metric=metric, team=TEAM, centre=0.8, lower=0.6, signals=["3_of_4_near_limit"])]


def ranking(tmp_path, areas, rows, topics=("Fun",)):
    store = JsonlStore(tmp_path)
    write_snapshots(store, [r.model_copy(update={"team": TEAM}) for r in rows])
    c = HealthConfig(areas=[Area(id=a, name=a, order=i, metrics=ms) for i, (a, ms) in enumerate(areas, 1)],
                     health_check_topics=list(topics))
    m = build_model(store, team(), c, cat(), FIXED_NOW, [])
    return [(a.area_id, mc.metric_id) for _, a, mc in m.address_first]


def test_recency_cycle_metric_new_in_latest_cycle(tmp_path):
    # Failure 1: cycle-N ids never equal a week id, so a new cycle problem was never recent.
    rows = old_yellow() + [
        cycle_row(8, datetime(2026, 11, 3, tzinfo=UTC), 0.2, metric="velocity.cv", centre=0.3, upper=0.5),
        cycle_row(9, datetime(2026, 11, 17, tzinfo=UTC), 0.45, metric="velocity.cv", centre=0.3, upper=0.5,
                  signals=["3_of_4_near_limit"])]
    got = ranking(tmp_path, [("old", [ref("flow.cycle_time")]), ("cyc", [ref("velocity.cv")])], rows)
    assert got == [("cyc", "velocity.cv"), ("old", "flow.cycle_time")]


def test_recency_late_starting_cycle_does_not_hijack_weeks(tmp_path):
    # Failure 2: a closed cycle starting after the W47 Monday used to become latest_period.
    late = W47_MONDAY.replace(day=24)
    rows = old_yellow() + new_yellow_week() + [
        cycle_row(9, late, 0.2, metric="velocity.cv", centre=0.3, upper=0.5)]
    got = ranking(tmp_path, [("old", [ref("flow.cycle_time")]),
                             ("new", [ref("commitment.say_do", direction="higher_better")]),
                             ("cyc", [ref("velocity.cv")])], rows)
    assert got == [("new", "commitment.say_do"), ("old", "flow.cycle_time")]


def ft(metric, period, value):
    return row(period, value, metric=metric, n=int(value))


def ft_ref(metric):
    return ref(metric, "threshold", red_above=5, yellow_above=0)


def test_recency_brand_new_followthrough_problem_ranks_first(tmp_path):
    # Failure 3: follow-through rows land in the open week, so a new problem was never recent.
    rows = old_yellow() + [
        ft("followthrough.stale_retro_tickets", "W46", 2), ft("followthrough.stale_retro_tickets", "W47", 2),
        ft("followthrough.stale_retro_tickets", "W48", 2),
        ft("followthrough.overdue_items", "W47", 0), ft("followthrough.overdue_items", "W48", 3)]
    got = ranking(tmp_path, [("tickets", [ft_ref("followthrough.stale_retro_tickets")]),
                             ("old", [ref("flow.cycle_time")]),
                             ("items", [ft_ref("followthrough.overdue_items")])], rows)
    assert got == [("items", "followthrough.overdue_items"), ("tickets", "followthrough.stale_retro_tickets"),
                   ("old", "flow.cycle_time")]


def test_recency_health_check_red_again_is_not_new(tmp_path):
    # Failure 4: the October red was classified against today (grey, too old), so November's red
    # looked new. Each row is classified against its own rated_on.
    rows = [hc_row(0, "flat", "2026-10-01", period="W40"), hc_row(0, "flat", "2026-11-20", period="W47"),
            hc_row(2, "flat", "2026-10-01", period="W40", metric="health_check.teamwork"),
            hc_row(0, "down", "2026-11-20", period="W47", metric="health_check.teamwork")]
    hc = [("fun", [ref("health_check.fun", "health_check", "higher_better")]),
          ("teamwork", [ref("health_check.teamwork", "health_check", "higher_better")])]
    got = ranking(tmp_path, hc, rows, topics=("Fun", "Teamwork"))
    assert got == [("teamwork", "health_check.teamwork"), ("fun", "health_check.fun")]


def test_recency_new_problem_behind_an_older_one_in_the_same_area(tmp_path):
    # Failure 5: only the worst (first) metric was checked, so a new yellow behind an old yellow
    # in the same area was ignored. The entry names the new metric.
    rows = old_yellow() + old_yellow("dora.lead_time") + new_yellow_week()
    got = ranking(tmp_path, [("old", [ref("dora.lead_time")]),
                             ("mixed", [ref("flow.cycle_time"),
                                        ref("commitment.say_do", direction="higher_better")])], rows)
    assert got == [("mixed", "commitment.say_do"), ("old", "dora.lead_time")]


# ------------------------------------------------------------------- B: polish and Q4 pins


def test_fraction_shown_as_percentage(tmp_path):
    html = render_html(model(tmp_path))
    assert re.search(r'<b>Say-do ratio</b>.*?<div class="vl" role="cell">90%</div>', html)
    assert "fraction" not in html.split("</style>")[1]
    assert json.loads(render_json(model(tmp_path / "j")))["areas"][2]["metrics"][0]["value"] == 0.9


def test_json_address_first_has_n_and_period(tmp_path):
    first = json.loads(render_json(model(tmp_path)))["address_first"][0]
    assert first["area_id"] == "delivery" and first["n"] == 20 and first["period"] == "W47"


def test_q4_empty_store_is_all_grey(tmp_path):
    m = build_model(JsonlStore(tmp_path), team(), cfg(), cat(), FIXED_NOW, [])
    assert {a.colour for a in m.areas} == {"grey"} and m.overall == ("grey", 0, 0)
    assert m.address_first == []
    page = render_html(m)
    assert '<p class="verdict"><b><span class="st grey">' in page and "<h1>No area needs attention</h1>" in page


def _no_team_setup(tmp_path):
    config, data = _cli_setup(tmp_path)
    (config / "teams" / "exa.yaml").unlink()
    return config, data


def test_cli_dashboard_commands_say_no_team_configured(tmp_path):
    config, data = _no_team_setup(tmp_path)
    base = ["--config", str(config), "--data", str(data)]
    for cmd in (["dashboard", "build", "--json"],
                ["dashboard", "followthrough", "--items", "x", "--tickets", "y", "--today", "2026-11-25"],
                ["dashboard", "health-check", "--file", "x", "--rated-on", "2026-11-20"]):
        r = runner.invoke(app, [*cmd, *base])
        assert r.exit_code == 1 and "no team configured" in r.output, (cmd, r.output)


# ------------------------------------------------- learning view (cross-team comparison)

LEARNING = {
    "status": "ok", "team": "EXA", "window_weeks": 12, "data_as_of": None, "diverging": [],
    "areas": [{"area": "Delivery", "metrics": [
        {"metric": "flow.cycle_time", "area": "Delivery", "direction": "lower_better", "ours": 7.5,
         "status": "ok", "p25": 3.1, "median": 4.2, "p75": 5.6, "n_teams": 6, "position": "worse",
         "our_trend": "up", "company_trend": "flat", "text": ""}]}],
    "gaps": [{"metric": "flow.cycle_time", "ours": 7.5, "range": {"p25": 3.1, "median": 4.2, "p75": 5.6},
              "top_quarter": 3.1, "why": "WHY-TEXT", "practice": "PRACTICE-TEXT"}],
}


def _html(tmp_path, learning=None):
    return render_html(build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [],
                                   learning=learning))


def test_dashboard_learning_section_only_when_enabled(tmp_path):
    html = _html(tmp_path, LEARNING)
    assert "Learning from other teams" in html and "WHY-TEXT" in html and "PRACTICE-TEXT" in html
    assert "Teams are not named." in html and "middle half of 6 teams" in html
    assert html.count("<script") == 1  # still only the stale check
    base = _html(tmp_path)
    disabled = {"status": "disabled", "reason": "off", "team": "EXA", "ours": []}
    assert _html(tmp_path, disabled) == base == _html(tmp_path, None)
    assert "Learning from other teams" not in base


def test_dashboard_snapshot_unchanged_without_compare(tmp_path):
    html = render_html(build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [],
                                   learning=None))
    assert html == EXPECTED.read_text(encoding="utf-8")
    model = build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [])
    assert "learning" not in json.loads(render_json(model))


def test_names_values_and_health_check_ratings(tmp_path):
    html = render_html(model(tmp_path))
    assert '<b>Cycle time</b>' in html
    assert re.search(r'<b>Health check: [a-z ]+</b><span class="rs">Team rated (red|yellow|green) '
                     r'at the <span class="nowrap">[-0-9]+</span> retro[^<]*</span>(?:<details class="def">.*?</details>)?</div>'
                     r'<div class="vl rating" role="cell"><small>rated</small> (red|yellow|green)</div>', html)
    assert not re.search(r'<div class="vl" role="cell">[^<]*\d{4,}', html)  # no long decimals
    vals = " ".join(re.findall(r'<div class="vl[^"]*" role="cell">(.*?)</div>', html))
    assert "count" not in vals and "ratio" not in vals


def test_display_value_rounding():
    from em.health.page import display_value
    assert display_value(5.79849, "days") == "5.8 days"
    assert display_value(0.351467, "ratio") == "0.351"
    assert display_value(14.5747, "hours") == "14.6 hours"
    assert display_value(17.0, "count") == "17" and display_value(1234.0, "count") == "1234"
    assert display_value(0.9, "fraction") == "90%" and display_value(0.4567, "fraction") == "45.7%"
    assert display_value(6.0, "items") == "6 items"


def test_dora_strip_bands_only_for_monotone_clusters():
    assert dora_strip_bands(BANDS, "dora.deploy_frequency") == ((None, 0.23, 1), (0.23, 1, 2), (1, 5, 3), (5, None, 4))
    assert dora_strip_bands(BANDS, "dora.lead_time") == ((None, 24, 4), (24, 168, 3), (168, 720, 2), (720, None, 1))
    assert dora_strip_bands(BANDS, "dora.change_failure_rate") is None
    assert dora_strip_bands(BANDS, "dora.recovery_time") is None
    assert dora_strip_bands(BANDS, "flow.cycle_time") is None


def test_dashboard_shows_dora_band_steps_when_bands_are_given(tmp_path):
    m = build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [], bands=BANDS)
    html = render_html(m)
    assert html.count('<ol class="steps" aria-label="DORA 2024 band: high">') == 1
    assert "<li>low</li><li>medium</li>" in html and "<li>elite</li>" in html
    assert "band_strips" not in render_json(m) and render_json(m) == render_json(model(tmp_path))


def test_learning_rows_have_range_strips(tmp_path):
    html = _html(tmp_path, LEARNING)
    sec = html[html.index('<section class="learning"'):]
    assert sec.count('<svg class="chart strip"') == 1  # the table row; the gap below adds words, not a second strip
    assert 'aria-label="Cycle time: ours 7.5 days; company middle half 3.1–5.6 days"' in sec
    assert 'class="ours red"' in sec and 'columnheader">Teams<' not in sec  # one team count: said in the footer
    assert "Bar = company middle half · dot = ours" in sec and "tick" not in sec


def test_dora_strip_bands_tolerates_malformed_bands():
    for raw in (None, [], "x", {"deploy_frequency": None}, {"deploy_frequency": [1]},
                {"deploy_frequency": {"elite": None, "high": {"min": 1}, "medium": {"min": 0.2}}}):
        assert dora_strip_bands(Bands(raw=raw), "dora.deploy_frequency") is None


def test_build_model_survives_bad_bands_and_skips_non_monotone(tmp_path):
    plain = render_json(model(tmp_path))
    for raw in (None, {"deploy_frequency": None},
                {"deploy_frequency": {"elite": {"min": 1}, "high": {"min": 5}, "medium": {"min": 0.23}}}):
        m = build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [], bands=Bands(raw=raw))
        assert m.band_strips is None and render_json(m) == plain
        # a malformed table names no band; an out-of-order one still names ours in words (no strip)
        assert ('class="steps"' in render_html(m)) == (raw is not None and raw.get("deploy_frequency") is not None)


def test_dora_step_takes_the_metric_colour(tmp_path):
    m = build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [], bands=BANDS)
    assert '<li class="on yellow" aria-current="true">high</li>' in render_html(m)  # the row is yellow


def test_cli_dashboard_build_with_missing_or_empty_bands(tmp_path):
    config, data = _cli_setup(tmp_path)
    base = ["dashboard", "build", "--json", "--config", str(config), "--data", str(data),
            "--now", "2026-11-25T10:00:00Z"]
    (config / BANDS_FILE).unlink(missing_ok=True)
    r0 = runner.invoke(app, base)
    assert r0.exit_code == 0, r0.output
    (config / BANDS_FILE).write_text("", encoding="utf-8")
    r1 = runner.invoke(app, base)
    assert r1.exit_code == 0 and r1.output == r0.output
    (config / BANDS_FILE).write_text("- a\n- b\n", encoding="utf-8")
    r2 = runner.invoke(app, base)
    assert r2.exit_code == 0 and r2.output == r0.output


def test_dora_steps_always_read_low_to_elite():
    from em.health.page import dora_steps
    out = dora_steps("elite", "green")
    assert out.index(">low<") < out.index(">medium<") < out.index(">high<") < out.index(">elite</li>")
    assert '<li class="on here" aria-current="true">elite</li>' in out
    assert "DORA 2024 band" not in render_html(model(Path(tempfile.mkdtemp())))


def test_dashboard_chart_labels_use_metric_names(tmp_path):
    m = build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [], bands=BANDS)
    html = render_html(m)
    assert 'aria-label="dora.' not in html and 'aria-label="Deploy frequency, latest' in html
    assert "DORA 2024 band: high" in html


def test_learning_better_row_dot_is_green(tmp_path):
    better = {**LEARNING, "areas": [{**a, "metrics": [{**x, "position": "better"} for x in a["metrics"]]}
                                    for a in LEARNING["areas"]]}
    assert 'class="ours green"' in _html(tmp_path, better)


def test_health_check_rating_survives_nan_and_inf():
    from em.health.colour import MetricColour
    from em.health.page import _metric_row
    for v in (float("nan"), float("inf")):
        m = MetricColour(metric_id="health_check.team", colour="grey", reason="r", value=v, unit="", n=1,
                         period=None, first_seen=None, sparkline=[])
        assert "<small>no rating</small>" in _metric_row(m)


def test_dora_key_names_our_band_in_words(tmp_path):
    m = build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [], bands=BANDS)
    assert m.band_names == {"dora.deploy_frequency": "high"}
    assert 'aria-current="true">high</li>' in render_html(m)
    assert "band_names" not in render_json(m)


def test_area_titles_are_h2_so_the_outline_never_skips(tmp_path):
    html = render_html(model(tmp_path))
    levels = [int(n) for n in re.findall(r"<h([1-6])[ >]", html)]
    assert levels[0] == 1 and all(b - a <= 1 for a, b in zip(levels, levels[1:]))
    assert '<h2 id="area-delivery">' in html and 'role="alert"' not in html


def test_learning_table_stacks_on_phones(tmp_path):
    html = _html(tmp_path, LEARNING)
    sec = html[html.index('<section class="learning"'):]
    assert '<table class="stack" role="table">' in sec and 'data-label="Company range"' in sec
    assert "table.stack,.stack caption" in html  # STACK_CSS ships only with the learning section
    assert "table.stack" not in render_html(model(tmp_path))


def test_address_first_rows_carry_the_value(tmp_path):
    html = render_html(model(tmp_path))
    af = html[html.index('<ol class="af"'):html.index("</ol>", html.index('<ol class="af"'))]
    assert re.search(r'<a class="mt" href="#m-flow-cycle_time"><span class="name">Cycle time</span></a><b class="afv">\d+ <small>days</small></b>', af)
    assert 'id="m-flow-cycle_time"' in html
    row = af.split("Overdue follow-ups", 1)[-1].split("</li>", 1)[0]
    assert re.search(r'^</span></a><b class="afv">\d+ <small>items?</small></b><span class="ad">Above the ', row)  # value once


def test_all_green_page_says_nothing_needs_addressing(tmp_path):
    from dataclasses import replace
    m = model(tmp_path)
    html = render_html(replace(m, overall=("green", 0, 0), address_first=[]))
    assert "<h1>No area needs attention</h1>" in html and "all-clear" not in html
    assert "No area needs attention" not in render_html(m)


def test_learning_says_its_window_differs_from_the_tiles(tmp_path):
    sec = _html(tmp_path, LEARNING)
    sec = sec[sec.index('<section class="learning"'):]
    assert 'data-label="Ours"' in sec and "Ours here is the median" in sec and "the two can differ" in sec


def test_green_areas_collapse_and_urgent_areas_come_first(tmp_path):
    m = model(tmp_path)
    html = render_html(m)
    order = re.findall(r'<section class="area (\w+)"', html)
    rank = {"red": 0, "yellow": 1}
    assert [rank.get(c, 2) for c in order] == sorted(rank.get(c, 2) for c in order)
    greens = sum(1 for a in m.areas if a.colour == "green")
    assert html.count('<details class="calm">') == greens


def test_area_heading_names_the_usual_period_once(tmp_path):
    html = render_html(model(tmp_path))
    assert re.search(r'<span class="cnt">[^<]* · latest week 4[78]</span>', html)
    assert '<span class="wk" role="columnheader"><span>W36</span>' in html or '<span>W37</span>' in html


def test_stale_banners_say_what_to_check(tmp_path):
    from em.render import STALE_REMEDY, STALE_SCRIPT
    assert STALE_REMEDY in STALE_SCRIPT


def test_learning_strips_say_which_end_is_better(tmp_path):
    sec = _html(tmp_path, LEARNING)
    assert '<span class="better">← lower is better</span>' in sec[sec.index('<section class="learning"'):]


def test_overall_reads_as_a_sentence():
    from em.health.page import overall_words
    assert overall_words(0, 0) == "no area needs attention"
    assert overall_words(1, 0) == "1 area needs attention"
    assert overall_words(3, 4) == "3 areas need attention, 4 to watch"


def test_green_rows_in_a_red_area_fold_away():
    from em.health.colour import AreaColour, MetricColour
    from em.health.page import _tile

    def mc(mid, colour):
        return MetricColour(metric_id=mid, colour=colour, reason="r", value=1.0, unit="days", n=8,
                            period="W47", first_seen=None, sparkline=[1.0, 2.0])
    area = AreaColour(area_id="delivery", name="Delivery", order=1, colour="red",
                      metrics=[mc("flow.cycle_time", "red"), mc("flow.lead_time", "green"), mc("flow.throughput", "green")])
    html = _tile(area, 1)
    loud, quiet = html.split('<details class="calm">')
    assert "Cycle time" in loud and "Lead time" not in loud
    assert "<summary>2 more metrics within normal range</summary>" in quiet and "Lead time" in quiet


def test_count_units_are_singular_for_one():
    from em.health.page import display_value
    assert display_value(1, "items") == "1 item" and display_value(4, "items") == "4 items"
    assert display_value(1, "days") == "1 day" and display_value(1.5, "days") == "1.5 days"


def test_tiles_follow_address_first_rank(tmp_path):
    m = model(tmp_path)
    html = render_html(m)
    ranked = [a.area_id for _, a, _ in m.address_first]
    pos = [html.index(f'<h2 id="area-{aid}"') for aid in ranked]
    assert pos == sorted(pos)


def test_tile_reason_drops_the_value_shown_above_it():
    from em.health.colour import MetricColour
    from em.health.page import _metric_row
    m = MetricColour(metric_id="followthrough.overdue", colour="yellow", reason="4 items, above the yellow limit of 0",
                     value=4.0, unit="items", n=1, period=None, first_seen=None, sparkline=[4.0])
    li = _metric_row(m)
    assert '<div class="vl" role="cell">4 <small>items</small></div>' in li
    assert '<span class="rs">Above the yellow limit of 0</span>' in li


def test_page_explains_normal_range(tmp_path):
    from em.health.page import NORMAL_RANGE_NOTE
    from em.render import escape
    assert escape(NORMAL_RANGE_NOTE) in render_html(model(tmp_path))


def test_period_words_and_glance():
    from em.health.colour import MetricColour
    from em.health.page import _glance, period_words
    assert period_words("2026-W48") == "week 48" and period_words("cycle-26") == "cycle 26"
    assert period_words("W07") == "week 7" and period_words("2026-11") == "2026-11"
    m = MetricColour(metric_id="plan.projects_at_risk", colour="green", reason="ok", value=0.0, unit="projects",
                     n=1, period=None, first_seen=None, sparkline=[0.0])
    assert _glance(m) == "Projects at risk: 0"


def test_count_metrics_say_their_unit():
    from em.health.page import display_value
    assert display_value(23, "count", "flow.throughput") == "23 items"
    assert display_value(5, "count", "dora.deploy_frequency") == "5 deploys/week"
    assert display_value(5, "count") == "5"


def test_expand_all_is_one_script_and_starts_hidden(tmp_path):
    html = render_html(model(tmp_path))
    assert '<button type="button" id="expand-all" hidden aria-expanded="false">Show all metrics</button>' in html
    assert html.count("<script>") == 1 and 'getElementById("expand-all")' in html


def test_health_check_charts_use_the_rating_scale(tmp_path):
    html = render_html(model(tmp_path))
    i = html.find('<span class="id">Health check')
    if i >= 0:
        row = html[i:html.index("</li>", i)]
        assert 'class="rule"' in row  # fixed 0-2 scale with its end rules, so height means the rating


def test_rail_lists_every_area_with_its_flagged_count(tmp_path):
    m = model(tmp_path)
    html = render_html(m)
    nav = html[html.index('<nav class="rail"'):html.index("</nav>")]
    for a in m.areas:
        n = sum(1 for x in a.metrics if x.colour in ("red", "yellow"))
        mark = r'<svg class="mark"[^>]*>.*?</svg>' if n else ""  # a 0 box carries no mark
        assert re.search(rf'<a href="#area-{a.area_id}"><span class="sr">\w+, {n} flagged metrics?, </span>'
                         rf'<span class="score {a.colour}" aria-hidden="true">{mark}<b>{n}</b></span>', nav)
    assert '<p class="cap">Flagged metrics per area</p>' in nav
    assert '<p class="page">Team health</p>' in nav


def test_since_and_columns():
    from em.health.colour import MetricColour
    from em.health.page import columns, since

    def mc(colour, first, period):
        return MetricColour(metric_id="flow.cycle_time", colour=colour, reason="r", value=1.0, unit="days", n=1,
                            period=period, first_seen=first, sparkline=[1.0])
    assert since(mc("red", "2026-W48", "2026-W48")) == "new this period"
    assert since(mc("yellow", "2026-W44", "2026-W48")) == "since week 44"
    assert since(mc("green", "2026-W44", "2026-W48")) == ""
    assert columns("2026-W48")[0] == "W37" and columns("2026-W48")[-1] == "W48"
    assert columns("2026-W05")[0] == "W46" and columns("cycle-26")[-1] == "C26" and columns("cycle-3")[0] == ""


def test_obs_chart_shades_outside_the_normal_range_and_past_the_limit():
    from em.charts import obs_chart
    # threshold: amber above the yellow limit, red above the red limit, each with its own line
    svg = obs_chart([0, 1, 3], label="x", status="red", kind="threshold", yellow_above=0, red_above=1, slots=3)
    assert svg.count('class="z-watch"') == 1 and svg.count('class="z-trig"') == 1
    assert 'class="lim yellow"' in svg and 'class="lim red"' in svg and 'class="pt last red"' in svg
    # XmR, lower is better: shading only above, per column from that period's own limits, centre line
    hist = [(2.0, 0.0, 4.0), (2.0, 0.0, 4.0), (3.0, 1.0, 5.0)]
    up = obs_chart([2, 3, 6], label="c", status="red", kind="xmr", history=hist, bad="up", slots=3)
    assert up.count('class="z-trig"') == 3 and up.count('class="z-watch"') == 3 and 'class="ctr"' in up
    both = obs_chart([2, 3, 6], label="c", status="red", kind="xmr", history=hist, bad=None, slots=3)
    assert both.count('class="z-watch"') == 6  # the 0 floor leaves no red zone below, amber near it
    rating = obs_chart([2, 1, 0], label="y", status="red", kind="rating", slots=3)
    assert 'class="z-trig"' in rating and 'class="z-watch"' in rating and 'class="lim' not in rating
    band = obs_chart([1, 3.5], label="b", kind="band", bands=((None, 1, 4), (1, 2, 3), (2, 3, 2), (3, None, 1)), slots=2)
    assert band.count('class="z-trig"') == 1 and band.count('class="z-watch"') == 1
    assert 'aria-label="z: no data"' in obs_chart([None], label="z")


def _mc(**kw):
    from em.health.colour import MetricColour
    base = dict(metric_id="flow.cycle_time", colour="red", reason="r", value=1.0, unit="days", n=1,
                period="2026-W48", first_seen="2026-W48", sparkline=[1.0])
    base.update(kw)
    return MetricColour(**base)


def test_points_sit_under_their_own_period_columns():
    from em.health.page import _placed, column_keys
    keys = column_keys("2026-W48")
    m = _mc(sparkline=[3.0, 5.0], spark_periods=["2026-W40", "2026-W48"], history=[(1, 0, 2), (1, 0, 2)])
    vals, hist, own = _placed(m, keys)
    assert not own and vals[3] == 3.0 and vals[11] == 5.0 and vals.count(None) == 10
    weekly_in_cycles = _placed(m, column_keys("cycle-26"))
    assert weekly_in_cycles[2] is True and weekly_in_cycles[0] == [3.0, 5.0]


def test_area_is_new_only_when_its_colour_is_new():
    from em.health.colour import AreaColour
    from em.health.page import _area_is_new
    old = _mc(colour="yellow", first_seen="2026-W45")
    fresh = _mc(colour="yellow", first_seen="2026-W48")
    assert _area_is_new(AreaColour("d", "D", 1, "yellow", [fresh]))
    assert not _area_is_new(AreaColour("d", "D", 1, "yellow", [old, fresh]))
    assert not _area_is_new(AreaColour("d", "D", 1, "red", [fresh, _mc(colour="red", first_seen="2026-W44")]))


def test_reasons_drop_raw_periods_and_grey_rows_say_when_data_stops():
    from em.health.page import _clean_reason, _last_seen
    assert _clean_reason("Beyond the upper limit (cycle-26)") == "Beyond the upper limit"
    assert _clean_reason("8 weeks in a row on the worse side of its usual level (2026-W48)").endswith("usual level")
    grey = _mc(colour="grey", sparkline=[1.0, 2.0, None], spark_periods=["2026-W39", "2026-W40", "2026-W48"])
    assert _last_seen(grey) == "last data week 40" and _last_seen(_mc()) == ""


def test_learning_section_is_in_the_rail(tmp_path):
    html = _html(tmp_path, LEARNING)
    assert '<a class="more" href="#learning">Learning from other teams</a>' in html
    assert '<section class="learning" id="learning">' in html


def test_band_judged_rows_shade_each_week_by_its_band():
    from em.charts import obs_chart
    svg = obs_chart([0.5, 0.1, 0.5], label="cfr", status="red", kind="bandcol",
                    column_bands=["low", "medium", "low"], slots=3)
    assert svg.count('class="z-trig"') == 2 and svg.count('class="z-watch"') == 1 and 'class="ctr"' not in svg


def test_lines_break_at_missing_periods_and_only_the_latest_is_coloured():
    from em.charts import obs_chart
    svg = obs_chart([1, 2, None, 4, 5], label="x", status="red", kind="xmr", slots=5)
    assert svg.count('<polyline class="ln"') == 2 and 'class="pt last red"' in svg
    older = obs_chart([1, 2, 3], label="x", status="red", kind="xmr", slots=3, last_is_latest=False)
    assert "pt last" not in older


def test_grey_rows_show_their_last_value_muted():
    from em.health.page import value_html
    grey = _mc(colour="grey", value=None, sparkline=[1.5, 2.5, None],
               spark_periods=["2026-W39", "2026-W40", "2026-W48"], unit="hours", metric_id="dora.recovery_time")
    assert value_html(grey) == '<span class="old">2.5 <small>hours</small></span>'  # the reason names week 40


def test_week_columns_follow_the_iso_calendar_across_week_53():
    from em.health.page import _placed, column_keys, columns
    assert columns("2026-W53")[-1] == "W53" and columns("2026-W53")[0] == "W42"
    assert columns("2027-W02")[-3:] == ["W53", "W1", "W2"]
    keys = column_keys("2027-W02")
    m = _mc(sparkline=[4.0, 5.0, 6.0], spark_periods=["2026-W52", "2026-W53", "2027-W01"],
            history=[None, None, None], period="2027-W02")
    vals, _, own = _placed(m, keys)
    assert not own and vals[-4:] == [4.0, 5.0, 6.0, None]
    # a 2025 week 1 is not the 2027 week 1
    stale = _mc(sparkline=[9.0], spark_periods=["2025-W01"], history=[None], period="2025-W01")
    assert _placed(stale, keys)[0] == [None] * 12 or _placed(stale, keys)[2]


def test_far_outliers_are_clipped_not_squashing_the_zones():
    from em.charts import obs_chart
    hist = [(0.3, 0.1, 0.5)] * 4
    svg = obs_chart([0.3, 0.35, 5.0, 0.3], label="o", status="yellow", kind="xmr", history=hist, slots=4)
    assert svg.count("clip") == 1 and 'cy="0.0"' in svg  # pinned to the top edge, hollow


def _hist_mc(colours, periods=None, **kw):
    periods = periods or [f"2026-W{40 + i}" for i in range(len(colours))]
    return _mc(colour=colours[-1], spark_colours=colours, spark_periods=periods, period=periods[-1],
               sparkline=[1.0] * len(colours), history=[None] * len(colours), **kw)


def test_since_tells_eased_repeated_and_new_apart():
    from em.health.page import since
    assert since(_hist_mc(["green", "red", "yellow"], first_seen="2026-W42")) == "eased from red this period"
    assert since(_hist_mc(["red", "green", "red"], first_seen="2026-W42")) == "red again this period (also W40)"
    assert since(_hist_mc(["green", "green", "red"], first_seen="2026-W42")) == "new this period"
    assert since(_hist_mc(["yellow", "yellow", "red"], first_seen="2026-W42")) == "turned red this period"
    spanning = _hist_mc(["red", "red", "red"], ["2026-W52", "2026-W53", "2027-W01"], first_seen="2026-W52")
    assert since(spanning) == "since week 52 of 2026"


def test_eased_metrics_are_not_recent():
    from em.health.colour import is_recent
    assert not is_recent(_hist_mc(["red", "yellow"], first_seen="2026-W41"))
    assert is_recent(_hist_mc(["green", "yellow"], first_seen="2026-W41"))


def test_calendar_guards():
    from em.health.page import column_keys, columns
    assert column_keys("2025-W53") == [None] * 12 and columns("2026-W54") == [""] * 12
    assert columns("W53")[-1] == "W53"


def test_minutes_for_short_durations():
    from em.health.page import display_value
    assert display_value(0.895, "hours") == "54 minutes" and display_value(1.5, "hours") == "1.5 hours"
