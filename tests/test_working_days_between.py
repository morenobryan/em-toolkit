from test_ceremonies_dates import _run, _setup


def test_working_days_between(tmp_path):
    args, _ = _setup(tmp_path, "[2026-11-30]")
    r, out = _run(args, "working-days-between", "--from", "2026-11-26", "--to", "2026-12-02")
    assert r.exit_code == 0, r.output
    assert out == {"days": 3}  # Fri 27, Tue 1, Wed 2 (weekend and holiday Mon 30 skipped)
    r, out = _run(args, "working-days-between", "--from", "2026-12-02", "--to", "2026-11-26")
    assert out == {"days": 0}
    assert _run(args, "working-days-between", "--from", "x", "--to", "2026-11-26")[0].exit_code == 1
