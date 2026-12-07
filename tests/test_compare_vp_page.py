"""VP comparison page: the model is an allowlist, the page is self-contained and escaped."""

import json
import re
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import NOW
from em.cli import app
from em.compare import vp_page
from em.compare.config import load_compare, save_compare, writable_compare_path
from em.compare.report import build_report
from em.compare.sync import DISABLED_REASON
from em.compare.values import COMPARED
from em.compare.vp_page import POSITION_WORDS, build_vp, render_html
from em.compute import write_snapshots
from em.config import save_team
from em.metrics.rows import MetricRow
from em.render import FONT_LINK, icon
from em.people.evidence import EvidenceEntry
from em.store.jsonl import JsonlStore
from fixtures.comparefix import compare_world, write_compare
from fixtures.synth import REPO, synth_config
from fixtures.vpworld import LABELS, OTHER_REPO, build_vp_world
from fixtures.memo import memo_compute_team  # noqa: F401  (autouse, module scope: compute_team is slow)

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
EXPECTED = ROOT / "tests" / "fixtures" / "compare" / "expected_vp.html"
runner = CliRunner()
BUILT = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)
FOOTER = "Company range = middle half of {n} teams measured the same way. Teams are not named."

KEYS = {"metric", "label", "unit", "ours", "status", "range", "n_teams", "position", "text", "trend",
        "company_trend", "better"}


def metric(mid, area, ours, **kw):
    return {"metric": mid, "area": area, "direction": "lower_better", "ours": ours, "status": "ok",
            "p25": None, "median": None, "p75": None, "n_teams": None, "position": None,
            "our_trend": None, "company_trend": None, "text": "", **kw}


def crafted_report(**extra):
    """A report as build_report returns it, plus poisoned extras that must never get through."""
    ms = [
        metric("flow.cycle_time", "Delivery", 4.23456, p25=3.1, median=4.0, p75=5.2, n_teams=6,
               position="within", our_trend="down", company_trend="flat", **extra),
        metric("pr.time_to_merge", "Developer experience", 30.5, p25=10.0, median=12.0, p75=20.0, n_teams=7,
               position="worse", our_trend="up", **extra),
        metric("commitment.say_do", "Planning", 0.8333, p25=0.6, median=0.7, p75=0.8, n_teams=5,
               position="better", our_trend="flat", direction="higher_better", **extra),
        metric("dora.change_failure_rate", "Reliability", 0.1, status="not_enough_teams",
               text="fewer than 5 teams to compare", **extra),
        metric("dora.recovery_time", "Reliability", 5.0, status="not_comparable",
               text="not measured the same way", **extra),
        metric("velocity.cv", "Planning", None, status="no_data", text="no data in the window", **extra),
    ]
    areas: dict[str, list] = {}
    for m in ms:
        areas.setdefault(m["area"], []).append(m)
    return {"status": "ok", "team": "EXA", "data_as_of": None, "window_weeks": 12,
            "areas": [{"area": a, "metrics": v} for a, v in areas.items()], "gaps": [], "diverging": []}


@pytest.fixture
def cdata(tmp_path):
    """A data dir with an approved comparison config and an empty store."""
    data = tmp_path / "data"
    write_compare(data)
    return data


def model_for(cdata, monkeypatch, report, focus=(), team=None):
    cc = load_compare(CONFIG, cdata)
    save_compare(cc.model_copy(update={"vp_page": cc.vp_page.model_copy(update={"focus": list(focus)})}),
                 writable_compare_path(cdata))
    monkeypatch.setattr(vp_page, "build_report", lambda *a, **k: report)
    return build_vp(JsonlStore(cdata), cdata, CONFIG, team or synth_config(), BUILT, []).model_dump()


def all_metrics(model):
    return {m["metric"]: m for a in model["areas"] for m in a["metrics"]}


# ------------------------------------------------------------------ model (allowlist)


def test_vp_model_is_an_allowlist(cdata, monkeypatch):
    rep = crafted_report(weekly=[1.234567], team_key="t3", label="CANARY-LABEL-GAMMA", min=1.11111, max=9.87654)
    rep["areas"][0]["metrics"][0]["values"] = [1.2345678]
    model = model_for(cdata, monkeypatch, rep)
    for m in all_metrics(model).values():
        assert set(m) == KEYS
    text = json.dumps(model, default=str)
    for bad in ("CANARY", "t3", "1.234567", "1.11111", "9.87654", "1.2345678", "values", "weekly"):
        assert bad not in text, bad
    assert set(model) == {"team", "timezone", "built_at", "data_as_of", "stale", "stale_reason", "stale_after",
                          "enabled", "window_weeks", "areas", "focus", "footer_n", "company_data_as_of",
                          "excluded_teams", "uncompared_areas"}


