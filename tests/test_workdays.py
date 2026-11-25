from datetime import date

import pytest

from em.ceremonies.workdays import (
    add_working_days,
    is_working_day,
    next_working_day,
    working_days_overdue,
)


def test_is_working_day_weekdays_true_weekend_false():
    assert is_working_day(date(2026, 11, 27), [])  # Friday
    assert not is_working_day(date(2026, 11, 28), [])  # Saturday
    assert not is_working_day(date(2026, 11, 29), [])  # Sunday


def test_is_working_day_holiday_false():
    assert not is_working_day(date(2026, 12, 25), [date(2026, 12, 25)])


def test_friday_due_monday_is_one_working_day_overdue():
    assert working_days_overdue(date(2026, 11, 27), date(2026, 11, 30), []) == 1


def test_not_overdue_on_or_before_due():
    assert working_days_overdue(date(2026, 11, 27), date(2026, 11, 27), []) == 0
    assert working_days_overdue(date(2026, 11, 27), date(2026, 11, 26), []) == 0


def test_holiday_excluded():
    assert working_days_overdue(
        date(2026, 12, 23), date(2026, 12, 28), [date(2026, 12, 24), date(2026, 12, 25)]
    ) == 1


def test_add_working_days_skips_weekend():
    assert add_working_days(date(2026, 11, 27), 1, []) == date(2026, 11, 30)


def test_add_working_days_zero_returns_input():
    assert add_working_days(date(2026, 11, 28), 0, []) == date(2026, 11, 28)


def test_add_working_days_skips_holiday():
    assert add_working_days(date(2026, 12, 23), 2, [date(2026, 12, 24)]) == date(2026, 12, 28)


def test_add_working_days_negative_raises():
    with pytest.raises(ValueError):
        add_working_days(date(2026, 11, 27), -1, [])


def test_next_working_day_from_saturday():
    assert next_working_day(date(2026, 11, 28), []) == date(2026, 11, 30)


def test_next_working_day_from_friday_skips_weekend():
    assert next_working_day(date(2026, 11, 27), []) == date(2026, 11, 30)


def test_holidays_accepts_any_iterable():
    gen = (d for d in [date(2026, 11, 30)])
    assert next_working_day(date(2026, 11, 27), gen) == date(2026, 12, 1)
