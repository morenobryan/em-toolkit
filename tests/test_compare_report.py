"""Comparison report, snapshot and learning view: privacy, gaps, divergence."""

import json
import re
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import NOW
from em.cli import app
from em.compare import report as report_mod
from em.compare import values as values_mod
from em.compare.config import load_compare, save_compare, writable_compare_path
from em.compare.practices import PRACTICES
from em.compare.ranges import GAP_CAP, MetricComparison, gap_size, round2
from em.compare.report import CompareSnapshot, build_report, diverging, gaps, write_snapshot
from em.compare.sync import DISABLED_REASON
from em.compare.values import COMPARED
from em.config import save_team
from em.store.jsonl import JsonlStore
from fixtures.comparefix import compare_world
from fixtures.synth import REPO, synth_config
from fixtures.memo import memo_compute_team  # noqa: F401  (autouse, module scope: compute_team is slow)

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
runner = CliRunner()
LABELS = {"t1": "CANARY-LABEL-ALPHA", "t3": "CANARY-LABEL-GAMMA"}
OTHER_REPO = "canary-org/secret-service"


def mc(metric, ours, p25, p75, direction="lower_better", position="worse", **kw):
    return MetricComparison(metric=metric, area="Delivery", direction=direction, ours=ours, status="ok",
                            p25=p25, median=(p25 + p75) / 2, p75=p75, n_teams=6, position=position, **kw)


# ------------------------------------------------------------------ pure: gaps and diverging


def test_practices_cover_every_compared_metric():
    assert set(PRACTICES) == set(COMPARED)
    for why, practice in PRACTICES.values():
        assert why and practice and why != practice


def test_gaps_top_five_by_size_with_templates():
    comps = [mc(f"m{i}", ours=10 + i, p25=1, p75=3) for i in range(7)]  # sizes grow with i
    comps = [c.__class__(**{**c.__dict__, "metric": m}) for c, m in zip(
        comps, ["flow.cycle_time", "pr.time_to_merge", "pr.time_to_first_review", "dora.recovery_time",
                "dora.change_failure_rate", "velocity.cv", "dora.deploy_frequency"])]
    comps[6].direction = "higher_better"
    comps[6].ours = -50.0  # far below P25 on a higher-is-better metric: capped, so it lands in the top 5
    comps.append(mc("commitment.say_do", 0.5, 0.6, 0.9, "higher_better", position="within"))
    comps.append(mc("estimation.signal_strength", 99, 1, 3, position="better"))
    out = gaps(comps)
    assert len(out) == 5
    sizes = [gap_size(next(c for c in comps if c.metric == g["metric"])) for g in out]
    assert sizes == sorted(sizes, reverse=True)
    top = out[0]
    assert set(top) == {"metric", "ours", "range", "top_quarter", "why", "practice"}
    assert (top["why"], top["practice"]) == PRACTICES[top["metric"]]
    assert top["range"] == {"p25": 1, "median": 2.0, "p75": 3}
    by_metric = {g["metric"]: g for g in out}
    assert by_metric["dora.deploy_frequency"]["top_quarter"] == 3  # higher is better: P75
    assert all(g["top_quarter"] == 1 for m, g in by_metric.items() if m != "dora.deploy_frequency")  # lower: P25
    assert all(g["metric"] not in ("commitment.say_do", "estimation.signal_strength") for g in out)


def test_gaps_higher_better_uses_p75_and_rounded():
    c = mc("commitment.say_do", 0.31, 0.5, 0.8, "higher_better")
    [g] = gaps([c])
    assert g["top_quarter"] == 0.8 and g["ours"] == 0.31


def test_gaps_degenerate_range_is_capped():
    degenerate = mc("pr.time_to_merge", 5.0, 0.0, 0.0)  # zero-width range: capped at GAP_CAP
    normal = mc("flow.cycle_time", 9.0, 1.0, 2.0)
    assert gap_size(degenerate) == GAP_CAP
    assert gap_size(normal) == 7.0
    assert [g["metric"] for g in gaps([normal, degenerate])] == ["pr.time_to_merge", "flow.cycle_time"]


def test_diverging_trends():
    worse_flat = mc("flow.cycle_time", 5, 1, 3, our_trend="up", company_trend="flat")      # lower-better, ours up
    worse_better = mc("pr.time_to_merge", 5, 1, 3, our_trend="up", company_trend="down")
    both_worse = mc("pr.time_to_first_review", 5, 1, 3, our_trend="up", company_trend="up")
    ours_fine = mc("dora.recovery_time", 5, 1, 3, our_trend="down", company_trend="flat")
    higher = mc("commitment.say_do", 5, 1, 3, "higher_better", our_trend="down", company_trend="up")
    no_company = mc("velocity.cv", 5, 1, 3, our_trend="up", company_trend=None)
    out = diverging([worse_flat, worse_better, both_worse, ours_fine, higher, no_company])
    assert [d["metric"] for d in out] == ["flow.cycle_time", "pr.time_to_merge", "commitment.say_do"]
    assert out[0] == {"metric": "flow.cycle_time", "area": "Delivery", "our_trend": "up",
                      "company_trend": "flat"}