def test_vp_model_values_words_and_arrows(cdata, monkeypatch):
    m = all_metrics(model_for(cdata, monkeypatch, crafted_report()))
    assert m["flow.cycle_time"]["position"] == POSITION_WORDS["within"] == "Within range"
    assert m["pr.time_to_merge"]["position"] == "Behind most"
    assert m["commitment.say_do"]["position"] == "Better than most"
    assert m["flow.cycle_time"]["ours"] == 4.23 and m["commitment.say_do"]["ours"] == 0.833  # 3 s.f. (C14)
    assert m["flow.cycle_time"]["range"] == (3.1, 5.2) and m["flow.cycle_time"]["n_teams"] == 6
    assert [m[k]["trend"] for k in ("flow.cycle_time", "pr.time_to_merge", "commitment.say_do")] == ["↓", "↑", "→"]
    assert m["flow.cycle_time"]["unit"] == "days" and m["commitment.say_do"]["unit"] == "fraction"
    assert m["pr.time_to_merge"]["unit"] == "hours"
    for k, text in (("dora.change_failure_rate", "fewer than 5 teams to compare"),
                    ("dora.recovery_time", "not measured the same way"), ("velocity.cv", "no data in the window")):
        assert m[k]["range"] is None and m[k]["position"] is None and m[k]["text"] == text
        assert m[k]["n_teams"] is None and m[k]["trend"] is None
    assert m["velocity.cv"]["ours"] is None


def test_vp_model_never_shows_a_range_below_min_teams(cdata, monkeypatch):
    rep = crafted_report()
    rep["areas"][0]["metrics"][0]["n_teams"] = 3  # a range built from 3 teams must not get through
    m = all_metrics(model_for(cdata, monkeypatch, rep))["flow.cycle_time"]
    assert m["range"] is None and m["position"] is None and m["n_teams"] is None
    assert m["text"] == "fewer than 5 teams to compare"


def test_vp_footer_n_is_the_largest_shown(cdata, monkeypatch):
    model = model_for(cdata, monkeypatch, crafted_report())
    assert model["footer_n"] == 7


def test_vp_header_and_staleness(cdata, monkeypatch):
    model = model_for(cdata, monkeypatch, crafted_report())
    assert model["team"] == "Example Synthetic Team" and model["window_weeks"] == 12
    assert model["stale"] is True and model["stale_reason"]  # an empty store has never synced
    assert model["enabled"] is True and model["data_as_of"] is None


# ------------------------------------------------------------------ rendering


def sample_model(**over):
    m = {"team": "Example Synthetic Team", "timezone": "Europe/Berlin", "built_at": BUILT,
         "data_as_of": datetime(2026, 11, 25, 7, 10, tzinfo=UTC), "stale": False, "stale_reason": "",
         "stale_after": datetime(2026, 11, 26, 10, 0, tzinfo=UTC), "enabled": True, "window_weeks": 12,
         "areas": [], "focus": [], "footer_n": 7, "company_data_as_of": datetime(2026, 11, 25, 6, 5, tzinfo=UTC),
         "excluded_teams": 0}
    areas: dict[str, list] = {}
    cc = {"flow.cycle_time": ("days", "Cycle time"), "pr.time_to_merge": ("hours", "PR time to merge"),
          "commitment.say_do": ("fraction", "Say-do ratio"),
          "dora.change_failure_rate": ("fraction", "Change failure rate"),
          "dora.recovery_time": ("hours", "Recovery time"), "velocity.cv": ("ratio", "Velocity variability (stdev ÷ mean)")}
    for e in crafted_report()["areas"]:
        for r in e["metrics"]:
            unit, label = cc[r["metric"]]
            ok = r["status"] == "ok"
            areas.setdefault(e["area"], []).append({
                "metric": r["metric"], "label": label, "unit": unit, "ours": vp_page._ours(r["ours"]), "status": r["status"],
                "range": (r["p25"], r["p75"]) if ok else None, "n_teams": r["n_teams"] if ok else None,
                "position": POSITION_WORDS.get(r["position"]), "text": r["text"],
                "trend": {"up": "↑", "down": "↓", "flat": "→"}.get(r["our_trend"]),
                "company_trend": {"up": "↑", "down": "↓", "flat": "→"}.get(r["company_trend"]) if ok else None})
    m["areas"] = [{"area": a, "metrics": v} for a, v in areas.items()]
    m.update(over)
    return m


