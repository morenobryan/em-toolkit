from datetime import datetime, timezone
from pathlib import Path

from em.model import Issue


def issue(id: str, title: str = "t", created: str = "2026-10-03", **kw) -> Issue:
    ts = datetime.fromisoformat(created).replace(tzinfo=timezone.utc)
    base = dict(
        id=id, key=f"ENG-{id}", team_id="team1", title=title, project_id=None,
        cycle_id=None, estimate=None, priority=None, labels=[], assignee_id=None,
        creator_id=None, parent_id=None, state_id="s1", created_at=ts,
        started_at=None, completed_at=None, canceled_at=None, updated_at=ts,
        relations=[], pr_urls=[],
    )
    base.update(kw)
    return Issue(**base)


def snapshot_bytes(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def person(**kw):
    from datetime import date

    from em.config import Person

    n = person.counter = getattr(person, "counter", 0) + 1
    base = dict(id=f"p{n}", name=f"Person {n}", team_start=date(2025, 1, 1))
    base.update(kw)
    return Person(**base)


def team_with(people, **kw):
    return example_team().model_copy(update={"people": people, **kw})


def example_team(cycles_enabled: bool = True):
    from em.config import load_team

    t = load_team(Path(__file__).parent.parent / "config" / "teams" / "example.yaml")
    t.cycles.enabled = cycles_enabled
    return t


NOW = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)


import os  # noqa: E402

import pytest  # noqa: E402

TEST_COMPARE_SECRET = "test-only-compare-secret-0123456789abcdef"


def pytest_configure(config):
    """Tests never read or create the real per-install secret (Ruling C5, revised). Set before any
    fixture runs: module-scoped fixtures build comparison stores before function fixtures apply."""
    os.environ["EM_COMPARE_SECRET"] = TEST_COMPARE_SECRET


@pytest.fixture(autouse=True)
def _compare_secret(monkeypatch):
    """A test that changes or removes the variable gets it back afterwards."""
    monkeypatch.setenv("EM_COMPARE_SECRET", TEST_COMPARE_SECRET)


@pytest.fixture(scope="session")
def demo_sandbox(tmp_path_factory):
    """One demo sandbox (seed 1, at NOW) shared by the demo test modules, plus its regeneration bytes."""
    from types import SimpleNamespace

    from em.demo.generate import generate

    base = tmp_path_factory.mktemp("demo-sandbox")
    cfg = base / "cfg"
    cfg.mkdir()
    out = base / "demo"
    now_arg = NOW.isoformat()
    res = generate(out, 1, NOW, False, cfg, now_arg=now_arg)
    first = snapshot_bytes(out)
    generate(out, 1, NOW, True, cfg, now_arg=now_arg)
    return SimpleNamespace(out=out, config=res.config, data=res.data, steps=res.steps, teams=res.teams,
                           now_arg=now_arg, first=first, second=snapshot_bytes(out))
