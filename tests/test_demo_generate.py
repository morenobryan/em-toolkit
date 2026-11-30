from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from em.compare.report import CompareSnapshot
from em.demo.generate import generate
from em.demo.history import snapshot_times
from em.demo.stories import OWN_TEAMS
from em.plan.track import PlanSnapshot
from em.runlog import read_runs
from em.store.jsonl import JsonlStore
from conftest import snapshot_bytes

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    base = tmp_path_factory.mktemp("gen")
    cfg = base / "cfg"
    cfg.mkdir()
    out = base / "demo"
    generate(out, 1, NOW, False, cfg)
    first = snapshot_bytes(out)
    generate(out, 1, NOW, True, cfg)
    return SimpleNamespace(data=out / "data", first=first, second=snapshot_bytes(out))


def test_same_seed_and_now_is_byte_identical(sandbox):
    assert sandbox.first == sandbox.second


def test_force_regeneration_leaves_nothing_stale(sandbox):
    assert sorted(sandbox.first) == sorted(sandbox.second)


def test_weekly_plan_snapshots(sandbox):
    days = sorted({s.day for s in JsonlStore(sandbox.data).load(PlanSnapshot) if s.team == "BOR"})
    assert days == [TODAY - timedelta(weeks=k) for k in range(6, 0, -1)] + [TODAY]


def test_past_snapshot_saw_only_its_past(sandbox):
    snaps = {s.day: s for s in JsonlStore(sandbox.data).load(PlanSnapshot) if s.project_id == "proj-bor-aurora"}
    assert snaps[TODAY - timedelta(weeks=6)].remaining < snaps[TODAY].remaining


def test_run_log_has_one_run_per_snapshot_day(sandbox):
    want = [t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") for t in [*snapshot_times(NOW), NOW]]
    assert [r["finished_at"] for r in read_runs(JsonlStore(sandbox.data))] == want


def test_compare_snapshot_written_today(sandbox):
    snaps = [s for s in JsonlStore(sandbox.data).load(CompareSnapshot) if s.day == TODAY]
    assert sorted(s.team for s in snaps) == sorted(s.key for s in OWN_TEAMS)
