"""Shared publish settings: YAML shapes keep their key order, and set-url/set-republish keep their output."""

import json

import yaml
from typer.testing import CliRunner

from em.cli import app
from em.compare.config import CompareConfig, VpPage
from em.dashboard_config import DashboardConfig
from em.plan.config import PlanningConfig
from em.publish import PublishSettings

runner = CliRunner()


def test_yaml_key_order_is_unchanged():
    assert list(DashboardConfig().model_dump()) == ["artifact_url", "republish"]
    assert list(PlanningConfig().model_dump()) == ["projects", "flags", "update", "artifact_url", "republish"]
    assert list(VpPage().model_dump()) == ["artifact_url", "republish", "focus"]
    assert list(CompareConfig().model_dump()) == [
        "enabled", "approved_on", "approval_note", "min_teams", "window_weeks", "min_weeks_with_data",
        "teams", "vp_page"]


def test_every_publisher_inherits_the_settings():
    for cls in (DashboardConfig, PlanningConfig, VpPage):
        assert issubclass(cls, PublishSettings)


def _run(tmp_path, feature, *args):
    return runner.invoke(app, [feature, *args, "--config", "config", "--data", str(tmp_path / "data")])


def test_dashboard_and_plan_commands(tmp_path):
    for feature in ("dashboard", "plan"):
        r = _run(tmp_path, feature, "set-url", " https://x.test/a ")
        assert (r.exit_code, r.output) == (0, "artifact_url:  https://x.test/a \n")
        r = _run(tmp_path, feature, "set-republish", "manual")
        assert (r.exit_code, r.output) == (0, "republish: manual\n")
        r = _run(tmp_path, feature, "set-republish", "never")
        assert r.exit_code == 1 and "mode must be auto or manual" in r.output
    assert yaml.safe_load((tmp_path / "data/config/dashboard.yaml").read_text()) == {
        "artifact_url": " https://x.test/a ", "republish": "manual"}
    assert list(yaml.safe_load((tmp_path / "data/config/planning.yaml").read_text())) == [
        "projects", "flags", "update", "artifact_url", "republish"]


def test_compare_commands_keep_their_own_behaviour(tmp_path):
    r = _run(tmp_path, "compare", "set-url", " https://x.test/a ")
    assert (r.exit_code, r.output) == (0, "vp page url set\n")
    r = _run(tmp_path, "compare", "set-republish", "manual")
    assert (r.exit_code, r.output) == (0, "republish: manual\n")
    assert _run(tmp_path, "compare", "set-republish", "never").exit_code == 1
    raw = yaml.safe_load((tmp_path / "data/config/compare.yaml").read_text())
    assert raw["vp_page"] == {"artifact_url": "https://x.test/a", "republish": "manual", "focus": []}
    out = json.loads(_run(tmp_path, "compare", "status", "--json").output)
    assert out["vp_page"] == {"artifact_url": "https://x.test/a", "republish": "manual"}


def test_publish_settings_module_has_no_cli():
    import ast
    import inspect

    import em.publish
    tree = ast.parse(inspect.getsource(em.publish))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "typer" not in imported
    assert not hasattr(em.publish, "add_publish_commands")


def test_the_command_factory_takes_only_the_shared_knobs():
    import inspect

    from em.cliutil import add_publish_commands
    assert list(inspect.signature(add_publish_commands).parameters) == [
        "app", "load", "save", "url_doc", "republish_doc"]