def test_vp_snapshot():
    out = render_html(sample_model(focus=["Cut PR review time", "Stabilise releases"]))
    assert out == EXPECTED.read_text(encoding="utf-8")


def test_vp_self_contained_and_escaped():
    evil = '<script>alert("x")</script>&"'
    out = render_html(sample_model(team=evil, focus=[evil], stale=True, stale_reason=evil))
    assert evil not in out and out.count("<script>") == 1  # only the constant stale script
    assert "&lt;script&gt;" in out
    ok = render_html(sample_model())
    assert ok.count("<script>") == 1  # the one constant stale-banner script
    assert ok.count(FONT_LINK) == 1
    rest = ok.replace(FONT_LINK, "")
    assert re.search(r"(?:src|href)\s*=\s*[\"']https?:", rest) is None and "<link" not in rest and "@import" not in rest
    assert ok.startswith("<!doctype html>") and 'id="stale-check"' in ok and "data-stale-after=" in ok
    assert 'Data as of <span class="nowrap">2026-11-25' in ok


def test_vp_stale_banner_when_stale():
    out = render_html(sample_model(stale=True, stale_reason="No successful run yet"))
    assert 'role="status">Data may be out of date: No successful run yet' in out and 'id="stale-check"' not in out


def test_vp_footer_exact():
    out = render_html(sample_model(footer_n=7))
    assert FOOTER.format(n=7) in out
    assert FOOTER.format(n=7).count("Teams are not named.") == 1
    none = render_html(sample_model(footer_n=None))
    assert "Teams are not named" not in none and "teams measured the same way" not in none


def test_vp_focus_box_optional():
    assert "What we're working on" not in render_html(sample_model(focus=[]))
    out = render_html(sample_model(focus=["One <b>line</b>"]))
    assert "What we&#x27;re working on" in out and "One &lt;b&gt;line&lt;/b&gt;" in out


def test_vp_disabled_ours_only(cdata, monkeypatch):
    cc = load_compare(CONFIG, cdata)
    save_compare(cc.model_copy(update={"enabled": False}), writable_compare_path(cdata))
    disabled = {"status": "disabled", "reason": DISABLED_REASON, "team": "EXA",
                "ours": [{"metric": "flow.cycle_time", "area": "Delivery", "direction": "lower_better", "ours": 4.23456},
                         {"metric": "commitment.say_do", "area": "Planning", "direction": "higher_better", "ours": None}]}
    monkeypatch.setattr(vp_page, "build_report", lambda *a, **k: disabled)
    model = build_vp(JsonlStore(cdata), cdata, CONFIG, synth_config(), BUILT, []).model_dump()
    assert model["enabled"] is False and model["footer_n"] is None
    ms = all_metrics(model)
    assert set(ms) == {"flow.cycle_time", "commitment.say_do"}
    assert ms["flow.cycle_time"]["ours"] == 4.23 and ms["flow.cycle_time"]["range"] is None
    out = render_html(model)
    assert "Company comparison not enabled" in out
    assert "Company range" not in out and "Within range" not in out and "Behind most" not in out
    assert "Cycle time" in out and "4.23 days" in out


# ------------------------------------------------------------------ a real world

@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return build_vp_world(tmp_path_factory.mktemp("vp"))


def test_vp_excludes_forbidden(world):
    model = build_vp(world["store"], world["data"], CONFIG, world["cfg"], NOW, []).model_dump()
    html = render_html(model)
    text = html + json.dumps(model, default=str)
    for canary in (*LABELS.values(), OTHER_REPO, REPO, "example-org", "EXA-", "CANARY", "Synth ", "4.4421",
                   "0.31337", "31%", "after_hours", "health_check", "wellbeing", "alex", "evidence"):
        assert canary.lower() not in text.lower().replace("example synthetic team", ""), canary
    assert not re.search(r"\bt[0-9]+\b", re.sub(r"<style>.*?</style>", "", text, flags=re.S))
    assert "Cut PR review time" in html
    rep = build_report(world["store"], world["data"], CONFIG, world["cfg"], NOW, [])
    shown = {m["metric"]: m for a in rep["areas"] for m in a["metrics"]}
    for m in all_metrics(model).values():
        assert set(m) == KEYS
        if m["range"] is not None:
            s = shown[m["metric"]]
            assert m["range"] == (s["p25"], s["p75"]) and m["n_teams"] >= 5
    assert set(all_metrics(model)) == set(COMPARED)


