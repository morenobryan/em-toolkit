from datetime import UTC, datetime

from em.model import Cycle
from em.periods import cycle_periods, team_periods, week_id, week_period, weeks_between
from conftest import example_team


def test_week_id_dst_boundary():
    at = datetime(2026, 3, 29, 22, 30, tzinfo=UTC)
    assert week_id(at, "Europe/Berlin") == "2026-W14"


def test_week_period_bounds_local():
    p = week_period("2026-W48", "Europe/Berlin")
    assert p.kind == "week" and p.id == "2026-W48"
    assert p.start == datetime(2026, 11, 22, 23, 0, tzinfo=UTC)
    assert p.end == datetime(2026, 11, 29, 23, 0, tzinfo=UTC)


def test_weeks_between_and_dst_week_length():
    ps = weeks_between(datetime(2026, 3, 23, tzinfo=UTC), datetime(2026, 4, 6, tzinfo=UTC), "Europe/Berlin")
    assert [p.id for p in ps] == ["2026-W13", "2026-W14"]
    assert (ps[0].end - ps[0].start).total_seconds() == 7 * 86400 - 3600


def test_cycle_periods():
    c = Cycle(id="c1", team_id="t", number=7, starts_at=datetime(2026, 11, 2, tzinfo=UTC),
              ends_at=datetime(2026, 11, 16, tzinfo=UTC))
    (p,) = cycle_periods([c])
    assert (p.kind, p.id, p.start, p.end) == ("cycle", "cycle-7", c.starts_at, c.ends_at)


def test_team_periods_falls_back_to_weeks_without_cycles():
    t = example_team(cycles_enabled=False)
    ps = team_periods(t, [], datetime(2026, 11, 2, tzinfo=UTC), datetime(2026, 11, 16, tzinfo=UTC))
    assert [p.kind for p in ps] == ["week", "week"]


def test_team_periods_uses_cycles_when_enabled():
    t = example_team(cycles_enabled=True)
    c = Cycle(id="c1", team_id="t", number=7, starts_at=datetime(2026, 11, 2, tzinfo=UTC),
              ends_at=datetime(2026, 11, 16, tzinfo=UTC))
    ps = team_periods(t, [c], datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC))
    assert [p.id for p in ps] == ["cycle-7"]
