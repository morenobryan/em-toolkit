import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from em.cli import app
from em.config import load_catalogue
from em.health.config import load_health, topic_slug

ROOT = Path(__file__).resolve().parent.parent
HEALTH = ROOT / "config" / "health.yaml"
runner = CliRunner()


def catalogue():
    return load_catalogue(ROOT / "config" / "metrics.yaml")


def mutated(tmp_path, fn):
    raw = yaml.safe_load(HEALTH.read_text())
    fn(raw)
    p = tmp_path / "health.yaml"
    p.write_text(yaml.safe_dump(raw))
    return p


def test_health_yaml_loads_and_areas_fixed():
    h = load_health(HEALTH, catalogue())
    assert [a.name for a in sorted(h.areas, key=lambda a: a.order)] == [
        "Delivery", "Reliability", "Planning", "Follow-through", "Wellbeing", "Developer experience", "Culture"]
    assert h.health_check_topics == ["Easy to release", "Health of codebase", "Suitable process", "Fun",
                                     "Sustainable pace", "Teamwork", "Support", "Mission", "Pawns or players"]
    assert h.slots == ["08:07", "10:07", "12:07", "14:07", "16:07", "18:07"]
    assert h.health_check_max_age_days == 45 and h.stale_missed_slots == 2


def test_culture_topics_mapping():
    h = load_health(HEALTH, catalogue())
    culture = next(a for a in h.areas if a.id == "culture")
    assert [m.id for m in culture.metrics] == [
        "health_check.teamwork", "health_check.support", "health_check.mission", "health_check.pawns_or_players"]


def test_roles_and_thresholds():
    h = load_health(HEALTH, catalogue())
    ft = next(a for a in h.areas if a.id == "follow_through")
    assert [(m.id, m.role, m.red_above, m.yellow_above) for m in ft.metrics] == [
        ("followthrough.overdue_items", "threshold", 5, 0),
        ("followthrough.stale_retro_tickets", "threshold", 5, 0)]
    rel = {m.id: m.role for m in next(a for a in h.areas if a.id == "reliability").metrics}
    assert rel["dora.rework_rate"] == "signal" and rel["dora.deploy_frequency"] == "band"


def test_topic_slug():
    assert topic_slug("Pawns or players") == "pawns_or_players"


def test_unknown_metric_rejected(tmp_path):
    p = mutated(tmp_path, lambda r: r["areas"][0]["metrics"].append(
        {"id": "flow.nope", "direction": "higher_better", "role": "signal"}))
    with pytest.raises(ValueError):
        load_health(p, catalogue())


def test_unknown_health_check_topic_rejected(tmp_path):
    p = mutated(tmp_path, lambda r: r["areas"][-1]["metrics"].append(
        {"id": "health_check.bogus", "direction": "higher_better", "role": "health_check"}))
    with pytest.raises(ValueError):
        load_health(p, catalogue())


def test_duplicate_area_order_rejected(tmp_path):
    p = mutated(tmp_path, lambda r: r["areas"][1].__setitem__("order", r["areas"][0]["order"]))
    with pytest.raises(ValueError):
        load_health(p, catalogue())


def test_set_url_writes_data_repo_only(tmp_path):
    code_before = HEALTH.read_text()
    r = runner.invoke(app, ["dashboard", "set-url", "https://claude.ai/artifact/x", "--config", "config",
                            "--data", str(tmp_path / "data")])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "data/config/dashboard.yaml").read_text().count("claude.ai/artifact/x") == 1
    assert HEALTH.read_text() == code_before


def test_show_config_json(tmp_path):
    d = ["--config", str(ROOT / "config"), "--data", str(tmp_path / "data")]
    out = json.loads(runner.invoke(app, ["dashboard", "show-config", "--json", *d]).stdout)
    assert out["dashboard"]["artifact_url"] is None and len(out["health"]["areas"]) == 7
    runner.invoke(app, ["dashboard", "set-url", "https://claude.ai/artifact/y", *d])
    out = json.loads(runner.invoke(app, ["dashboard", "show-config", "--json", *d]).stdout)
    assert out["dashboard"]["artifact_url"] == "https://claude.ai/artifact/y"


