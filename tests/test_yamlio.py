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


MALFORMED = [
    "a: [1, 2\n",
    "a: b: c\n",
    "key: 'unterminated\n",
    "- a\nb: c\n",
    "a:\n  - b\n c: d\n",
    "{a: 1, b\n",
    "a: *undefined\n",
    "\tkey: value\n",
    "a: 1\na: [\n",
    "%YAML 2.0\n---\na: 1\n",
]


def test_safe_load_accepts_what_pyyaml_accepts():
    # libyaml rejects an unknown directive that the pure-Python parser accepts.
    text = "%BAD directive\n---\na: 1\n"
    assert yamlio.safe_load(text) == yaml.safe_load(text)


def _error_text(fn, arg) -> str:
    try:
        fn(arg)
    except yaml.YAMLError as exc:
        return f"{type(exc).__name__}: {exc}"
    raise AssertionError(f"no error for {arg!r}")


def test_safe_load_error_text_matches_pyyaml_on_strings():
    for text in MALFORMED:
        assert _error_text(yamlio.safe_load, text) == _error_text(yaml.safe_load, text), text


def test_safe_load_error_text_matches_pyyaml_on_file_streams(tmp_path):
    for i, text in enumerate(MALFORMED):
        p = tmp_path / f"bad{i}.yaml"
        p.write_text(text, encoding="utf-8")
        with open(p, encoding="utf-8") as a, open(p, encoding="utf-8") as b:
            assert _error_text(yamlio.safe_load, a) == _error_text(yaml.safe_load, b), text


def test_safe_load_stream_gives_same_result_as_pyyaml(tmp_path):
    p = tmp_path / "ok.yaml"
    p.write_text("a: 1\nb: [x, y]\n", encoding="utf-8")
    with open(p, encoding="utf-8") as f:
        assert yamlio.safe_load(f) == {"a": 1, "b": ["x", "y"]}
