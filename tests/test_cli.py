import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import yaml
from typer.testing import CliRunner

import em.cli as cli
from conftest import NOW
from em.cli import app
from em.config import load_team, save_team
from em.runlog import RunRecord, append_run
from em.sources import SyncResult
from em.store.jsonl import JsonlStore
from fixtures.synth import synth_config, synth_store

ROOT = Path(__file__).resolve().parent.parent
runner = CliRunner()


def setup(tmp_path: Path, with_data: bool = True):
    config = tmp_path / "config"
    shutil.copytree(ROOT / "config", config)
    (config / "teams" / "example.yaml").unlink()
    save_team(synth_config(), config / "teams" / "exa.yaml")
    data = tmp_path / "data"
    if with_data:
        store = synth_store(data)
        append_run(store, RunRecord("r0", NOW, NOW, "ok", {"linear": SyncResult("linear", True),
                                                          "github": SyncResult("github", True)}, 0, []))
    return config, data


def args(config, data, *a):
    return [*a, "--config", str(config), "--data", str(data)]


def test_cli_query_json(tmp_path):
    config, data = setup(tmp_path)
    r = runner.invoke(app, args(config, data, "compute", "--now", NOW.isoformat()))
    assert r.exit_code == 0, r.output
    out = runner.invoke(app, args(config, data, "query", "flow.throughput", "--last", "2", "--json"))
    assert out.exit_code == 0, out.output
    rows = json.loads(out.stdout)
    assert len(rows) == 2 and all(x["metric_id"] == "flow.throughput" for x in rows)
    assert rows[0]["period"] < rows[1]["period"] and "n" in rows[0] and "data_as_of" in rows[0]


def test_cli_query_describe_and_list(tmp_path):
    config, data = setup(tmp_path, with_data=False)
    d = json.loads(runner.invoke(app, args(config, data, "query", "flow.throughput", "--describe", "--json")).stdout)
    assert d["unit"] == "count" and d["min_n"] == 0 and d["requires"] == ["workflow"]
    assert {"definition", "formula", "method_version"} <= set(d)
    lst = json.loads(runner.invoke(app, args(config, data, "query", "--list", "--json")).stdout)
    assert "flow.throughput" in [m["id"] for m in lst]
    human = runner.invoke(app, args(config, data, "query", "--list"))
    assert "flow.throughput" in human.stdout


def test_cli_query_exposes_cross_team_safe_and_area(tmp_path):
    # final finding 10: skills must be able to tell which metrics may be compared across teams.
    config, data = setup(tmp_path, with_data=False)
    d = json.loads(runner.invoke(app, args(config, data, "query", "dora.deploy_frequency", "--describe", "--json")).stdout)
    assert d["cross_team_safe"] is True and d["area"] == "dora"
    lst = {m["id"]: m for m in json.loads(runner.invoke(app, args(config, data, "query", "--list", "--json")).stdout)}
    assert all(isinstance(m["cross_team_safe"], bool) and m["area"] for m in lst.values())
    assert lst["dora.deploy_frequency"]["cross_team_safe"] is True
    assert any(not m["cross_team_safe"] for m in lst.values())


def test_metrics_skill_names_cross_team_safe_and_insufficient_data_reading():
    # final findings 10, 11
    t = (Path(__file__).resolve().parent.parent / "skills/em-metrics/SKILL.md").read_text()
    assert "cross_team_safe" in t
    assert "value is real" in t and "control limits" in t


def test_cli_baseline_reset_appends_process_change(tmp_path):
    config, data = setup(tmp_path, with_data=False)
    r = runner.invoke(app, args(config, data, "baseline", "reset", "--metric", "all", "--from", "2027-02-01",
                                "--note", "1-week cycles"))
    assert r.exit_code == 0, r.output
    pc = load_team(config / "teams" / "exa.yaml").process_changes[-1]
    assert pc.date == date(2027, 2, 1) and pc.note == "1-week cycles" and pc.metrics == "all"
    assert not pc.proposed


def test_cli_baseline_reset_single_metric_and_series_start(tmp_path):
    config, data = setup(tmp_path, with_data=False)
    store = JsonlStore(data)
    store.write_state("series_start", {"EXA": {"flow": "2026-W40", "pr": "2026-W40"}})
    r = runner.invoke(app, args(config, data, "baseline", "reset", "--metric", "flow.throughput",
                                "--from", "2026-11-02", "--note", "n", "--team", "EXA", "--series-start"))
    assert r.exit_code == 0, r.output
    assert load_team(config / "teams" / "exa.yaml").process_changes[-1].metrics == ["flow.throughput"]
    s = store.read_state("series_start")["EXA"]
    assert s["flow"] == "2026-W45" and s["pr"] == "2026-W45" and s["estimation"] == "2026-W45"
    assert "series-start" in runner.invoke(app, ["baseline", "reset", "--help"]).stdout


def test_cli_baseline_reset_rejects_unknown_metric(tmp_path):
    config, data = setup(tmp_path, with_data=False)
    r = runner.invoke(app, args(config, data, "baseline", "reset", "--metric", "nope.x", "--from",
                                "2027-02-01", "--note", "n"))
    assert r.exit_code != 0
    assert load_team(config / "teams" / "exa.yaml").process_changes == []