def test_set_republish_and_setters_merge(tmp_path):
    d = ["--config", str(ROOT / "config"), "--data", str(tmp_path / "data")]

    def show():
        return json.loads(runner.invoke(app, ["dashboard", "show-config", "--json", *d]).stdout)["dashboard"]

    assert show() == {"artifact_url": None, "republish": "auto"}
    assert runner.invoke(app, ["dashboard", "set-republish", "manual", *d]).exit_code == 0
    assert runner.invoke(app, ["dashboard", "set-url", "https://claude.ai/artifact/z", *d]).exit_code == 0
    assert show() == {"artifact_url": "https://claude.ai/artifact/z", "republish": "manual"}
    assert runner.invoke(app, ["dashboard", "set-republish", "auto", *d]).exit_code == 0
    assert show() == {"artifact_url": "https://claude.ai/artifact/z", "republish": "auto"}


def test_set_republish_rejects_other_values(tmp_path):
    r = runner.invoke(app, ["dashboard", "set-republish", "never", "--config", str(ROOT / "config"),
                            "--data", str(tmp_path / "data")])
    assert r.exit_code != 0
    assert not (tmp_path / "data/config/dashboard.yaml").exists()


# ------------------------------------------------- A4: after-hours window from health.yaml


def test_load_after_hours_defaults_and_config(tmp_path):
    from datetime import time

    from em.health.config import load_after_hours
    assert load_after_hours(tmp_path) == (time(8), time(19))  # no health.yaml
    shifted = mutated(tmp_path, lambda r: r.update(after_hours={"start": "07:30", "end": "18:00"}))
    assert load_after_hours(shifted.parent) == (time(7, 30), time(18))


@pytest.mark.parametrize("hours", [{"start": "19:00", "end": "08:00"}, {"start": "8am", "end": "19:00"}])
def test_bad_after_hours_rejected(tmp_path, hours):
    p = mutated(tmp_path, lambda r: r.update(after_hours=hours))
    with pytest.raises(ValueError):
        load_health(p, catalogue())


def test_pipeline_and_cli_compute_use_configured_hours(tmp_path, monkeypatch):
    from datetime import time

    import em.cli as cli_mod
    import em.pipeline as pipeline_mod
    from test_pipeline import synth_config_dir

    config = synth_config_dir(tmp_path)
    raw = yaml.safe_load((config / "health.yaml").read_text())
    raw["after_hours"] = {"start": "07:00", "end": "18:30"}
    (config / "health.yaml").write_text(yaml.safe_dump(raw))
    seen = []

    def fake(*a, **k):
        seen.append(k.get("after_hours"))
        raise RuntimeError("stop")

    monkeypatch.setattr(pipeline_mod, "compute_all", fake)
    with pytest.raises(RuntimeError):
        pipeline_mod.run(config, tmp_path / "data", __import__("conftest").NOW, None, None)
    monkeypatch.setattr(cli_mod, "compute_all", fake)
    runner.invoke(app, ["compute", "--config", str(config), "--data", str(tmp_path / "data")])
    assert seen == [(time(7), time(18, 30))] * 2


def _set_metric(mid, **kw):
    def fn(raw):
        for area in raw["areas"]:
            for m in area["metrics"]:
                if m["id"] == mid:
                    m.update(kw)
                    for k, v in kw.items():
                        if v is None:
                            m.pop(k)
    return fn


def test_threshold_needs_a_limit_and_lower_better(tmp_path):
    no_limit = mutated(tmp_path, _set_metric("followthrough.overdue_items", red_above=None, yellow_above=None))
    with pytest.raises(ValueError, match="at least one limit"):
        load_health(no_limit, catalogue())
    higher = mutated(tmp_path, _set_metric("followthrough.overdue_items", direction="higher_better"))
    with pytest.raises(ValueError, match="lower_better"):
        load_health(higher, catalogue())
