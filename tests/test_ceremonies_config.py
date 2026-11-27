import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from em.ceremonies.config import CAPABILITY_KEYS, CeremoniesConfig, ceremonies_path, load_ceremonies
from em.cli import app

MIN = "team: exa\nbryan_email: b@example.com\ntimezone: Europe/Berlin\n"


def write_minimal(p: Path) -> None:
    p.write_text(MIN)


def test_example_loads_with_defaults():
    c = load_ceremonies(Path("config/ceremonies.example.yaml"))
    assert c.nudges.daily_overdue_working_days == 2 and c.nudges.max_nudges_per_person_per_day == 2
    assert c.capture.first_try_minutes == 15 and c.evidence_max_chars == 200 and c.text_max_chars == 300
    assert set(c.capabilities) == set(CAPABILITY_KEYS) and set(c.capabilities.values()) == {"unknown"}


def test_unknown_key_rejected(tmp_path):
    (tmp_path / "c.yaml").write_text(MIN + "nudgs: {}\n")
    with pytest.raises(ValidationError):
        load_ceremonies(tmp_path / "c.yaml")


def test_data_repo_path_takes_precedence(tmp_path):
    (tmp_path / "data/config").mkdir(parents=True)
    write_minimal(tmp_path / "data/config/ceremonies.yaml")
    assert ceremonies_path(Path("config"), tmp_path / "data") == tmp_path / "data/config/ceremonies.yaml"
    assert ceremonies_path(Path("config"), tmp_path / "none") == Path("config/ceremonies.example.yaml")


def test_real_config_is_gitignored():
    assert subprocess.run(["git", "check-ignore", "-q", "config/ceremonies.yaml"]).returncode == 0
    assert subprocess.run(["git", "check-ignore", "-q", "config/ceremonies.example.yaml"]).returncode == 1


def test_cli_set_capability_round_trip(tmp_path):
    (tmp_path / "data/config").mkdir(parents=True)
    p = tmp_path / "data/config/ceremonies.yaml"
    write_minimal(p)
    args = ["--config", "config", "--data", str(tmp_path / "data")]
    r = CliRunner().invoke(app, ["ceremonies", "set-capability", "notion_todo_blocks", "ok", *args])
    assert r.exit_code == 0, r.output
    assert load_ceremonies(p).capabilities["notion_todo_blocks"] == "ok"
    r = CliRunner().invoke(app, ["ceremonies", "show", "--json", *args])
    assert json.loads(r.output)["capabilities"]["notion_todo_blocks"] == "ok"
    bad = CliRunner().invoke(app, ["ceremonies", "set-capability", "nope", "ok", *args])
    assert bad.exit_code == 1


def test_set_capability_never_touches_example(tmp_path):
    cfgdir = tmp_path / "config"
    cfgdir.mkdir()
    ex = cfgdir / "ceremonies.example.yaml"
    ex.write_text(Path("config/ceremonies.example.yaml").read_text())
    before = ex.read_bytes()
    data = tmp_path / "data"
    data.mkdir()
    r = CliRunner().invoke(app, ["ceremonies", "set-capability", "gmail_send", "ok",
                                 "--config", str(cfgdir), "--data", str(data)])
    assert r.exit_code == 0, r.output
    assert ex.read_bytes() == before
    assert load_ceremonies(data / "config/ceremonies.yaml").capabilities["gmail_send"] == "ok"
    s = CliRunner().invoke(app, ["ceremonies", "show", "--config", str(cfgdir), "--data", str(data)])
    assert s.output.splitlines()[0].startswith("# read ") and "data repo" in s.output.splitlines()[0]


def test_save_is_byte_stable(tmp_path):
    from em.ceremonies.config import save_ceremonies
    c = load_ceremonies(Path("config/ceremonies.example.yaml"))
    p = tmp_path / "a.yaml"
    save_ceremonies(c, p)
    first = p.read_bytes()
    save_ceremonies(load_ceremonies(p), p)
    assert p.read_bytes() == first