def test_cli_config_status_and_set_status(tmp_path):
    config, data = setup(tmp_path, with_data=False)
    r = json.loads(runner.invoke(app, args(config, data, "config", "status", "--json")).stdout)
    assert r["EXA"]["workflow"] == "confirmed" and set(r["EXA"]) >= {"estimates", "people", "repos"}
    out = runner.invoke(app, args(config, data, "config", "set-status", "workflow", "needs_review", "--team", "EXA"))
    assert out.exit_code == 0, out.output
    assert load_team(config / "teams" / "exa.yaml").workflow.review.status == "needs_review"
    out = runner.invoke(app, args(config, data, "config", "set-status", "people", "needs_review",
                                  "--team", "EXA", "--entry", "ada"))
    assert out.exit_code == 0, out.output
    t = load_team(config / "teams" / "exa.yaml")
    assert [p.review.status for p in t.people if p.id == "ada"] == ["needs_review"]
    assert all(p.review.status == "confirmed" for p in t.people if p.id != "ada")
    bad = runner.invoke(app, args(config, data, "config", "set-status", "people", "needs_review",
                                  "--team", "EXA", "--entry", "zzz"))
    assert bad.exit_code != 0


def test_cli_config_timezone_status_and_set_status(tmp_path):
    config, data = setup(tmp_path, with_data=False)
    path = config / "teams" / "exa.yaml"
    t = load_team(path)
    t.timezone_review.status = "needs_review"
    save_team(t, path)
    r = json.loads(runner.invoke(app, args(config, data, "config", "status", "--json")).stdout)
    assert r["EXA"]["timezone"] == "needs_review"
    out = runner.invoke(app, args(config, data, "config", "set-status", "timezone", "confirmed", "--team", "EXA"))
    assert out.exit_code == 0, out.output
    assert load_team(path).timezone_review.status == "confirmed"
    r = json.loads(runner.invoke(app, args(config, data, "config", "status", "--json")).stdout)
    assert r["EXA"]["timezone"] == "confirmed"


def test_cli_forecast_how_many_and_when(tmp_path):
    config, data = setup(tmp_path)
    now = ["--now", NOW.isoformat()]
    r = runner.invoke(app, args(config, data, "forecast", "how-many", "--weeks", "4", "--unit", "items",
                                "--json", *now))
    assert r.exit_code == 0, r.output
    f = json.loads(r.stdout)["EXA"]
    assert f["p95"] <= f["p85"] <= f["p50"]
    w = runner.invoke(app, args(config, data, "forecast", "when", "--target", "20", "--unit", "items",
                                "--team", "EXA", "--json", *now))
    assert w.exit_code == 0, w.output
    g = json.loads(w.stdout)["EXA"]
    assert g["p50"] <= g["p85"] <= g["p95"]


def test_cli_ramp_fit_not_enough_joiners_writes_nothing(tmp_path, monkeypatch):
    config, data = setup(tmp_path)
    path = config / "teams" / "exa.yaml"
    before = path.read_text()
    monkeypatch.setattr(cli, "fit_ramp_curve", lambda team, completions, **kw: None)
    r = runner.invoke(app, args(config, data, "ramp", "fit", "--write", "--now", NOW.isoformat()))
    assert r.exit_code == 0 and "not enough joiners" in r.stdout
    assert path.read_text() == before


def test_cli_ramp_fit_writes_only_with_flag(tmp_path, monkeypatch):
    config, data = setup(tmp_path)
    path = config / "teams" / "exa.yaml"
    seen = {}

    def fake(team, completions, **kw):
        seen["c"] = completions
        return [0.1, 0.3, 0.5, 0.7, 0.9, 1.0]

    monkeypatch.setattr(cli, "fit_ramp_curve", fake)
    now = ["--now", NOW.isoformat()]
    r = runner.invoke(app, args(config, data, "ramp", "fit", *now))
    assert r.exit_code == 0 and load_team(path).ramp.curve == "assumed"
    assert seen["c"] and all(isinstance(d, date) for _, d in seen["c"])
    assert {pid for pid, _ in seen["c"]} <= {p.id for p in load_team(path).people}
    r = runner.invoke(app, args(config, data, "ramp", "fit", "--write", *now))
    t = load_team(path)
    assert r.exit_code == 0 and t.ramp.curve == "fitted" and t.ramp.fitted == [0.1, 0.3, 0.5, 0.7, 0.9, 1.0]


def test_cli_run_exit_codes(tmp_path, monkeypatch):
    config, data = setup(tmp_path, with_data=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("LINEAR_API_KEY", raising=False)
    r = runner.invoke(app, args(config, data, "run", "--json", "--now", NOW.isoformat()))
    assert r.exit_code == 1
    out = json.loads(r.stdout)
    assert out["status"] == "failed" and out["sources"]["github"]["error"] == "missing token"


def test_cli_sync_unknown_source(tmp_path):
    config, data = setup(tmp_path, with_data=False)
    r = runner.invoke(app, args(config, data, "sync", "--source", "jira"))
    assert r.exit_code != 0


def test_cli_data_pull_push(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "nogitconfig"))
    for k, v in (("NAME", "T"), ("EMAIL", "t@example.com")):
        monkeypatch.setenv(f"GIT_AUTHOR_{k}", v)
        monkeypatch.setenv(f"GIT_COMMITTER_{k}", v)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
    config, data = setup(tmp_path, with_data=False)
    (config / "storage.yaml").write_text(yaml.safe_dump({"owner": "o", "repo": "r"}))
    monkeypatch.setenv("EM_DATA_REMOTE", str(remote))  # test-only override of the remote url
    r = runner.invoke(app, args(config, data, "data", "pull"))
    assert r.exit_code == 0, r.output
    (data / "f.txt").write_text("1")
    r = runner.invoke(app, args(config, data, "data", "push", "-m", "msg"))
    assert r.exit_code == 0, r.output
    listing = subprocess.run(["git", "ls-tree", "-r", "--name-only", "claude/data"], cwd=remote,
                             capture_output=True, text=True).stdout
    assert "f.txt" in listing
