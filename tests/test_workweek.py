"""Holidays and the after-hours window, read by core from the private tier's config files."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from typer.testing import CliRunner

from em.ceremonies.config import CeremoniesConfig, load_ceremonies
from em.cli import app
from em.workweek import CEREMONIES_REQUIRED, load_holidays

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = "team: exa\nbryan_email: bryan@example.com\ntimezone: UTC\n"
HOLIDAYS = "holidays: [2026-12-24, 2026-12-25]\n"


def _write(tmp_path: Path, text: str) -> Path:
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True, exist_ok=True)
    (data / "config" / "ceremonies.yaml").write_text(text)
    return data


def test_required_keys_match_the_ceremonies_config():
    required = {n for n, f in CeremoniesConfig.model_fields.items() if f.is_required()}
    assert set(CEREMONIES_REQUIRED) == required


def test_holidays_are_read_from_a_complete_file(tmp_path):
    data = _write(tmp_path, REQUIRED + HOLIDAYS)
    assert load_holidays(ROOT / "config", data) == [date(2026, 12, 24), date(2026, 12, 25)]
    assert load_holidays(ROOT / "config", data) == list(load_ceremonies(data / "config" / "ceremonies.yaml").holidays)


def test_a_holidays_only_file_gives_no_holidays(tmp_path):
    # As on main: the ceremonies config does not load, so no holidays are honoured.
    assert load_holidays(ROOT / "config", _write(tmp_path, HOLIDAYS)) == []


def test_a_file_missing_one_required_key_gives_no_holidays(tmp_path):
    for drop in ("team", "bryan_email", "timezone"):
        text = "".join(l + "\n" for l in REQUIRED.splitlines() if not l.startswith(drop)) + HOLIDAYS
        assert load_holidays(ROOT / "config", _write(tmp_path / drop, text)) == [], drop


def test_a_non_string_required_key_gives_no_holidays(tmp_path):
    assert load_holidays(ROOT / "config", _write(tmp_path, REQUIRED.replace("UTC", "[1]") + HOLIDAYS)) == []


def test_followthrough_agrees_on_a_holidays_only_file(tmp_path):
    """dashboard followthrough honours no holidays from a holidays-only file either: it rejects it."""
    import shutil

    from em.config import save_team
    from fixtures.synth import synth_config

    data = _write(tmp_path, HOLIDAYS)
    (tmp_path / "config" / "teams").mkdir(parents=True)
    for f in ("metrics.yaml", "health.yaml"):
        shutil.copy(ROOT / "config" / f, tmp_path / "config" / f)
    save_team(synth_config(), tmp_path / "config" / "teams" / "exa.yaml")
    items, tickets = tmp_path / "items.json", tmp_path / "tickets.json"
    items.write_text("[]")
    tickets.write_text("[]")
    out = CliRunner().invoke(app, ["dashboard", "followthrough", "--items", str(items), "--tickets", str(tickets),
                                   "--today", "2026-11-25", "--config", str(tmp_path / "config"),
                                   "--data", str(data)])
    assert out.exit_code == 1 and "invalid input" in out.output
    assert load_holidays(tmp_path / "config", data) == []
    (data / "config" / "ceremonies.yaml").write_text(REQUIRED + HOLIDAYS)
    ok = CliRunner().invoke(app, ["dashboard", "followthrough", "--items", str(items), "--tickets", str(tickets),
                                  "--today", "2026-11-25", "--config", str(tmp_path / "config"),
                                  "--data", str(data)])
    assert ok.exit_code == 0, ok.output
    assert load_holidays(tmp_path / "config", data) == [date(2026, 12, 24), date(2026, 12, 25)]


def test_example_files_holidays_are_never_used(tmp_path):
    """Without the data repo's ceremonies.yaml there are no holidays, whatever the example file lists."""
    import json
    from typer.testing import CliRunner
    from em.cli import app
    from em.workweek import load_holidays
    cfg, data = tmp_path / "config", tmp_path / "data"
    cfg.mkdir()
    (data / "config" / "teams").mkdir(parents=True)
    from em.config import save_team
    from fixtures.synth import synth_config
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")
    (cfg / "ceremonies.example.yaml").write_text(
        "team: t\nbryan_email: b@corp.test\ntimezone: UTC\nholidays: [2026-12-25]\n")
    assert load_holidays(cfg, data) == []
    r = CliRunner().invoke(app, ["ceremonies", "next-working-day", "--date", "2026-12-24", "--config", str(cfg),
                                 "--data", str(data), "--json"])
    assert json.loads(r.output)["date"] == "2026-12-25"  # not skipped: the example's holiday is not ours
    (data / "config" / "ceremonies.yaml").write_text(
        "team: t\nbryan_email: b@corp.test\ntimezone: UTC\nholidays: [2026-12-25]\n")
    assert [d.isoformat() for d in load_holidays(cfg, data)] == ["2026-12-25"]
    r = CliRunner().invoke(app, ["ceremonies", "next-working-day", "--date", "2026-12-24", "--config", str(cfg),
                                 "--data", str(data), "--json"])
    assert json.loads(r.output)["date"] == "2026-12-28"