# ------------------------------------------------------------------ the world


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("report")
    ours, cfg, teams = compare_world(6, NOW, {"t2": {"shared": True}, "t3": {"weeks": 8}, "t4": {"weeks": 9}, "t5": {"weeks": 7}}, root=root)
    data = root / "data"
    cc = load_compare(CONFIG, data)
    for t in cc.teams:
        t.label = LABELS.get(t.key)
        t.repos = [OTHER_REPO if r == REPO else r for r in t.repos] if t.key == "t4" else t.repos
    save_compare(cc, writable_compare_path(data))
    shutil.copytree(root / "ours", data, dirs_exist_ok=True)  # the CLI reads our store from <data>
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")

    calls = {"headcount": [], "values": [], "compute": 0, "team_values_out": [], "weekly_median": []}
    real_hc, real_tv, real_ct, real_cwm = (report_mod.comparison_headcount, report_mod.team_values,
                                           values_mod.compute_team, report_mod.company_weekly_median)

    def spy_hc(*a, **kw):
        calls["headcount"].append(kw)
        return real_hc(*a, **kw)

    def spy_tv(*a, **kw):
        out = real_tv(*a, **kw)
        calls["values"].append(kw)
        calls["team_values_out"].append(out)
        return out

    def spy_ct(ctx):
        calls["compute"] += 1
        return real_ct(ctx)

    def spy_cwm(*a, **kw):
        out = real_cwm(*a, **kw)
        calls["weekly_median"].append(out)
        return out

    mp = pytest.MonkeyPatch()
    mp.setattr(report_mod, "comparison_headcount", spy_hc)
    mp.setattr(report_mod, "team_values", spy_tv)
    mp.setattr(report_mod, "company_weekly_median", spy_cwm)
    mp.setattr(values_mod, "compute_team", spy_ct)
    rep = build_report(ours, data, CONFIG, cfg, NOW, [])
    mp.undo()
    return {"root": root, "ours": ours, "cfg": cfg, "data": data, "report": rep, "calls": calls}


def test_report_shape_and_sorted_keys(world):
    rep = world["report"]
    assert rep["status"] == "ok" and rep["team"] == world["cfg"].key
    assert rep["window_weeks"] == 12 and (rep["data_as_of"] is None or isinstance(rep["data_as_of"], str))
    assert {a["area"] for a in rep["areas"]} == {"Delivery", "Reliability", "Planning", "Estimation",
                                                 "Developer experience"}
    metrics = [m["metric"] for a in rep["areas"] for m in a["metrics"]]
    assert sorted(metrics) == sorted(COMPARED)
    assert isinstance(rep["gaps"], list) and isinstance(rep["diverging"], list)
    assert json.dumps(rep, sort_keys=True) == json.dumps(_sorted(rep), sort_keys=False)


def _sorted(o):
    if isinstance(o, dict):
        return {k: _sorted(o[k]) for k in sorted(o)}
    if isinstance(o, list):
        return [_sorted(x) for x in o]
    return o


def test_compute_team_once_per_team(world):
    assert world["calls"]["compute"] == 7  # six comparison teams plus ours


def test_headcount_and_values_get_the_same_arguments(world):
    hc, tv = world["calls"]["headcount"], world["calls"]["values"]
    assert [h["team_cfg"] for h in hc].count(world["cfg"]) == 1  # ours (Ruling C16), via our_values
    hc = [h for h in hc if h["team_cfg"] is not world["cfg"]]
    assert len(hc) == len(tv) == 6
    for h, v in zip(hc, tv):
        for name in ("team_cfg", "confirmed", "has_linear", "shared_repos"):
            assert name in h, name
        assert h["team_cfg"] is v["team_cfg"] or h["team_cfg"] == v["team_cfg"]
        assert (h["confirmed"], h["has_linear"], h["shared_repos"]) == \
               (v["confirmed"], v["has_linear"], v["shared_repos"])
    assert sorted((tuple(sorted(h["shared_repos"])), h["has_linear"]) for h in hc).count(((REPO,), True)) == 1


def test_report_has_no_team_keys_labels_or_values(world):
    text = json.dumps(world["report"], sort_keys=True)
    _assert_clean(text, world)


def _assert_clean(text, world):
    assert not re.search(r"\bt[0-9]+\b", text)
    for canary in (*LABELS.values(), OTHER_REPO, REPO, "example-org", "EXA-"):
        assert canary not in text, canary
    others = [v for out in world["calls"]["team_values_out"] for v in out]
    ours = {m["ours"] for a in world["report"]["areas"] for m in a["metrics"]}
    unrounded = [v.value for v in others if v.value is not None and round2(v.value) != v.value
                 and v.value not in ours]
    assert unrounded, "fixture must plant at least one unrounded other-team value"
    for x in unrounded:
        assert not _appears(repr(x), text) and not _appears(f"{x:.6g}", text), x
    for series in world["calls"]["weekly_median"]:
        for x in series:
            if x is not None and round2(x) != x and x not in ours:
                assert not _appears(repr(x), text), x
    for v in others:
        for x in v.weekly:
            if x is not None and round2(x) != x and x not in ours:
                assert not _appears(repr(x), text), x