def _setup_dirs(tmp_path):
    cfgdir = tmp_path / "config"
    cfgdir.mkdir()
    ex = cfgdir / "ceremonies.example.yaml"
    ex.write_text(Path("config/ceremonies.example.yaml").read_text())
    data = tmp_path / "data"
    data.mkdir()
    return cfgdir, ex, data, ["--config", str(cfgdir), "--data", str(data)]


def test_set_notion_and_parent_write_data_repo_only(tmp_path):
    cfgdir, ex, data, args = _setup_dirs(tmp_path)
    before = ex.read_bytes()
    run = lambda *a: CliRunner().invoke(app, ["ceremonies", *a, *args])  # noqa: E731
    assert run("set-notion", "action_items", "db1").exit_code == 0
    assert run("set-notion", "template_id", "tpl").exit_code == 0
    assert run("set-parent", "alex", "page9").exit_code == 0
    cfg = load_ceremonies(data / "config/ceremonies.yaml")
    assert cfg.notion.action_items == "db1" and cfg.notion.template_id == "tpl"
    assert cfg.notion.person_parent_pages == {"alex": "page9"}
    assert ex.read_bytes() == before


def test_set_notion_rejects_unknown_key(tmp_path):
    _, _, data, args = _setup_dirs(tmp_path)
    for key in ("nope", "person_parent_pages"):
        r = CliRunner().invoke(app, ["ceremonies", "set-notion", key, "x", *args])
        assert r.exit_code == 1


def test_set_scalar_keys(tmp_path):
    cfgdir, ex, data, args = _setup_dirs(tmp_path)
    before = ex.read_bytes()
    run = lambda *a: CliRunner().invoke(app, ["ceremonies", "set", *a, *args])  # noqa: E731
    assert run("manager_email", "boss@example.com").exit_code == 0
    assert run("bryan_email", "me@example.com").exit_code == 0
    assert run("notes.default", "gemini").exit_code == 0
    assert run("notes.by_person.alex", "manual").exit_code == 0
    assert run("notes.by_type.retro", "manual").exit_code == 0
    cfg = load_ceremonies(data / "config/ceremonies.yaml")
    assert cfg.manager_email == "boss@example.com" and cfg.bryan_email == "me@example.com"
    assert cfg.notes.default == "gemini" and cfg.notes.by_person == {"alex": "manual"}
    assert cfg.notes.by_type == {"retro": "manual"}
    assert ex.read_bytes() == before
    for bad in (("nope", "x"), ("notes.default", "carrier-pigeon"), ("notes.by_type.bogus", "manual"),
                ("evidence_max_chars", "5")):
        assert run(*bad).exit_code == 1, bad


# Final finding 1 (Ruling P12): one inline 1:1 database per report, recorded per person.
def test_set_one_on_one_db_writes_data_repo_only(tmp_path):
    cfgdir, ex, data, args = _setup_dirs(tmp_path)
    before = ex.read_bytes()
    run = lambda *a: CliRunner().invoke(app, ["ceremonies", *a, *args])  # noqa: E731
    r = run("set-one-on-one-db", "alex", "db-alex")
    assert r.exit_code == 0, r.output
    assert run("set-one-on-one-db", "blake", "db-blake").exit_code == 0
    assert run("set-one-on-one-db", "alex", "db-alex2").exit_code == 0
    cfg = load_ceremonies(data / "config/ceremonies.yaml")
    assert cfg.notion.person_one_on_one_dbs == {"alex": "db-alex2", "blake": "db-blake"}
    assert ex.read_bytes() == before
    assert run("set-notion", "person_one_on_one_dbs", "x").exit_code == 1


def test_person_one_on_one_dbs_defaults_empty():
    c = CeremoniesConfig(team="t", bryan_email="b@corp.test", timezone="UTC")
    assert c.notion.person_one_on_one_dbs == {}


def test_new_capability_keys():
    assert {"slack_post_channel", "notion_write_page"} <= set(CAPABILITY_KEYS)
    c = CeremoniesConfig.model_validate(
        {"team": "exa", "bryan_email": "b@example.com", "timezone": "Europe/Berlin"})
    assert c.capabilities["slack_post_channel"] == "unknown" and c.capabilities["notion_write_page"] == "unknown"
