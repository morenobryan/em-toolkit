from datetime import date, datetime

from em.health.config import HealthConfig
from em.health.stale import staleness

TZ = "Europe/Berlin"


def cfg():
    return HealthConfig(areas=[], health_check_topics=["Fun"])


def dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def run(finished, status):
    return {"status": status, "finished_at": finished}


def test_quiet_weekend_not_stale():
    s = staleness([run("2026-11-27T17:07:00Z", "ok")], dt("2026-11-30T06:30:00Z"), TZ, cfg(), [])
    assert not s.stale and s.missed_slots == 0 and s.reason is None


def test_two_missed_slots_stale():
    s = staleness([run("2026-11-27T11:07:00Z", "ok")], dt("2026-11-27T17:30:00Z"), TZ, cfg(), [])
    assert s.stale and s.missed_slots == 3 and s.reason == "Missed 3 scheduled refreshes"


def test_one_missed_slot_not_stale():
    s = staleness([run("2026-11-27T11:07:00Z", "ok")], dt("2026-11-27T14:00:00Z"), TZ, cfg(), [])
    assert not s.stale and s.missed_slots == 1


def test_partial_last_run_is_stale_with_reason():
    runs = [run("2026-11-27T09:07:00Z", "ok"), run("2026-11-27T11:07:00Z", "partial")]
    s = staleness(runs, dt("2026-11-27T11:30:00Z"), TZ, cfg(), [])
    assert s.stale and s.reason == "Last run was partial"
    assert s.last_success == dt("2026-11-27T09:07:00Z")


def test_holiday_slots_not_counted():
    s = staleness([run("2026-11-27T17:07:00Z", "ok")], dt("2026-11-30T17:30:00Z"), TZ, cfg(), [date(2026, 11, 30)])
    assert s.missed_slots == 0 and not s.stale


def test_no_runs():
    s = staleness([], dt("2026-11-27T12:00:00Z"), TZ, cfg(), [])
    assert s.stale and s.reason == "No successful run yet" and s.last_success is None


def test_runs_but_none_ok():
    s = staleness([run("2026-11-27T11:07:00Z", "failed")], dt("2026-11-27T12:00:00Z"), TZ, cfg(), [])
    assert s.stale and s.reason == "No successful run yet"


def test_falls_back_to_started_at():
    s = staleness([{"status": "ok", "started_at": "2026-11-27T11:07:00Z"}], dt("2026-11-27T17:30:00Z"), TZ, cfg(), [])
    assert s.missed_slots == 3


def test_stale_after_is_the_second_slot_after_build_skipping_weekend_and_holidays():
    from em.health.stale import stale_after
    built = dt("2026-11-27T16:30:00Z")  # Friday 17:30 Berlin: next slots Fri 18:07, then Monday 08:07
    assert stale_after(built, TZ, cfg(), []) == dt("2026-11-30T07:07:00Z")
    assert stale_after(built, TZ, cfg(), [date(2026, 11, 30)]) == dt("2026-12-01T07:07:00Z")
    # A build exactly on a slot does not count that slot.
    assert stale_after(dt("2026-11-26T09:07:00Z"), TZ, cfg(), []) == dt("2026-11-26T13:07:00Z")


def test_stale_after_agrees_with_staleness():
    from datetime import timedelta

    from em.health.stale import stale_after
    built = dt("2026-11-27T16:30:00Z")
    at = stale_after(built, TZ, cfg(), [])
    runs = [run("2026-11-27T16:30:00Z", "ok")]
    assert not staleness(runs, at - timedelta(seconds=1), TZ, cfg(), []).stale
    assert staleness(runs, at, TZ, cfg(), []).stale


def test_stale_after_none_without_slots():
    from em.health.stale import stale_after
    c = HealthConfig(areas=[], health_check_topics=["Fun"], slots=[])
    assert stale_after(dt("2026-11-27T16:30:00Z"), TZ, c, []) is None


def test_failed_last_run_reason_reads_well():
    runs = [run("2026-11-27T09:07:00Z", "ok"), run("2026-11-27T11:07:00Z", "failed")]
    s = staleness(runs, dt("2026-11-27T11:30:00Z"), TZ, cfg(), [])
    assert s.stale and s.reason == "Last run failed"