def test_vp_world_disabled_drops_ranges(world, tmp_path):
    data = tmp_path / "data"
    shutil.copytree(world["data"], data)
    cc = load_compare(CONFIG, data)
    save_compare(cc.model_copy(update={"enabled": False}), writable_compare_path(data))
    model = build_vp(JsonlStore(data), data, CONFIG, world["cfg"], NOW, []).model_dump()
    assert model["enabled"] is False
    assert all(m["range"] is None and m["position"] is None for m in all_metrics(model).values())
    assert "Company comparison not enabled" in render_html(model)


def test_cli_build_vp(world, tmp_path):
    out = tmp_path / "vp.html"
    args = ["--config", str(CONFIG), "--data", str(world["data"]), "--now", "2026-11-24T12:00:00Z"]
    r = runner.invoke(app, ["compare", "build-vp", "--out", str(out), *args])
    assert r.exit_code == 0, r.output
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>") and "Company range" in html
    j = runner.invoke(app, ["compare", "build-vp", "--json", *args])
    assert j.exit_code == 0, j.output
    assert json.loads(j.output)["areas"] and j.output == json.dumps(json.loads(j.output), sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    assert runner.invoke(app, ["compare", "build-vp", *args]).exit_code != 0  # needs --out or --json


def test_cli_build_vp_reports_a_bad_team_before_a_bad_now(world):
    args = ["compare", "build-vp", "--json", "--config", str(CONFIG), "--data", str(world["data"])]
    both = runner.invoke(app, [*args, "--team", "nope", "--now", "garbage"])
    assert both.exit_code == 1 and both.output.strip() == "error: unknown team: nope"
    bad_now = runner.invoke(app, [*args, "--now", "garbage"])
    assert bad_now.exit_code == 1 and bad_now.output.startswith("error: comparison failed (ValueError)")


# ------------------------------------------------------------------ fix round 1


def test_vp_poisoned_text_never_appears(cdata, monkeypatch):
    rep = crafted_report()
    for a in rep["areas"]:
        for m in a["metrics"]:
            m["text"] = "POISON-TEXT t3 CANARY-LABEL-GAMMA"
    model = model_for(cdata, monkeypatch, rep)
    assert "POISON" not in json.dumps(model, default=str) and "POISON" not in render_html(model)
    ms = all_metrics(model)
    assert ms["dora.change_failure_rate"]["text"] == "fewer than 5 teams to compare"
    assert ms["dora.recovery_time"]["text"] == "not measured the same way"
    assert ms["velocity.cv"]["text"] == "no data in the window"
    assert ms["flow.cycle_time"]["text"] == ""


def test_vp_shown_ours_never_equals_a_shown_bound_unless_within():
    """Ruling C11 (revised): position is judged on round2(ours), and fractions are shown with their
    significant figures, so a value that reads the same as a bound is always "Within range"."""
    from em.compare.display import fmt_value
    from em.compare.ranges import compare_metric
    from em.compare.values import TeamValue
    others = lambda vals: [TeamValue("m", v, 12, True) for v in vals]
    cases = [("flow.cycle_time", "days", [3.1, 4.0, 4.0, 5.2, 5.2, 6.0]),
             ("commitment.say_do", "fraction", [0.6, 0.7, 0.7, 0.8, 0.8, 0.9]),
             ("dora.change_failure_rate", "fraction", [0.041, 0.046, 0.046, 0.046, 0.05, 0.06])]
    for metric, unit, vals in cases:
        for i in range(-400, 1400):
            ours = vals[1] * (1 + i / 1000)
            c = compare_metric("flow.cycle_time", TeamValue("m", ours, 12, True), others(vals), "lower_better", 5,
                               [], [])
            shown = fmt_value(vp_page._ours(ours), metric, unit)
            bounds = {fmt_value(c.p25, metric, unit, sig=2), fmt_value(c.p75, metric, unit, sig=2)}
            if shown in bounds:
                assert c.position == "within", (metric, ours, shown, bounds)


def test_vp_fractions_show_significant_figures():
    from em.compare.display import fmt_range, fmt_value
    assert fmt_value(0.833, "commitment.say_do", "fraction") == "83.3%"
    assert fmt_value(0.8, "commitment.say_do", "fraction") == "80%"
    assert fmt_value(1.0, "commitment.say_do", "fraction") == "100%"
    assert fmt_range(0.046, 0.12, "dora.change_failure_rate", "fraction") == "4.6–12%"
    assert fmt_value(0.0523, "dora.change_failure_rate", "fraction") == "5.23%"
    assert fmt_value(4.23, "flow.cycle_time", "days") == "4.23 days"
    assert fmt_range(3.1, 5.2, "flow.cycle_time", "days") == "3.1–5.2 days"
    assert fmt_value(3.0, "dora.deploy_frequency", "count") == "3 deploys/week"
    assert fmt_value(0.42, "velocity.cv", "ratio") == "0.42"


def test_vp_company_trend_arrow_next_to_ours(cdata, monkeypatch):
    model = model_for(cdata, monkeypatch, crafted_report())
    ms = all_metrics(model)
    assert ms["flow.cycle_time"]["company_trend"] == "→" and ms["pr.time_to_merge"]["company_trend"] is None
    assert ms["dora.change_failure_rate"]["company_trend"] is None
    out = render_html(model)
    assert 'aria-label="Company trend: flat"' in out and "Arrows = direction over the window" in out
    assert out.count('aria-label="Company trend') == 1


def test_vp_company_data_as_of_and_excluded_count(cdata, monkeypatch):
    rep = crafted_report()
    rep.update(company_data_as_of="2026-11-24T05:00:00+00:00", excluded_teams=2)
    model = model_for(cdata, monkeypatch, rep)
    assert model["excluded_teams"] == 2 and model["company_data_as_of"] == datetime(2026, 11, 24, 5, tzinfo=UTC)
    out = render_html(model)
    assert "Company data as of <span class=\"nowrap\">2026-11-24 06:00 CET</span>" in out and "2 teams excluded (data error)" in out
    rep.update(company_data_as_of=None, excluded_teams=1)
    out = render_html(model_for(cdata, monkeypatch, rep))
    assert "Company data as of" not in out and "1 team excluded (data error)" in out
    rep.update(excluded_teams=0)
    assert "excluded" not in render_html(model_for(cdata, monkeypatch, rep))


def test_vp_blank_focus_lines_are_dropped(cdata, monkeypatch):
    model = model_for(cdata, monkeypatch, crafted_report(), focus=["  ", "Keep this", ""])
    assert model["focus"] == ["Keep this"]
    model = model_for(cdata, monkeypatch, crafted_report(), focus=["", "   "])
    assert model["focus"] == [] and "What we" not in render_html(model)


def test_vp_units_labels_and_readability():
    m = sample_model()
    for a in m["areas"]:
        a["metrics"] = [dict(x) for x in a["metrics"]]
    extra = [{"metric": "dora.deploy_frequency", "label": "Deploy frequency", "unit": "count", "ours": 3.0,
              "status": "ok", "range": (2.0, 4.0), "n_teams": 6, "position": "Within range",
              "text": "", "trend": None, "company_trend": None},
             {"metric": "team.throughput_per_engineer", "label": "Throughput per engineer",
              "unit": "items_per_engineer", "ours": 1.5, "status": "ok", "range": (1.0, 2.0),
              "n_teams": 6, "position": "Within range", "text": "", "trend": None, "company_trend": None}]
    m["areas"].append({"area": "Extra", "metrics": extra})
    out = render_html(m)
    assert "3 deploys/week" in out and "2–4 deploys/week" in out
    assert "1.5 items/engineer/week" in out and "1–2 items/engineer/week" in out
    assert "Velocity variability (stdev ÷ mean)" in out
    assert out.count('<span class="sub">per cycle</span>') == 2  # say-do and velocity
    assert '<p class="page">Team comparison</p>' in out and "Arrows = direction over the window" in out


def test_vp_reason_cells_are_not_display_block():
    out = render_html(sample_model())
    assert 'colspan="2" class="why"' in out and 'class="reason"' not in out


def test_vp_disabled_rows_have_no_empty_cell(cdata, monkeypatch):
    cc = load_compare(CONFIG, cdata)
    save_compare(cc.model_copy(update={"enabled": False}), writable_compare_path(cdata))
    disabled = {"status": "disabled", "reason": DISABLED_REASON, "team": "EXA",
                "ours": [{"metric": "flow.cycle_time", "area": "Delivery", "direction": "lower_better", "ours": 4.2}]}
    monkeypatch.setattr(vp_page, "build_report", lambda *a, **k: disabled)
    out = render_html(build_vp(JsonlStore(cdata), cdata, CONFIG, synth_config(), BUILT, []).model_dump())
    assert "colspan" not in out and "Arrows = our" not in out
    assert re.search(r'<tr role="row"><th scope="row" role="rowheader">Cycle time</th><td role="cell" class="val" data-label="Ours">4.2 days</td></tr>', out)


def test_vp_tables_scroll_inside_their_own_box():
    out = render_html(sample_model())
    assert out.count('<div class="tw"><table') == out.count("<table")
    assert ".tw{overflow-x:auto}" in out and "max-width:600px" in out


def test_vp_strip_for_every_ranged_metric():
    m = sample_model()
    out = render_html(m)
    ranged = [x for a in m["areas"] for x in a["metrics"] if x["range"] is not None]
    assert out.count('<svg class="chart strip"') == len(ranged) > 0
    assert '<line class="tick"' not in out  # no top-quarter field on the VP model
    first = ranged[0]
    assert f'aria-label="{first["label"]}: ours ' in out


def test_vp_position_marks_carry_words():
    out = render_html(sample_model())
    assert re.search(r'<svg class="mark"[^>]*>.*?</svg> Behind most', out)


def test_vp_marks_sit_inside_status_class():
    out = render_html(sample_model())
    table_part = out[out.index('<main>'):]
    table_part = table_part[table_part.index('<h2 class="vp-area"'):]
    for m in re.finditer(r'<svg class="mark"', table_part):
        before = table_part[:m.start()]
        assert re.search(r'<td role="cell" class="(red|yellow|green|grey)" data-label="Position">$', before), before[-60:]


def test_vp_model_fields_unchanged():
    assert list(vp_page.VpMetric.model_fields) == ["metric", "label", "unit", "ours", "status", "range", "n_teams",
                                                   "position", "text", "trend", "company_trend", "better"]
    assert list(vp_page.VpModel.model_fields) == ["team", "timezone", "built_at", "data_as_of", "stale", "stale_reason",
        "stale_after", "enabled", "window_weeks", "areas", "focus", "footer_n", "company_data_as_of", "excluded_teams",
            "uncompared_areas"]


def test_vp_green_mark_and_ours_dot_status():
    out = render_html(sample_model())
    assert re.search(r'<td role="cell" class="green" data-label="Position"><svg class="mark"[^>]*>.*?</svg> Better than most', out)
    assert 'class="ours green"' in out and 'class="ours red"' in out


def test_vp_tables_stack_on_phones_without_a_scroll_floor():
    out = render_html(sample_model())
    assert '<table class="vp stack" role="table" aria-labelledby="area-0">' in out and "min-width:44rem" not in out
    for label in ("Ours", "Company range", "Teams", "Position"):
        assert f'data-label="{label}"' in out
    assert "@media (max-width:600px){\ntable.stack,.stack caption" in out


def test_vp_has_no_summary_line_under_the_h1_and_has_area_headings():  # F19
    out = render_html(sample_model())
    assert 'class="summary"' not in out and ".summary{" not in out
    assert "Within range:" not in out and "Better than most:" not in out
    assert '<h2 class="vp-area"' in out and "<caption>" not in out
    assert "<title>" in out and " · Team comparison</title>" in out
    assert "font-serif" not in out


def _counts_of(model):
    c = {"Behind most": 0, "Within range": 0, "Better than most": 0}
    for a in model["areas"]:
        for m in a["metrics"]:
            if m["position"] in c:
                c[m["position"]] += 1
    return c


def test_vp_h1_is_the_verdict_sentence():
    model = sample_model()
    c = _counts_of(model)
    out = render_html(model)
    h1 = re.search(r"<h1>(.*?)</h1>", out).group(1)
    assert h1 == vp_page._headline(c)  # the rail carries the breakdown
    assert vp_page._headline({"Behind most": 2, "Within range": 9, "Better than most": 3}) == "2 metrics behind most teams"
    assert vp_page._headline({"Behind most": 1, "Within range": 0, "Better than most": 0}) == "1 metric behind most teams"
    assert vp_page._headline({"Behind most": 0, "Within range": 3, "Better than most": 6}) == \
        "Nothing behind most teams; 6 metrics better than most"
    assert vp_page._headline({"Behind most": 0, "Within range": 3, "Better than most": 0}) == "Nothing behind most teams"
    rail_small = re.search(r'<p class="verdict">.*?<small>(.*?)</small>', out, re.S).group(1)
    assert rail_small == vp_page._short_summary(c) and rail_small != h1  # the rail does not repeat the h1


def test_vp_rail_has_an_entry_per_area_with_attention_counts():
    model = sample_model()
    out = render_html(model)
    rail_html = re.search(r'<nav class="rail".*?</nav>', out, re.S).group(0)
    assert "Example Synthetic Team" in rail_html and '<p class="page">Team comparison</p>' in rail_html
    assert re.search(r'<span class="st red"><svg[^>]*>.*?</svg> Behind most</span>', rail_html)
    assert "Data as of" in rail_html and "Company data as of" in rail_html and "Built" in rail_html
    entries = re.findall(r'<li><a href="#(area-\d+)">(?:<span class="sr">[^<]*</span>)?<span class="score (\w+)"[^>]*>(<svg.*?</svg>|)<b>([^<]*)</b></span>'
                         r'(<svg class="ic".*?</svg>)<span class="lbl">(.*?)</span>', rail_html)
    assert [re.sub(r"<small>.*", "", e[5]) for e in entries] == [a["area"] for a in model["areas"]]
    for (href, colour, mark, count, ic, _), a in zip(entries, model["areas"]):
        n = sum(1 for m in a["metrics"] if m["position"] == "Behind most")
        b = sum(1 for m in a["metrics"] if m["position"] == "Better than most")
        assert (colour, count) == (("red", str(n)) if n else ("grey", "0"))
        assert (mark == "") == (colour == "grey") and f'id="{href}"' in out
        assert ic == icon(vp_page.area_id(a["area"]))
    assert any(e[1] == "red" and int(e[3]) > 0 for e in entries)
    assert 'class="cap">Metrics behind most teams, per area' in rail_html and 'class="sr"' in rail_html
    assert vp_page.area_id("Developer experience") == "developer_experience"
    assert 'svg class="ic"' in rail_html and icon("estimation") != icon("nope")


def test_vp_areas_are_sheets_with_big_headings():
    out = render_html(sample_model())
    assert re.search(r'<section class="area"><h2 class="vp-area" id="area-0"><svg class="ic".*?</svg>Delivery</h2>'
                     r'<div class="sheet"><div class="tw"><table', out)
    assert 'class="worse"' in out and "font-serif" not in out


def test_vp_plain_labels_hints_and_better_end():
    from em.compare.display import fmt_value
    assert fmt_value(-0.000641, "estimation.signal_strength", "") == "0.00"
    assert fmt_value(0.4567, "estimation.signal_strength", "") == "0.46"
    out = render_html(sample_model())
    assert "(stdev ÷ mean)</th>" not in out


def test_vp_names_each_arrow_and_drops_a_constant_teams_column():
    out = render_html(sample_model())
    assert '<span class="sub">ours</span>' in out and '<span class="sub">· company</span>' in out
    sizes = {m["n_teams"] for a in sample_model()["areas"] for m in a["metrics"] if m["range"] is not None}
    assert ('columnheader">Teams<' in out) == (len(sizes) > 1)


def test_ranges_use_true_minus_two_decimals_and_say_when_flat():
    from em.compare.display import fmt_range
    assert fmt_range(-0.038, 0.12, "estimation.signal_strength", "") == "−0.04 to 0.12"
    assert fmt_range(0.0, 0.0, "dora.change_failure_rate", "fraction") == "all at 0%"


def test_trend_arrow_says_better_or_worse():
    from em.compare.vp_page import _verdict
    assert "(worse)" in _verdict({"trend": "↑", "better": "lower_better"})
    assert "(better)" in _verdict({"trend": "↑", "better": "higher_better"})
    assert _verdict({"trend": "→", "better": "lower_better"}) == "" and _verdict({"trend": "↓", "better": None}) == ""


def _rail_of(model):
    return re.search(r'<nav class="rail".*?</nav>', render_html(model), re.S).group(0)


def _model_with(positions_by_area):
    model = sample_model()
    base = model["areas"][0]["metrics"][0]
    model["areas"] = [{"area": name, "metrics": [{**base, "position": p} for p in ps]}
                      for name, ps in positions_by_area.items()]
    return model


def test_rail_verdict_within_range_has_no_green_dot():  # F11
    rail_html = _rail_of(_model_with({"Delivery": ["Within range", "Within range"]}))
    verdict = re.search(r'<p class="verdict"><b>(.*?)</b>', rail_html).group(1)
    assert verdict == '<span class="st">Within range</span>' and "<svg" not in verdict


def test_rail_verdict_leads_with_better_count_when_nothing_behind():
    rail_html = _rail_of(_model_with({"Delivery": ["Better than most"] * 6, "Flow": ["Within range"]}))
    verdict = re.search(r'<p class="verdict"><b>(.*?)</b>', rail_html).group(1)
    assert re.fullmatch(r'<span class="st green"><svg[^>]*>.*?</svg> 6 better than most</span>', verdict)


def test_no_needs_attention_wording_on_the_vp_page():  # F23
    assert POSITION_WORDS["worse"] == "Behind most"
    assert "needs attention" not in render_html(sample_model()).lower()


def test_calm_rail_boxes_show_better_count_or_a_quiet_dash():  # F26
    rail_html = _rail_of(_model_with({"A": ["Behind most", "Better than most"], "B": ["Better than most"] * 3,
                                      "C": ["Within range"]}))
    boxes = re.findall(r'<span class="sr">([^<]*)</span><span class="score (\w+)"[^>]*>(<svg.*?</svg>|)<b>([^<]*)</b>',
                       rail_html)
    assert [(b[0].rstrip(", "), b[1], b[3]) for b in boxes] == [("1 metric behind most, 1 better than most", "red", "1"),
                                                   ("none behind most, 3 better than most", "grey", "0"),
                                                   ("none behind most", "grey", "0")]
    assert boxes[1][2] == "" and boxes[2][2] == "" and boxes[0][2].startswith("<svg")  # F12: no green dot


def test_estimation_area_uses_the_ruler_icon():  # F25
    assert vp_page.area_id("Estimation") == "estimation"
    out = render_html(_model_with({"Estimation": ["Within range"]}))
    assert out.count(icon("estimation")) >= 2 and icon("estimation") != icon("nope")


def test_vp_short_summary_and_rail_sub_lines():
    assert vp_page._short_summary({"Behind most": 0, "Within range": 3, "Better than most": 6}) == \
        "6 better · 3 within · 0 behind"
    rail_html = _rail_of(_model_with({"A": ["Behind most", "Better than most"], "B": ["Better than most"] * 3,
                                      "C": ["Within range"]}))
    assert "A<small>1 better</small>" in rail_html and "B<small>3 better</small>" in rail_html
    assert "C<small>1 within</small>" in rail_html


def test_vp_not_compared_row_has_a_position_cell():
    out = render_html(sample_model())
    assert re.search(r'class="why"[^>]*>[^<]*</td><td role="cell" class="none" data-label="Position">Not compared</td>', out)


def test_vp_within_range_has_a_muted_dash_not_the_green_dot():
    out = render_html(_model_with({"Delivery": ["Within range"]}))
    assert '<span class="dash" aria-hidden="true">–</span> Within range' in out
    assert not re.search(r'<svg class="mark"[^>]*>.*?</svg> Within range', out)


def test_vp_foot_line_counts_areas_without_comparison_and_names_none():
    out = render_html(_model_with({"Delivery": ["Within range"]}) | {"uncompared_areas": 3})
    assert "3 more areas on the team dashboard are not compared with other teams." in out
    assert "more area" not in render_html(_model_with({"Delivery": ["Within range"]}))


def test_f12_sub_line_joins_better_and_within():
    rail_html = _rail_of(_model_with({"A": ["Better than most", "Better than most", "Within range"],
                                      "B": ["Behind most"]}))
    assert "A<small>2 better · 1 within</small>" in rail_html and "B<small></small>" not in rail_html


def test_f11_f21_key_states_median_window_and_strip_scale():
    out = render_html({**sample_model(), "window_weeks": 8})
    key = re.search(r'<p class="meta key">(.*?)</p>', out).group(1)
    assert "Ours = our median over the last 8 weeks" in key and "each bar is scaled to its own row" in key


def test_f23_value_leading_is_1_3():
    assert "font-weight:800;line-height:1.3}" in vp_page.VP_CSS


def test_estimation_is_filed_under_planning_on_the_vp_page(cdata, monkeypatch):  # F9
    def row(metric, area):
        return {"metric": metric, "area": area, "direction": "higher_better", "ours": 0.5, "status": "ok",
                "p25": 0.1, "median": 0.3, "p75": 0.6, "n_teams": 5, "position": "within",
                "our_trend": "flat", "company_trend": "flat", "text": ""}
    report = {"status": "ok", "team": "EXA", "data_as_of": None, "company_data_as_of": None, "excluded_teams": 0,
              "window_weeks": 12, "gaps": [], "diverging": [],
              "areas": [{"area": "Planning", "metrics": [row("velocity.cv", "Planning")]},
                        {"area": "Estimation", "metrics": [row("estimation.signal_strength", "Estimation")]}]}
    model = model_for(cdata, monkeypatch, report)
    assert model["enabled"] is True
    assert [a["area"] for a in model["areas"]] == ["Planning"]
    assert [m["metric"] for m in model["areas"][0]["metrics"]] == ["velocity.cv", "estimation.signal_strength"]
    assert "Estimation" not in "".join(re.findall(r'<h2 class="vp-area"[^>]*>.*?</h2>', render_html(model)))
    assert report["areas"][1]["area"] == "Estimation"  # the report data itself is unchanged
    assert vp_page.display_area("Estimation") == "Planning" and vp_page.display_area("Delivery") == "Delivery"


def test_calm_rail_box_is_a_bare_zero_in_the_calm_style():  # F20
    rail_html = _rail_of(_model_with({"A": ["Within range"]}))
    box = re.search(r'<span class="score (\w+)"[^>]*>(.*?)</span>', rail_html)
    assert box.group(1) == "grey" and box.group(2) == "<b>0</b>"
