import json
from datetime import UTC, date, datetime

import pytest
from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from em.plan.capacity import adjusted_since, person_days, week_ratios
from em.plan.timeoff import TimeOff, TimeOffEntry, active_time_off, add_time_off, import_time_off, remove_time_off
from em.store.jsonl import JsonlStore
from fixtures.synth import synth_config

runner = CliRunner()
NOW = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
D = date
ALL = ["ada", "bo", "cy"]  # every member of _team(): all calendars read


def _team(n=3):
    cfg = synth_config()
    return cfg.model_copy(update={"people": [p for p in cfg.people if p.id in ("ada", "bo", "cy", "di")][:n]})


def _rec(person, start, end, source="manual", half=False):
    return TimeOff(id=f"{source}:{person}:{start}:{end}", person=person, start=start, end=end,
                   half_day=half, source=source, recorded_at=NOW)


def test_person_days_holidays_weekends_half_day():
    # Mon 2026-11-23 .. Fri 11-27; Wed is a holiday; ada is out half of Thursday.
    cap = person_days(_team(), D(2026, 11, 23), D(2026, 11, 30), [D(2026, 11, 25)],
                      [_rec("ada", D(2026, 11, 26), D(2026, 11, 26), half=True)])
    assert cap.person_days == 11.5
    assert cap.people_out == 1
    assert cap.sources == {"manual": 1}
    assert not cap.no_data


def test_no_data_without_records():
    cap = person_days(_team(), D(2026, 11, 23), D(2026, 11, 30), [], [])
    assert cap.no_data and cap.person_days == 15 and cap.people_out == 0


def test_overlap_counts_once():
    recs = [_rec("ada", D(2026, 11, 24), D(2026, 11, 24)),
            _rec("ada", D(2026, 11, 24), D(2026, 11, 24), source="calendar")]
    cap = person_days(_team(), D(2026, 11, 23), D(2026, 11, 30), [], recs)
    assert cap.person_days == 14
    assert cap.people_out == 1 and cap.sources == {"calendar": 1, "manual": 1}


def test_unknown_person_rejected(tmp_path):
    store = JsonlStore(tmp_path / "data")
    with pytest.raises(ValueError, match="unknown person"):
        add_time_off(store, _team(), "nobody", D(2026, 11, 24), D(2026, 11, 24), False, NOW)
    with pytest.raises(ValueError, match="before start"):
        add_time_off(store, _team(), "ada", D(2026, 11, 25), D(2026, 11, 24), False, NOW)
    data = _data(tmp_path)
    r = _cli(tmp_path, data, "pto", "add", "nobody", "2026-11-24..2026-11-25")
    assert r.exit_code == 1
    assert "unknown person" in r.output


def _data(tmp_path):
    data = tmp_path / "data"
    (data / "config" / "teams").mkdir(parents=True)
    cfg = synth_config()
    save_team(cfg, data / "config" / "teams" / "exa.yaml")
    return data


def _cli(tmp_path, data, *args):
    cfg = [] if args[:2] in (("pto", "list"), ("pto", "remove")) else ["--config", str(tmp_path / "config")]
    return runner.invoke(app, ["capacity", *args, *cfg, "--data", str(data)])


def test_add_remove_and_list_cli(tmp_path):
    data = _data(tmp_path)
    r = _cli(tmp_path, data, "pto", "add", "ada", "2026-11-24..2026-11-25", "--note", "trip", "--now", NOW.isoformat())
    assert r.exit_code == 0, r.output
    listed = json.loads(_cli(tmp_path, data, "pto", "list", "--json").output)
    assert [x["id"] for x in listed] == ["manual:ada:2026-11-24:2026-11-25"]
    assert _cli(tmp_path, data, "pto", "remove", "manual:ada:2026-11-24:2026-11-25").exit_code == 0
    assert json.loads(_cli(tmp_path, data, "pto", "list", "--json").output) == []
    assert _cli(tmp_path, data, "pto", "remove", "manual:ada:2026-11-24:2026-11-25").exit_code == 1


