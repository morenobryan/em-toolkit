from datetime import UTC, datetime

from conftest import snapshot_bytes
from em.compare.config import load_compare
from em.approval import is_approved
from em.demo.comparison import write_comparison

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)


def test_comparison_never_touches_the_install_secret(tmp_path, monkeypatch):
    monkeypatch.delenv("EM_COMPARE_SECRET")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    write_comparison(tmp_path / "data", 1, NOW)
    assert not (tmp_path / "home" / ".config" / "em").exists()


def test_six_approved_teams(tmp_path):
    write_comparison(tmp_path / "data", 1, NOW)
    cfg = load_compare(tmp_path / "config", tmp_path / "data")
    assert is_approved(cfg) and [t.key for t in cfg.teams] == [f"t{n}" for n in range(1, 7)]
    assert cfg.approval_note.startswith("DEMO ONLY")


def test_stores_hold_no_names(tmp_path):
    write_comparison(tmp_path / "data", 1, NOW)
    text = "".join(p.read_text() for p in (tmp_path / "data" / "compare").rglob("*.jsonl"))
    assert "-demo" not in text and "@demo.invalid" not in text and '"title":""' in text


def test_comparison_is_deterministic(tmp_path):
    write_comparison(tmp_path / "a", 1, NOW)
    write_comparison(tmp_path / "b", 1, NOW)
    assert snapshot_bytes(tmp_path / "a") == snapshot_bytes(tmp_path / "b")
