from __future__ import annotations

from pathlib import Path

import yaml

from em import yamlio

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"


def test_safe_load_uses_c_loader_when_available(monkeypatch):
    used = {}

    def fake_load(stream, Loader):
        used["loader"] = Loader
        return {}

    monkeypatch.setattr(yaml, "load", fake_load)
    yamlio.safe_load("a: 1")
    expected = yaml.CSafeLoader if yaml.__with_libyaml__ else yaml.SafeLoader
    assert used["loader"] is expected


def test_safe_load_same_result_as_pyyaml():
    files = sorted(CONFIG_DIR.rglob("*.yaml")) + sorted(CONFIG_DIR.rglob("*.yml"))
    assert files
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert yamlio.safe_load(text) == yaml.safe_load(text), f
