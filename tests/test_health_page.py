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
from em.health.config import Area, HealthConfig, MetricRef
from em.health.page import build_model, render_html, render_json, sparkline
from em.runlog import RunRecord, append_run
from em.sources import SyncResult
from em.store.jsonl import JsonlStore
from fixtures.synth import synth_config, synth_store
from test_health_colour import hc_row, row

ROOT = Path(__file__).resolve().parent.parent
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
    assert "<script" not in html and "http://" not in html and "https://" not in html
    assert "<title>Team health</title>" in html and html.startswith("<!doctype html>")
    assert "prefers-color-scheme" in html and "max-width:600px" in html and "<details>" in html


def test_escaping(tmp_path):
    html = render_html(model(tmp_path, team_name="<script>x</script>"))
    assert "&lt;script&gt;" in html and "<script>" not in html


def test_ribbon_badges_match_ranking(tmp_path):
    m = model(tmp_path)
    assert [(i, a.area_id) for i, a, _ in m.address_first][0] == (1, "delivery")
    html = render_html(m)
    for i, a, _ in m.address_first:
        badge = "①②③"[i - 1]
        assert re.search(rf"</span> {re.escape(a.name)} {badge}</summary>", html)  # on the tile
        assert re.search(rf"<li>{badge} {re.escape(a.name)} ", html)  # in the ribbon


def test_open_period_ignored_and_colours(tmp_path):
    m = model(tmp_path)
    colours = {a.area_id: a.colour for a in m.areas}
    assert colours == {"delivery": "red", "reliability": "yellow", "planning": "green",
                       "follow_through": "yellow", "wellbeing": "green", "culture": "grey"}
    assert m.overall == ("red", 1, 2)
    assert "99" not in render_html(m).split("</style>")[1]  # open-period value never shown


def test_health_check_note_and_no_person_names(tmp_path):
    html = render_html(model(tmp_path))
    assert "team&#x27;s own rating, not a measured score" in html  # html-escaped apostrophe
    for p in synth_config().people:
        assert p.name not in html and p.email not in html
        assert not re.search(rf"\b{p.name.split()[0]}\b", html.split("</style>")[1])


def test_stale_banner(tmp_path):
    m = build_model(JsonlStore(tmp_path), team(), cfg(), cat(), FIXED_NOW, [])
    html = render_html(m)
    assert "Data may be out of date: No successful run yet" in html
    assert "Data as of: no successful sync yet" in html


def test_sparkline_breaks_on_none():
    assert sparkline([1.0, 2.0, None, 3.0, 4.0]).count("<polyline") == 2
    assert "<circle" in sparkline([None, 1.0, None])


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
        return re.sub(r"Built [^<]*", "", s)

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


def test_followthrough_row_in_later_week_does_not_move_latest_period(tmp_path):
    # Q6: follow-through lands in the current (open) week; it must not become latest_period, or
    # recency ranking (first seen in the latest closed period) silently stops matching anything.
    store = synth_dashboard_store(tmp_path)
    # Reliability has been yellow since W46, follow-through only since W47 (the latest closed week).
    write_snapshots(store, [row("W46", 3.0, metric="dora.deploy_frequency", team=TEAM, band="medium")])

    def ranking():
        m = build_model(store, team(), cfg(), cat(), FIXED_NOW, [])
        return [(i, a.area_id, m.metric_id) for i, a, m in m.address_first]

    before = ranking()
    assert [a for _, a, _ in before] == ["delivery", "follow_through", "reliability"]
    write_snapshots(store, [row("W48", 4.0, metric="followthrough.overdue_items", team=TEAM, n=4),
                            hc_row(2, "flat", "2026-11-24", period="W48", metric="health_check.fun")
                            .model_copy(update={"team": TEAM})])
    assert [(i, a, m) for i, a, m in ranking()] == [(i, a, m) for i, a, m in before]
    assert ranking()[1][2] == "followthrough.overdue_items"