def test_import_idempotent_and_never_overwrites_manual(tmp_path):
    store, team = JsonlStore(tmp_path / "data"), _team()
    add_time_off(store, team, "ada", D(2026, 11, 24), D(2026, 11, 25), False, NOW, note="mine")
    entries = [TimeOffEntry(person="ada", start=D(2026, 11, 24), end=D(2026, 11, 25))]
    window = (D(2026, 11, 23), D(2026, 11, 30))
    assert import_time_off(store, team, entries, "calendar", window, NOW, people=ALL) == 1
    assert import_time_off(store, team, entries, "calendar", window, NOW, people=ALL) == 0
    manual = [r for r in active_time_off(store) if r.source == "manual"]
    assert len(manual) == 1 and manual[0].note == "mine" and not manual[0].removed
    with pytest.raises(ValueError, match="unknown person"):
        import_time_off(store, team, [TimeOffEntry(person="zed", start=D(2026, 11, 24), end=D(2026, 11, 24))],
                        "hr", window, NOW)


def test_import_tombstones_cancelled_calendar_entries(tmp_path):
    store, team = JsonlStore(tmp_path / "data"), _team()
    window = (D(2026, 11, 23), D(2026, 11, 30))
    a = TimeOffEntry(person="ada", start=D(2026, 11, 24), end=D(2026, 11, 24))
    b = TimeOffEntry(person="bo", start=D(2026, 11, 25), end=D(2026, 11, 25))
    import_time_off(store, team, [a, b], "calendar", window, NOW, people=ALL)
    assert import_time_off(store, team, [a], "calendar", window, NOW, people=ALL) == 1
    by_id = {r.id: r for r in store.load(TimeOff)}
    assert by_id["calendar:bo:2026-11-25:2026-11-25"].removed is True
    assert by_id["calendar:ada:2026-11-24:2026-11-24"].removed is False
    # a record outside the window is left alone
    far = TimeOffEntry(person="ada", start=D(2026, 12, 21), end=D(2026, 12, 22))
    import_time_off(store, team, [far], "calendar", (D(2026, 12, 14), D(2026, 12, 31)), NOW, people=ALL)
    assert not {r.id: r for r in store.load(TimeOff)}["calendar:ada:2026-12-21:2026-12-22"].removed


def test_remove_returns_false_when_missing(tmp_path):
    assert remove_time_off(JsonlStore(tmp_path / "data"), "manual:x:1:2", NOW) is False


def test_week_ratios_and_extra_out():
    team = _team()
    hist = [(D(2026, 11, 2), D(2026, 11, 9)), (D(2026, 11, 9), D(2026, 11, 16))]  # 15 each
    future = [(D(2026, 11, 23), D(2026, 11, 30))]
    hol = [D(2026, 11, 25)]  # 12 person-days
    assert week_ratios(team, future, hist, hol, [], [2.0]) == [10 / 15]
    assert week_ratios(team, future, hist, hol, []) == [12 / 15]
    assert week_ratios(team, future, hist, hol, [], [99.0]) == [0.0]
    assert week_ratios(team, future, [], hol, []) == [1.0]


def test_adjusted_since():
    assert adjusted_since([]) is None
    assert adjusted_since([_rec("ada", D(2026, 12, 1), D(2026, 12, 2)),
                           _rec("bo", D(2026, 11, 3), D(2026, 11, 3))]) == D(2026, 11, 3)


