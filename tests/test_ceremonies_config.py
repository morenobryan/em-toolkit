import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from em.ceremonies.config import CAPABILITY_KEYS, ceremonies_path, load_ceremonies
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