def _appears(num: str, text: str) -> bool:
    return re.search(r"(?<![\d.])" + re.escape(num) + r"(?!\d)", text) is not None


def test_report_shows_only_rounded_company_values(world):
    for a in world["report"]["areas"]:
        for m in a["metrics"]:
            for k in ("p25", "median", "p75"):
                if m[k] is not None:
                    assert round2(m[k]) == m[k]
            assert "weekly" not in m and "values" not in m


# ------------------------------------------------------------------ disabled


def test_report_disabled_shows_ours_only(world, monkeypatch, tmp_path):
    data = tmp_path / "data"
    shutil.copytree(world["data"], data)
    cc = load_compare(CONFIG, data)
    save_compare(cc.model_copy(update={"enabled": False}), writable_compare_path(data))
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("compare data was read"))  # noqa: E731
    monkeypatch.setattr(report_mod, "compare_store", boom)
    monkeypatch.setattr(report_mod, "team_config_path", boom)
    rep = build_report(world["ours"], data, CONFIG, world["cfg"], NOW, [])
    assert set(rep) == {"status", "reason", "team", "ours"}
    assert rep["status"] == "disabled" and rep["reason"] == DISABLED_REASON
    assert [o["metric"] for o in rep["ours"]] == list(COMPARED)
    text = json.dumps(rep)
    assert "p25" not in text and "n_teams" not in text
    assert write_snapshot(world["ours"], data, CONFIG, world["cfg"], NOW, [])["status"] == "disabled"
    assert not world["ours"].load(CompareSnapshot)  # disabled wrote nothing (runs before the snapshot test)


def test_report_missing_config_is_disabled(world, tmp_path):
    rep = build_report(world["ours"], tmp_path / "nodata", CONFIG, world["cfg"], NOW, [])
    assert rep["status"] == "disabled" and not (tmp_path / "nodata").exists()


# ------------------------------------------------------------------ snapshot


def test_snapshot_idempotent_same_day(world):
    store = world["ours"]
    args = (store, world["data"], CONFIG, world["cfg"])
    first = write_snapshot(*args, NOW, [])
    assert first["status"] == "ok"
    write_snapshot(*args, NOW + timedelta(hours=3), [])
    [snap] = store.load(CompareSnapshot)
    assert snap.id == f"{world['cfg'].key}:{snap.day}" and snap.day == date(2026, 11, 24)
    assert snap.window_weeks == 12 and len(snap.comparisons) == len(COMPARED)
    assert snap.comparisons == [m for a in world["report"]["areas"] for m in a["metrics"]]
    write_snapshot(*args, NOW + timedelta(days=1), [])
    assert len(store.load(CompareSnapshot)) == 2
    text = "".join(p.read_text() for p in (store.root / "raw" / "em" / "compare_snapshots").glob("*.jsonl"))
    _assert_clean(text, world)


def test_snapshot_day_is_the_team_local_date(world):
    store = JsonlStore(world["root"] / "tz")
    late = datetime(2026, 11, 23, 23, 30, tzinfo=UTC)  # 00:30 on the 24th in Europe/Berlin
    write_snapshot(store, world["data"], CONFIG, world["cfg"], late, [])
    [snap] = store.load(CompareSnapshot)
    assert snap.day == date(2026, 11, 24) and snap.id.endswith(":2026-11-24")
    assert (store.root / "raw" / "em" / "compare_snapshots" / "2026-11.jsonl").exists()


# ------------------------------------------------------------------ CLI


def _cli(world, *args):
    return runner.invoke(app, ["compare", *args, "--config", str(CONFIG), "--data", str(world["data"]),
                               "--now", "2026-11-24T12:00:00Z"])


def test_cli_report_json_and_snapshot(world):
    r = _cli(world, "report", "--json")
    assert r.exit_code == 0, r.output
    assert r.output == json.dumps(json.loads(r.output), sort_keys=True) + "\n"
    assert json.loads(r.output)["status"] == "ok"
    _assert_clean(r.output, world)
    h = _cli(world, "report")
    assert h.exit_code == 0, h.output
    _assert_clean(h.output, world)
    s = _cli(world, "snapshot")
    assert s.exit_code == 0, s.output
    _assert_clean(s.output, world)
    assert _cli(world, "snapshot").exit_code == 0
    assert len(JsonlStore(world["data"]).load(CompareSnapshot)) == 1