def test_capacity_show_has_no_names(tmp_path):
    data = _data(tmp_path)  # synth team has "Ada Synth"
    _cli(tmp_path, data, "pto", "add", "ada", "2026-11-24", "--now", NOW.isoformat())
    r = _cli(tmp_path, data, "show", "--from", "2026-11-23", "--to", "2026-11-30", "--json")
    assert r.exit_code == 0, r.output
    assert "Ada Synth" not in r.output and "ada" not in r.output.lower()
    out = json.loads(r.output)
    assert out["people_out"] == 1 and out["sources"] == {"manual": 1}
    human = _cli(tmp_path, data, "show", "--from", "2026-11-23", "--to", "2026-11-30")
    assert "Ada" not in human.output


# ------------------------------------------------------------------ Ruling Q17: calendar coverage


def test_calendar_import_keeps_unread_peoples_records(tmp_path):
    store, team = JsonlStore(tmp_path / "data"), _team()
    window = (D(2026, 11, 23), D(2026, 11, 30))
    a = TimeOffEntry(person="ada", start=D(2026, 11, 24), end=D(2026, 11, 24))
    b = TimeOffEntry(person="bo", start=D(2026, 11, 25), end=D(2026, 11, 25))
    import_time_off(store, team, [a, b], "calendar", window, NOW, people=["ada", "bo"])
    # Bo's calendar could not be read this time: his record survives; only Ada's are synced.
    assert import_time_off(store, team, [], "calendar", window, NOW, people=["ada"]) == 1
    by_id = {r.id: r for r in store.load(TimeOff)}
    assert by_id["calendar:bo:2026-11-25:2026-11-25"].removed is False
    assert by_id["calendar:ada:2026-11-24:2026-11-24"].removed is True
    # Coverage: counts only. The team has ada, bo and cy, all active in the window.
    assert store.read_state("plan_calendar_coverage") == {"as_of": "2026-11-20", "read": 1, "unreadable": 2}


def test_calendar_import_people_checks(tmp_path):
    store, team = JsonlStore(tmp_path / "data"), _team()
    window = (D(2026, 11, 23), D(2026, 11, 30))
    with pytest.raises(ValueError, match="unknown person"):
        import_time_off(store, team, [], "calendar", window, NOW, people=["ada", "zed"])
    with pytest.raises(ValueError, match="--people"):
        import_time_off(store, team, [], "calendar", window, NOW)  # required for the calendar
    with pytest.raises(ValueError, match="not in --people"):
        import_time_off(store, team, [TimeOffEntry(person="bo", start=D(2026, 11, 24), end=D(2026, 11, 24))],
                        "calendar", window, NOW, people=["ada"])
    assert store.read_state("plan_calendar_coverage") == {}


def test_pto_import_cli_people(tmp_path):
    data = _data(tmp_path)
    f = tmp_path / "events.json"
    f.write_text(json.dumps([{"person": "ada", "start": "2026-11-24", "end": "2026-11-24"}]))
    base = ["pto", "import", "--file", str(f), "--from", "2026-11-23", "--to", "2026-11-30", "--now", NOW.isoformat()]
    r = _cli(tmp_path, data, *base, "--source", "calendar")
    assert r.exit_code == 1 and "--people" in r.output and "Traceback" not in r.output
    r = _cli(tmp_path, data, *base, "--source", "calendar", "--people", "ada,nobody")
    assert r.exit_code == 1 and "unknown person" in r.output and "Traceback" not in r.output
    r = _cli(tmp_path, data, *base, "--source", "calendar", "--people", "ada,bo")
    assert r.exit_code == 0, r.output
    assert "1 records changed" in r.output and "calendar not readable for 3 members" in r.output
    r = _cli(tmp_path, data, *base, "--source", "hr")  # optional for HR
    assert r.exit_code == 0, r.output
    show = _cli(tmp_path, data, "show", "--from", "2026-11-23", "--to", "2026-11-30", "--json")
    assert json.loads(show.output)["calendars_not_read"] == 3
    human = _cli(tmp_path, data, "show", "--from", "2026-11-23", "--to", "2026-11-30")
    assert "calendar not readable for 3 members" in human.output
    for p in synth_config().people:
        assert p.name not in show.output + human.output
