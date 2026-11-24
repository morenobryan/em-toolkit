from datetime import UTC, date, datetime

import pytest

from em.config import Ramp
from em.periods import Period
from em.team import composition_proposals, effective_engineers, members_on, ramp_weight
from conftest import person, team_with


def test_ramp_weight_linear_new_joiner():
    p = person(team_start=date(2026, 1, 1))
    assert ramp_weight(p, date(2026, 1, 1), Ramp()) == 0.25
    assert ramp_weight(p, date(2026, 2, 15), Ramp()) == pytest.approx(0.625)
    assert ramp_weight(p, date(2026, 6, 1), Ramp()) == 1.0


def test_ramp_weight_internal_transfer_uses_30_days():
    p = person(team_start=date(2026, 1, 1), internal_transfer=True)
    assert ramp_weight(p, date(2026, 1, 31), Ramp()) == 1.0


def test_ramp_weight_fitted_curve():
    p = person(team_start=date(2026, 1, 1))
    r = Ramp(curve="fitted", fitted=[0.3, 0.6])
    assert ramp_weight(p, date(2026, 1, 31), r) == 0.6
    assert ramp_weight(p, date(2026, 3, 15), r) == 1.0


def test_left_member_counts_only_while_present():
    p = person(team_start=date(2025, 1, 1), team_end=date(2026, 1, 1))
    assert ramp_weight(p, date(2025, 12, 31), Ramp()) == 1.0
    assert ramp_weight(p, date(2026, 1, 1), Ramp()) == 0.0
    assert members_on(team_with([p]), date(2026, 1, 1)) == []
    assert members_on(team_with([p]), date(2025, 6, 1)) == [p]


def test_effective_engineers_with_allocation():
    t = team_with([person(team_start=date(2025, 1, 1), allocation=0.5), person(team_start=date(2025, 1, 1))])
    assert effective_engineers(t, date(2026, 1, 5), date(2026, 1, 12)) == pytest.approx(1.5)


def _week(i, start_day):
    s = datetime(2026, 1, start_day, tzinfo=UTC)
    return Period("week", f"w{i}", s, datetime(2026, 1, start_day + 7, tzinfo=UTC))


def test_composition_proposal_at_20_percent():
    people = [person(team_start=date(2025, 1, 1)) for _ in range(4)]
    people.append(person(team_start=date(2025, 1, 1), team_end=date(2026, 1, 12)))
    t = team_with(people)
    out = composition_proposals(t, [_week(1, 5), _week(2, 12)], 0.20)
    assert len(out) == 1 and out[0].proposed and out[0].date == date(2026, 1, 12)
    assert out[0].note == "effective engineers 5.00 → 4.00"
    assert composition_proposals(t, [_week(1, 5), _week(2, 12)], 0.21) == []


def test_composition_proposal_uses_local_dates_in_berlin():
    from em.periods import week_period

    t = team_with([
        person(team_start=date(2025, 1, 1)),
        person(team_start=date(2026, 11, 23)),  # joins Monday of W48
    ])
    assert t.timezone == "Europe/Berlin"
    periods = [week_period("2026-W47", t.timezone), week_period("2026-W48", t.timezone)]
    out = composition_proposals(t, periods, 0.20)
    assert [c.date for c in out] == [date(2026, 11, 23)]
    assert out[0].note.startswith("effective engineers 1.00 → 1.2")