def test_cli_disabled(world, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")
    r = runner.invoke(app, ["compare", "report", "--json", "--config", str(CONFIG), "--data", str(data),
                            "--now", "2026-11-24T12:00:00Z"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out["status"] == "disabled" and out["reason"] == DISABLED_REASON and "ours" in out
    assert not (data / "compare").exists()


# ------------------------------------------------------------------ dashboard


def test_dashboard_html_has_no_canaries(world, tmp_path):
    from em.health.page import build_model, render_html, render_json
    from test_health_page import FIXED_NOW, cat, cfg, synth_dashboard_store, team
    model = build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [],
                        learning=world["report"])
    html = render_html(model)
    assert "Learning" in html
    for canary in (*LABELS.values(), OTHER_REPO):
        assert canary not in html and canary not in render_json(model)
    assert not re.search(r"\bt[0-9]+\b", re.sub(r"<style>.*?</style>", "", html, flags=re.S))


def test_cli_dashboard_build_learning_only_when_enabled(world, tmp_path):
    out = tmp_path / "h.html"
    args = ["dashboard", "build", "--out", str(out), "--config", str(CONFIG), "--data", str(world["data"]),
            "--now", "2026-11-24T12:00:00Z"]
    assert runner.invoke(app, args).exit_code == 0
    html = out.read_text(encoding="utf-8")
    assert "Learning from other teams" in html
    for canary in (*LABELS.values(), OTHER_REPO):
        assert canary not in html
    # off: identical to a data dir with no compare config at all
    off, bare = tmp_path / "off", tmp_path / "bare"
    for d in (off, bare):
        shutil.copytree(world["data"], d)
    shutil.rmtree(bare / "compare")
    (bare / "config" / "compare.yaml").unlink()
    save_compare(load_compare(CONFIG, off).model_copy(update={"enabled": False}), writable_compare_path(off))
    outs = []
    for d in (off, bare):
        o = tmp_path / f"{d.name}.html"
        a = [*args]
        a[a.index(str(out))], a[a.index(str(world["data"]))] = str(o), str(d)
        assert runner.invoke(app, a).exit_code == 0
        outs.append(o.read_bytes())
    assert outs[0] == outs[1] and b"Learning from other teams" not in outs[0]


def test_cli_dashboard_build_survives_broken_compare_config(world, tmp_path):
    base = ["dashboard", "build", "--config", str(CONFIG), "--now", "2026-11-24T12:00:00Z"]
    bare, broken = tmp_path / "bare", tmp_path / "broken"
    for d in (bare, broken):
        shutil.copytree(world["data"], d)
    shutil.rmtree(bare / "compare")
    (bare / "config" / "compare.yaml").unlink()
    (broken / "config" / "compare.yaml").write_text("enabled: [unclosed\nteams: {", encoding="utf-8")
    outs = []
    for d in (bare, broken):
        o = tmp_path / f"{d.name}.html"
        r = runner.invoke(app, [*base, "--out", str(o), "--data", str(d)])
        assert r.exit_code == 0, r.output
        outs.append(o.read_bytes())
    assert outs[0] == outs[1]
    # invalid values (not just bad YAML) are also survived
    (broken / "config" / "compare.yaml").write_text("enabled: true\n", encoding="utf-8")
    r = runner.invoke(app, [*base, "--out", str(tmp_path / "x.html"), "--data", str(broken)])
    assert r.exit_code == 0 and (tmp_path / "x.html").read_bytes() == outs[0]
    # the warning is fixed text: a validation error quoting a private label never reaches stderr
    (broken / "config" / "compare.yaml").write_text(
        "teams:\n- key: t1\n  label: Zqx Secret Payroll Team\n  bogus_field: 1\n", encoding="utf-8")
    r = runner.invoke(app, [*base, "--out", str(tmp_path / "y.html"), "--data", str(broken)])
    assert r.exit_code == 0 and "learning view skipped" in r.output
    assert "Zqx" not in r.output and "bogus_field" not in r.output


# ------------------------------------------------------------------ one bad team, headcount, freshness


@pytest.fixture(scope="module")
def six(tmp_path_factory):
    """Six comparison teams that are identical copies of our own team."""
    root = tmp_path_factory.mktemp("six")
    ours, cfg, teams = compare_world(6, NOW, root=root)
    data = root / "data"
    shutil.copytree(root / "ours", data, dirs_exist_ok=True)
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")
    return {"data": data, "ours": ours, "cfg": cfg}


def _poison(data: Path, how: str) -> None:
    from em.compare.config import compare_store, team_config_path
    from em.model import Issue, IssueEvent, State
    if how == "unknown_state":
        st = compare_store(data, "t3")
        iss = st.load(Issue)[0]
        # a state of the team's own that its config does not map (S7: one with no State record,
        # e.g. another team's, is ignored instead)
        st.upsert([State(id="st-brand-new", team_id=iss.team_id, name="New", type="started"),
                   IssueEvent(id="ev-new", issue_id=iss.id, at=iss.created_at + timedelta(hours=1), kind="state",
                              from_value="st-brand-new", to_value=iss.state_id)])
    else:
        team_config_path(data, "t3").write_text("key: [unclosed\n", encoding="utf-8")


def _run(data: Path, *args):
    return runner.invoke(app, [*args, "--config", str(CONFIG), "--data", str(data), "--now", "2026-11-24T12:00:00Z"])


def test_identical_teams_are_within_including_throughput_per_engineer(six):
    rep = build_report(six["ours"], six["data"], CONFIG, six["cfg"], NOW, [])
    assert rep["excluded_teams"] == 0
    by = {m["metric"]: m for a in rep["areas"] for m in a["metrics"]}
    tpe = by["team.throughput_per_engineer"]
    assert tpe["status"] == "ok" and tpe["position"] == "within", tpe  # Ruling C16
    assert all(m["position"] == "within" for m in by.values() if m["status"] == "ok"), \
        {k: m["position"] for k, m in by.items()}
    assert rep["gaps"] == []


def test_our_comparison_throughput_uses_comparison_headcount(six, monkeypatch):
    calls = []
    real = report_mod.comparison_headcount

    def spy(ctx, weeks, **kw):
        calls.append(kw.get("team_cfg"))
        return real(ctx, weeks, **kw)

    monkeypatch.setattr(report_mod, "comparison_headcount", spy)
    build_report(six["ours"], six["data"], CONFIG, six["cfg"], NOW, [])
    assert six["cfg"] in calls  # ours, on our real team config, like the others


@pytest.mark.parametrize("how", ["unknown_state", "corrupt_yaml"])
def test_one_bad_team_never_breaks_report_vp_or_dashboard(six, tmp_path, how):
    data = tmp_path / "data"
    shutil.copytree(six["data"], data)
    _poison(data, how)
    r = _run(data, "compare", "report", "--json")
    assert r.exit_code == 0, r.output
    rep = json.loads(r.output)
    assert rep["status"] == "ok" and rep["excluded_teams"] == 1
    assert {m["n_teams"] for a in rep["areas"] for m in a["metrics"]} <= {None, 5}  # dropped from every range
    assert _run(data, "compare", "snapshot").exit_code == 0
    vp = tmp_path / "vp.html"
    r = _run(data, "compare", "build-vp", "--out", str(vp))
    assert r.exit_code == 0, r.output
    html = vp.read_text(encoding="utf-8")
    assert "1 team excluded (data error)" in html
    assert "st-brand-new" not in html and not re.search(r"\bt[0-9]+\b", re.sub(r"<style>.*?</style>", "", html, flags=re.S))
    d = tmp_path / "d.html"
    r = _run(data, "dashboard", "build", "--out", str(d))
    assert r.exit_code == 0, r.output
    assert "Learning from other teams" in d.read_text(encoding="utf-8")


def test_dashboard_survives_any_learning_error(six, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise KeyError("state 'st-x' is not in the team workflow config")

    monkeypatch.setattr(report_mod, "build_report", boom)
    d = tmp_path / "d.html"
    r = runner.invoke(app, ["dashboard", "build", "--out", str(d), "--config", str(CONFIG), "--data",
                            str(six["data"]), "--now", "2026-11-24T12:00:00Z"])
    assert r.exit_code == 0 and d.exists()
    assert "Learning from other teams" not in d.read_text(encoding="utf-8")


def test_company_data_as_of_is_the_oldest_included_team_and_feeds_freshness(six, tmp_path, monkeypatch):
    from em.compare.config import compare_store
    from em.compare.sync import LAST_SUCCESS_STATE
    data = tmp_path / "data"
    shutil.copytree(six["data"], data)
    times = {f"t{n}": datetime(2026, 11, 20 + n, 6, tzinfo=UTC) for n in range(1, 7)}
    for key, at in times.items():
        compare_store(data, key).write_state(LAST_SUCCESS_STATE, {"linear": at.isoformat(),
                                                                  "github": (at + timedelta(hours=1)).isoformat()})
    _poison(data, "corrupt_yaml")  # t3 is excluded, so the oldest included is t1
    seen = []
    real = report_mod.build_context

    def spy(store, team, catalogue, now, data_as_of, *a, **k):
        seen.append((store.root.name, dict(data_as_of)))
        return real(store, team, catalogue, now, data_as_of, *a, **k)

    monkeypatch.setattr(report_mod, "build_context", spy)
    rep = build_report(six["ours"], data, CONFIG, six["cfg"], NOW, [])
    assert rep["company_data_as_of"] == times["t1"].isoformat()
    fresh = dict(seen)
    assert fresh["t2"] == {"linear": times["t2"], "github": times["t2"] + timedelta(hours=1)}
    # with no record, the team counts as fresh now and adds nothing to the company date
    assert build_report(six["ours"], six["data"], CONFIG, six["cfg"], NOW, [])["company_data_as_of"] is None


# ------------------------------------------------------------------ learning view (spec §7.4)


def _learning_report():
    def m(metric, area, ours, p25, med, p75, position, direction="lower_better", **kw):
        return {"metric": metric, "area": area, "direction": direction, "ours": ours, "status": "ok", "p25": p25,
                "median": med, "p75": p75, "n_teams": 6, "position": position, "our_trend": None,
                "company_trend": None, "text": "", **kw}
    say_do = m("commitment.say_do", "Planning", 0.4567, 0.6, 0.7, 0.8, "worse", "higher_better")
    cycle = m("flow.cycle_time", "Delivery", 7.891, 3.1, 4.0, 5.2, "worse", our_trend="up", company_trend="flat")
    merge = m("pr.time_to_merge", "Developer experience", 12.34, 10.0, 12.0, 20.0, "within")
    nope = {**m("velocity.cv", "Planning", 0.3, None, None, None, None), "status": "not_enough_teams",
            "n_teams": None, "text": "fewer than 5 teams to compare"}
    return {"status": "ok", "team": "exa", "data_as_of": None, "company_data_as_of": "2026-11-24T05:00:00+00:00",
            "excluded_teams": 1, "window_weeks": 12,
            "areas": [{"area": "Delivery", "metrics": [cycle]}, {"area": "Planning", "metrics": [say_do, nope]},
                      {"area": "Developer experience", "metrics": [merge]}],
            "gaps": gaps([MetricComparison(**{k: v for k, v in x.items()}) for x in (cycle, say_do)]),
            "diverging": [{"metric": "flow.cycle_time", "area": "Delivery", "our_trend": "up",
                           "company_trend": "flat"}]}


def test_learning_view_shows_spec_content(tmp_path):
    from em.health.page import build_model, render_html
    from test_health_page import FIXED_NOW, cat, cfg, synth_dashboard_store, team
    html = render_html(build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [],
                                   learning=_learning_report()))
    start = html.index('<section class="learning">')
    sec = html[start:html.index("</section>", start)]
    # table: VP labels, catalogue units, fractions as %, 3 s.f. for ours, n_teams column, the window
    assert '<th scope="col" role="columnheader">Teams</th>' in sec and "Last 12 weeks" in sec
    assert "Say-do ratio" in sec and "45.7%" in sec and "60–80%" in sec
    assert "Cycle time" in sec and "7.89 days" in sec and "3.1–5.2 days" in sec
    assert "Needs attention" in sec and "Within range" in sec
    assert "commitment.say_do" not in sec and "0.4567" not in sec
    # gaps: ours, the range, "top-quarter teams: X", why and practice
    assert sec.count("top-quarter teams: ") == 2
    assert "top-quarter teams: 80%" in sec and "top-quarter teams: 3.1 days" in sec
    for metric in ("flow.cycle_time", "commitment.say_do"):
        why, practice = PRACTICES[metric]
        assert why in sec and practice in sec
    # diverging trends
    assert "Diverging trends" in sec and "Cycle time: ours rising, company flat" in sec
    assert "1 team excluded (data error)" in sec and "Company data as of 2026-11-24 06:00 CET" in sec
    assert LEARNING_FOOTER_6 in sec


LEARNING_FOOTER_6 = "Company range = middle half of 6 teams measured the same way. Teams are not named."


def test_learning_view_without_diverging_says_so(tmp_path):
    from em.health.page import build_model, render_html
    from test_health_page import FIXED_NOW, cat, cfg, synth_dashboard_store, team
    rep = {**_learning_report(), "diverging": [], "excluded_teams": 0, "company_data_as_of": None}
    html = render_html(build_model(synth_dashboard_store(tmp_path), team(), cfg(), cat(), FIXED_NOW, [],
                                   learning=rep))
    assert "Diverging trends" in html and "None in the window." in html
    assert "excluded" not in html and "Company data as of" not in html


# ------------------------------------------------------------------ reusing the day's snapshot


@pytest.fixture
def reuse_world(world, tmp_path, monkeypatch):
    """A private copy of the world with no snapshots, and a counter on compute_team."""
    data = tmp_path / "data"
    shutil.copytree(world["data"], data)
    shutil.rmtree(data / "raw" / "em" / "compare_snapshots", ignore_errors=True)
    count = {"compute": 0}
    real = values_mod.compute_team

    def spy(ctx):
        count["compute"] += 1
        return real(ctx)

    monkeypatch.setattr(values_mod, "compute_team", spy)
    return {**world, "data": data, "store": JsonlStore(data), "count": count}


def _args(w):
    return (w["store"], w["data"], CONFIG, w["cfg"])


def test_reuse_computes_no_team_and_equals_fresh(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    w["count"]["compute"] = 0
    reused = build_report(*_args(w), NOW, [])
    assert w["count"]["compute"] == 0
    assert reused == build_report(*_args(w), NOW, [], reuse=False)
    assert w["count"]["compute"] > 0
    assert json.dumps(reused, sort_keys=False) == json.dumps(build_report(*_args(w), NOW, [], reuse=False))
    _assert_clean(json.dumps(reused), w)


def test_snapshot_always_computes_and_adds_only_label_free_fields(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    first = w["count"]["compute"]
    write_snapshot(*_args(w), NOW, [])  # a rerun recomputes, it never reuses
    assert w["count"]["compute"] == 2 * first > 0
    [snap] = w["store"].load(CompareSnapshot)
    assert snap.excluded_teams == 0 and snap.gaps is not None and snap.diverging is not None
    assert snap.config_fingerprint and not re.search(r"t[0-9]", snap.config_fingerprint.replace("\n", ""))
    text = "".join(p.read_text() for p in (w["store"].root / "raw" / "em" / "compare_snapshots").glob("*.jsonl"))
    assert "company_weekly_median" not in text and "weekly" not in text
    _assert_clean(text, w)


def test_yesterdays_snapshot_is_not_reused(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW - timedelta(days=1), [])
    w["count"]["compute"] = 0
    build_report(*_args(w), NOW, [])
    assert w["count"]["compute"] > 0


def test_reuse_uses_the_team_local_day(reuse_world):
    w = reuse_world
    late = datetime(2026, 11, 23, 23, 30, tzinfo=UTC)  # already the 24th in Europe/Berlin
    write_snapshot(*_args(w), late, [])
    w["count"]["compute"] = 0
    build_report(*_args(w), NOW, [])  # NOW is the 24th as well
    assert w["count"]["compute"] == 0
    build_report(*_args(w), datetime(2026, 11, 23, 12, tzinfo=UTC), [])  # the 23rd: no snapshot
    assert w["count"]["compute"] > 0


def test_a_changed_window_is_not_reused(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    cc = load_compare(CONFIG, w["data"])
    save_compare(cc.model_copy(update={"window_weeks": 8}), writable_compare_path(w["data"]))
    w["count"]["compute"] = 0
    assert build_report(*_args(w), NOW, [])["window_weeks"] == 8
    assert w["count"]["compute"] > 0


@pytest.mark.parametrize("change", ["remove_team", "min_teams", "confirmed", "min_weeks", "shared_repos"])
def test_a_changed_compare_config_is_not_reused(reuse_world, change):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    cc = load_compare(CONFIG, w["data"])
    if change == "remove_team":
        cc.teams = cc.teams[:-1]
    elif change == "min_teams":
        cc = cc.model_copy(update={"min_teams": 6})
    elif change == "min_weeks":
        cc = cc.model_copy(update={"min_weeks_with_data": 5})
    elif change == "confirmed":
        cc.teams[0].confirmed = [*cc.teams[0].confirmed, "extra-section"]
    else:
        cc.teams[0].shared_repos = [cc.teams[0].repos[0]]
    save_compare(cc, writable_compare_path(w["data"]))
    w["count"]["compute"] = 0
    build_report(*_args(w), NOW, [])
    assert w["count"]["compute"] > 0


def test_a_changed_label_is_still_reused(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    cc = load_compare(CONFIG, w["data"])
    cc.teams[0].label = "SOMETHING-ELSE"
    save_compare(cc, writable_compare_path(w["data"]))
    w["count"]["compute"] = 0
    build_report(*_args(w), NOW, [])
    assert w["count"]["compute"] == 0


def test_an_old_snapshot_without_the_new_fields_is_not_reused(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    [path] = (w["store"].root / "raw" / "em" / "compare_snapshots").glob("*.jsonl")
    old = {k: v for k, v in json.loads(path.read_text().strip()).items()
           if k in {"id", "team", "day", "comparisons", "window_weeks"}}
    path.write_text(json.dumps(old) + "\n")
    w["count"]["compute"] = 0
    rep = build_report(*_args(w), NOW, [])
    assert rep["status"] == "ok" and w["count"]["compute"] > 0
    path.write_text("not json\n")  # an unreadable snapshot is not reused either
    assert build_report(*_args(w), NOW, [])["status"] == "ok"


def test_disabled_ignores_a_snapshot_and_reads_no_compare_data(reuse_world, monkeypatch):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    cc = load_compare(CONFIG, w["data"])
    save_compare(cc.model_copy(update={"enabled": False}), writable_compare_path(w["data"]))
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("compare data was read"))  # noqa: E731
    monkeypatch.setattr(report_mod, "compare_store", boom)
    monkeypatch.setattr(report_mod, "_reusable_snapshot", boom)
    rep = build_report(*_args(w), NOW, [])
    assert set(rep) == {"status", "reason", "team", "ours"} and rep["status"] == "disabled"


def test_cli_fresh_recomputes_and_default_reuses(reuse_world):
    w = reuse_world
    assert _cli(w, "snapshot").exit_code == 0
    w["count"]["compute"] = 0
    reused = _cli(w, "report", "--json")
    assert reused.exit_code == 0, reused.output
    assert w["count"]["compute"] == 0
    fresh = _cli(w, "report", "--json", "--fresh")
    assert fresh.exit_code == 0, fresh.output
    assert w["count"]["compute"] > 0
    assert fresh.output == reused.output
    assert _cli(w, "report").output == _cli(w, "report", "--fresh").output


def test_vp_page_and_learning_view_reuse_and_match_fresh(reuse_world):
    from em.compare.report import learning_report
    from em.compare.vp_page import build_vp, render_html
    w = reuse_world
    args = (*_args(w), NOW, [])
    fresh_vp = build_vp(*args)
    fresh_learning = learning_report(*args)
    write_snapshot(*_args(w), NOW, [])
    w["count"]["compute"] = 0
    vp, learning = build_vp(*args), learning_report(*args)
    assert w["count"]["compute"] == 0
    assert vp == fresh_vp and learning == fresh_learning
    assert render_html(vp.model_dump()) == render_html(fresh_vp.model_dump())


# ------------------------------------------------------------------ the fingerprint notices config edits


def _rebuilds(w, *, team=None, config=CONFIG, holidays=()) -> bool:
    w["count"]["compute"] = 0
    build_report(w["store"], w["data"], config, team or w["cfg"], NOW, list(holidays))
    return w["count"]["compute"] > 0


def test_unchanged_config_is_reused_from_a_copied_config_dir(reuse_world, tmp_path):
    w = reuse_world
    config = tmp_path / "config"
    shutil.copytree(CONFIG, config)
    write_snapshot(w["store"], w["data"], config, w["cfg"], NOW, [])
    assert not _rebuilds(w, config=config)


def test_an_edited_team_config_is_recomputed(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    assert not _rebuilds(w)
    edited = w["cfg"].model_copy(update={"timezone": "Europe/London"})
    assert _rebuilds(w, team=edited)
    rep = build_report(w["store"], w["data"], CONFIG, edited, NOW, [])
    assert rep == build_report(w["store"], w["data"], CONFIG, edited, NOW, [], reuse=False)


def test_edited_holidays_are_recomputed(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    assert _rebuilds(w, holidays=[date(2026, 11, 20)])


@pytest.mark.parametrize("edit", ["catalogue", "after_hours"])
def test_an_edited_config_file_is_recomputed(reuse_world, tmp_path, edit):
    w = reuse_world
    config = tmp_path / "config"
    shutil.copytree(CONFIG, config)
    write_snapshot(w["store"], w["data"], config, w["cfg"], NOW, [])
    if edit == "catalogue":
        p = config / "metrics.yaml"
        p.write_text(p.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    else:
        p = config / "health.yaml"
        p.write_text(p.read_text(encoding="utf-8") + "\nafter_hours:\n  start: \"07:00\"\n  end: \"18:00\"\n",
                     encoding="utf-8")
    assert _rebuilds(w, config=config)


def test_an_edited_comparison_team_yaml_is_recomputed(reuse_world):
    from em.compare.config import team_config_path
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    key = load_compare(CONFIG, w["data"]).teams[0].key
    p = team_config_path(w["data"], key)
    p.write_text(p.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    assert _rebuilds(w)


def test_a_new_snapshot_version_is_recomputed(reuse_world, monkeypatch):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    monkeypatch.setattr(report_mod, "SNAPSHOT_VERSION", report_mod.SNAPSHOT_VERSION + 1)
    assert _rebuilds(w)


def test_fingerprint_names_no_team_or_label(reuse_world):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])
    [snap] = w["store"].load(CompareSnapshot)
    assert re.fullmatch(r"[0-9a-f]{16}", snap.config_fingerprint)


def test_an_unexpected_error_reading_the_snapshot_is_not_swallowed(reuse_world, monkeypatch):
    w = reuse_world
    write_snapshot(*_args(w), NOW, [])

    def broken(*a, **k):
        raise RuntimeError("a bug, not a bad snapshot")

    monkeypatch.setattr(JsonlStore, "get", broken)
    with pytest.raises(RuntimeError):
        build_report(*_args(w), NOW, [])


def test_text_report_shows_excluded_count_and_data_dates(six, tmp_path):
    import shutil
    data = tmp_path / "data"
    shutil.copytree(six["data"], data)
    from em.compare.config import compare_store
    from em.compare.sync import LAST_SUCCESS_STATE
    for n in range(1, 7):
        at = datetime(2026, 11, 20 + n, 6, tzinfo=UTC)
        compare_store(data, f"t{n}").write_state(LAST_SUCCESS_STATE, {"linear": at.isoformat(),
                                                                      "github": at.isoformat()})
    _poison(data, "corrupt_yaml")
    rep = json.loads(_run(data, "compare", "report", "--json").output)
    assert rep["excluded_teams"] == 1
    text = _run(data, "compare", "report").output
    assert "1 team excluded (data error)" in text
    assert rep["company_data_as_of"]
    assert f"company data as of {rep['company_data_as_of']}" in text
    assert ("data as of" in text.replace("company data as of", "")) == bool(rep["data_as_of"])
    if rep["data_as_of"]:
        assert f"data as of {rep['data_as_of']}" in text
