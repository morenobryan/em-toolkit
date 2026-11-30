"""Regenerate the page golden files from the tests' own builders.

Usage: uv run python scripts/regen_goldens.py [health|plan|vp ...]   (no argument: all three)
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))


def health() -> Path:
    import test_health_page as t
    from em.health.page import build_model, render_html
    with tempfile.TemporaryDirectory() as tmp:
        html = render_html(build_model(t.synth_dashboard_store(Path(tmp)), t.team(), t.cfg(), t.cat(),
                                       t.FIXED_NOW, []))
    t.EXPECTED.write_text(html, encoding="utf-8")
    return t.EXPECTED


def plan() -> Path:
    import test_plan_page as t
    from em.cli import app
    from typer.testing import CliRunner
    with tempfile.TemporaryDirectory() as tmp:
        data, _ = t._data(Path(tmp))
        res = CliRunner().invoke(app, ["plan", "build", "--out", str(t.EXPECTED), *t._base(data)])
        assert res.exit_code == 0, res.output
    return t.EXPECTED


def vp() -> Path:
    import test_compare_vp_page as t
    from em.compare.vp_page import render_html
    html = render_html(t.sample_model(focus=["Cut PR review time", "Stabilise releases"]))
    t.EXPECTED.write_text(html, encoding="utf-8")
    return t.EXPECTED


BUILDERS = {"health": health, "plan": plan, "vp": vp}


def main(argv: list[str]) -> None:
    for name in argv or list(BUILDERS):
        print(BUILDERS[name]())


if __name__ == "__main__":
    main(sys.argv[1:])
