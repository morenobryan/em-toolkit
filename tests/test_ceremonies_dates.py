import json

from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from fixtures.synth import synth_config


def _setup(tmp_path, holidays="[]"):
    cfgdir = tmp_path / "config"
    cfgdir.mkdir()
    (cfgdir / "ceremonies.example.yaml").write_text(
        f"team: t\nbryan_email: b@corp.test\ntimezone: Europe/Berlin\nholidays: {holidays}\n")
    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    if holidays != "[]":  # holidays count only from the data repo's own file, never from the example
        (data / "config" / "ceremonies.yaml").write_text(
            f"team: t\nbryan_email: b@corp.test\ntimezone: Europe/Berlin\nholidays: {holidays}\n")
    # The helpers take the timezone from the team config (never the example file's).
    save_team(synth_config().model_copy(update={"timezone": "Europe/Berlin"}), data / "config" / "teams" / "exa.yaml")
    return ["--config", str(cfgdir), "--data", str(data), "--json"], data


def _run(args, *a):
    r = CliRunner().invoke(app, ["ceremonies", *a, *args])
    return r, (json.loads(r.output) if r.exit_code == 0 and r.output.startswith(("{", "[")) else None)


def test_cutoff_friday_meeting_is_monday_0700_local(tmp_path):
    args, _ = _setup(tmp_path)
    r, out = _run(args, "notes-cutoff", "--ended", "2026-11-27T16:30:00+01:00")
    assert r.exit_code == 0, r.output
    assert out["cutoff"] == "2026-11-30T07:00:00+01:00"


def test_cutoff_uses_local_date_and_skips_holiday(tmp_path):
    args, _ = _setup(tmp_path, "[2026-12-25]")
    # 23:30 UTC on Thu 24th is Fri 25th (holiday) 00:30 in Berlin -> next working day is Mon 28th
    r, out = _run(args, "notes-cutoff", "--ended", "2026-12-24T23:30:00Z")
    assert out["cutoff"] == "2026-12-28T07:00:00+01:00"
    r, out = _run(args, "notes-cutoff", "--ended", "2026-12-24T10:00:00+01:00")
    assert out["cutoff"] == "2026-12-28T07:00:00+01:00"


def test_capture_window_on_monday_starts_friday_midnight_local(tmp_path):
    args, _ = _setup(tmp_path)
    r, out = _run(args, "capture-window", "--now", "2026-11-30T08:37:00+01:00")
    assert out["fetch_since"] == "2026-11-27T00:00:00+01:00"
    r, out = _run(args, "capture-window", "--now", "2026-12-01T08:37:00+01:00")
    assert out["fetch_since"] == "2026-11-30T00:00:00+01:00"


def test_capture_window_skips_holiday(tmp_path):
    args, _ = _setup(tmp_path, "[2026-11-27]")
    r, out = _run(args, "capture-window", "--now", "2026-11-30T08:37:00+01:00")
    assert out["fetch_since"] == "2026-11-26T00:00:00+01:00"


def test_next_working_day(tmp_path):
    args, _ = _setup(tmp_path, "[2026-11-30]")
    r, out = _run(args, "next-working-day", "--date", "2026-11-27")
    assert out == {"date": "2026-12-01"}
    assert _run(args, "next-working-day", "--date", "nope")[0].exit_code == 1


def test_unset_manager_email_and_by_person(tmp_path):
    args, data = _setup(tmp_path)
    plain = args[:-1]
    run = lambda *a: CliRunner().invoke(app, ["ceremonies", "set", *a, *plain])  # noqa: E731
    assert run("manager_email", "m@corp.test").exit_code == 0
    assert run("notes.by_person.alex", "manual").exit_code == 0
    assert run("manager_email", "--unset").exit_code == 0
    assert run("notes.by_person.alex", "--unset").exit_code == 0
    shown = json.loads(CliRunner().invoke(app, ["ceremonies", "show", *args]).output)
    assert shown["manager_email"] is None and shown["notes"]["by_person"] == {}
    assert run("bryan_email", "--unset").exit_code == 1
    assert run("manager_email").exit_code == 1


def test_check_fails_on_seed_values(tmp_path):
    args, data = _setup(tmp_path)
    (data / "config" / "teams" / "exa.yaml").unlink()  # the synthetic team config holds @example.com too
    plain = args[:-1]
    (tmp_path / "config/ceremonies.example.yaml").write_text(
        "team: exa\nbryan_email: bryan@example.com\ntimezone: Europe/Berlin\n")
    CliRunner().invoke(app, ["ceremonies", "set", "timezone", "Europe/Berlin", *plain])
    r = CliRunner().invoke(app, ["ceremonies", "check", *args])
    assert r.exit_code == 1 and "exa" in r.output and "@example.com" in r.output
    for k, v in (("team", "real"), ("bryan_email", "b@corp.test")):
        CliRunner().invoke(app, ["ceremonies", "set", k, v, *plain])
    r = CliRunner().invoke(app, ["ceremonies", "check", *args])
    assert r.exit_code == 0 and json.loads(r.output)["ok"] is True


