from test_ceremonies_dates import _run, _setup


def test_today_in_team_timezone(tmp_path):
    args, _ = _setup(tmp_path)  # Europe/Berlin
    r, out = _run(args, "today", "--now", "2026-11-25T23:30:00Z")
    assert r.exit_code == 0, r.output
    assert out == {"date": "2026-11-26"}  # already the 26th in Berlin
    r, out = _run(args, "today", "--now", "2026-11-26T00:30:00+01:00")
    assert out == {"date": "2026-11-26"}


def test_today_without_now_is_a_date(tmp_path):
    args, _ = _setup(tmp_path)
    r, out = _run(args, "today")
    assert r.exit_code == 0 and len(out["date"]) == 10


def test_local_date_converts_utc_to_previous_or_next_day(tmp_path):
    args, _ = _setup(tmp_path)
    assert _run(args, "local-date", "--at", "2026-11-25T23:30:00Z")[1] == {"date": "2026-11-26"}
    assert _run(args, "local-date", "--at", "2026-07-01T22:30:00Z")[1] == {"date": "2026-07-02"}  # CEST
    assert _run(args, "local-date", "--at", "2026-11-26T00:30:00+02:00")[1] == {"date": "2026-11-25"}
    assert _run(args, "local-date", "--at", "nope")[0].exit_code == 1