def test_unset_missing_entries_is_noop(tmp_path):
    args, data = _setup(tmp_path)
    plain = args[:-1]
    CliRunner().invoke(app, ["ceremonies", "set", "timezone", "Europe/Berlin", *plain])
    f = data / "config/ceremonies.yaml"
    before = f.read_bytes()
    for k in ("notes.by_type.retro", "notes.by_person.nobody", "manager_email"):
        r = CliRunner().invoke(app, ["ceremonies", "set", k, "--unset", *plain])
        assert r.exit_code == 0, (k, r.output)
        assert f.read_bytes() == before, k


# Final finding 9: Monday's "previous working day" is Friday (holidays skipped).
def test_previous_working_day(tmp_path):
    args, _ = _setup(tmp_path, "[2026-11-27]")
    assert _run(args, "previous-working-day", "--date", "2026-11-30")[1] == {"date": "2026-11-26"}
    assert _run(args, "previous-working-day", "--date", "2026-12-02")[1] == {"date": "2026-12-01"}
    assert _run(args, "previous-working-day", "--date", "bad")[0].exit_code == 1


def test_previous_working_day_monday_is_friday(tmp_path):
    args, _ = _setup(tmp_path)
    assert _run(args, "previous-working-day", "--date", "2026-11-30")[1] == {"date": "2026-11-27"}


# Final finding 11: the 15-minute first try comes from em, and "has it passed" too.
def test_notes_cutoff_returns_first_try_at(tmp_path):
    args, _ = _setup(tmp_path)
    r, out = _run(args, "notes-cutoff", "--ended", "2026-11-27T16:30:00+01:00")
    assert out == {"cutoff": "2026-11-30T07:00:00+01:00", "first_try_at": "2026-11-27T16:45:00+01:00"}
    # UTC input is reported in the team timezone
    r, out = _run(args, "notes-cutoff", "--ended", "2026-11-27T15:50:00Z")
    assert out["first_try_at"] == "2026-11-27T17:05:00+01:00"


def test_is_past(tmp_path):
    args, _ = _setup(tmp_path)
    when = "2026-11-27T16:45:00+01:00"
    assert _run(args, "is-past", "--at", when, "--now", "2026-11-27T16:44:59+01:00")[1] == {"past": False}
    assert _run(args, "is-past", "--at", when, "--now", "2026-11-27T16:45:00+01:00")[1] == {"past": True}
    assert _run(args, "is-past", "--at", when, "--now", "2026-11-27T15:46:00Z")[1] == {"past": True}
    assert _run(args, "is-past", "--at", "2000-01-01T00:00:00Z")[1] == {"past": True}
    assert _run(args, "is-past", "--at", "nope")[0].exit_code == 1


def test_without_a_ceremonies_file_the_team_timezone_is_used_not_the_examples(tmp_path):
    args, data = _setup(tmp_path)
    save_team(synth_config().model_copy(update={"timezone": "America/New_York"}),
              data / "config" / "teams" / "exa.yaml")
    r, out = _run(args, "local-date", "--at", "2026-11-28T03:00:00Z")  # 22:00 on the 27th in New York
    assert r.exit_code == 0 and out["date"] == "2026-11-27"


def test_without_ceremonies_or_team_config_the_helpers_fail_clearly(tmp_path):
    args, data = _setup(tmp_path)
    (data / "config" / "teams" / "exa.yaml").unlink()
    r, _ = _run(args, "local-date", "--at", "2026-11-28T03:00:00Z")
    assert r.exit_code == 1 and "no usable team config" in r.output


def test_the_data_repos_ceremonies_timezone_wins(tmp_path):
    args, data = _setup(tmp_path)
    (data / "config" / "ceremonies.yaml").write_text("team: t\nbryan_email: b@corp.test\ntimezone: Asia/Tokyo\n")
    r, out = _run(args, "local-date", "--at", "2026-11-27T20:00:00Z")
    assert out["date"] == "2026-11-28"


def _second_team(data, tz):
    save_team(synth_config().model_copy(update={"timezone": tz, "key": "OTH", "linear_team_key": "OTH"}),
              data / "config" / "teams" / "oth.yaml")


def test_several_teams_in_one_timezone_use_it_for_the_helpers(tmp_path):
    args, data = _setup(tmp_path)
    _second_team(data, "Europe/Berlin")
    r, out = _run(args, "local-date", "--at", "2026-11-27T23:30:00Z")
    assert r.exit_code == 0 and out["date"] == "2026-11-28"


def test_several_teams_in_different_timezones_ask_for_the_ceremonies_timezone(tmp_path):
    args, data = _setup(tmp_path)
    _second_team(data, "America/New_York")
    r, _ = _run(args, "local-date", "--at", "2026-11-27T23:30:00Z")
    assert r.exit_code == 1
    assert "several teams with different timezones; run em-ceremonies-setup to set the ceremonies timezone" in r.output
    assert "--team" not in r.output
