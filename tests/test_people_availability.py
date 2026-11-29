from datetime import UTC, date, datetime

from em.model import TimeOffCoverage
from em.people.availability import week_availability, week_known
from em.people.roles import RoleChange
from em.plan.timeoff import TimeOff, TimeOffEntry, add_time_off, import_time_off
from em.store.jsonl import JsonlStore
from fixtures.synth import synth_config

NOW = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
D = date
WEEK = (D(2026, 11, 23), D(2026, 11, 30))  # Mon..Fri, half-open like person_days


def _team():
    cfg = synth_config()
    return cfg.model_copy(update={"people": [p for p in cfg.people if p.id in ("ada", "bo", "cy")]})


def _rec(person, start, end, source="manual", half=False):
    return TimeOff(id=f"{source}:{person}:{start}:{end}", person=person, start=start, end=end,
                   half_day=half, source=source, recorded_at=NOW)


def _cov(person, start, end, source="calendar"):
    return TimeOffCoverage(id=f"{source}:{person}:{start}:{end}", person=person, source=source,
                           start=start, end=end, recorded_at=NOW)


def test_availability_holidays_time_off_and_allocation_change():
    team = _team()
    change = RoleChange(id="c1", person="ada", on=D(2026, 11, 1), allocation=0.5, recorded_at=NOW)
    off = [_rec("ada", D(2026, 11, 24), D(2026, 11, 24))]
    assert week_availability(team, "ada", WEEK, [], off, [change]) == 0.4
    # a holiday and a half day: (5 - 1 - 0.5) / 5 at full allocation
    off = [_rec("ada", D(2026, 11, 26), D(2026, 11, 26), half=True)]
    assert week_availability(team, "ada", WEEK, [D(2026, 11, 25)], off, []) == 0.7
    assert week_availability(team, "ada", WEEK, [], [], []) == 1.0


def test_import_records_coverage_for_read_people_only(tmp_path):
    store = JsonlStore(tmp_path / "data")
    window = (D(2026, 11, 1), D(2026, 11, 30))
    entries = [TimeOffEntry(person="ada", start=D(2026, 11, 24), end=D(2026, 11, 24))]
    import_time_off(store, _team(), entries, "calendar", window, NOW, people=["ada", "bo"])
    cov = sorted(store.load(TimeOffCoverage), key=lambda c: c.person)
    assert [(c.person, c.source, c.start, c.end) for c in cov] == [
        ("ada", "calendar", window[0], window[1]), ("bo", "calendar", window[0], window[1])]
    assert cov[0].id == "calendar:ada:2026-11-01:2026-11-30"
    n = len(store.load(TimeOffCoverage))
    assert import_time_off(store, _team(), entries, "calendar", window, NOW, people=["ada", "bo"]) == 0
    assert len(store.load(TimeOffCoverage)) == n  # a rerun adds no duplicates
    # an HR import that does not say who it read records no coverage
    import_time_off(store, _team(), [], "hr", window, NOW)
    assert len(store.load(TimeOffCoverage)) == n


def test_week_known_from_coverage_or_manual(tmp_path):
    cov = [_cov("ada", D(2026, 11, 1), D(2026, 11, 24))]
    assert week_known("ada", WEEK, cov, [])
    assert not week_known("bo", WEEK, cov, [])
    # coverage that only touches the weekend does not count
    assert not week_known("ada", WEEK, [_cov("ada", D(2026, 11, 28), D(2026, 12, 6))], [])
    store = JsonlStore(tmp_path / "data")
    rec = add_time_off(store, _team(), "bo", D(2026, 11, 26), D(2026, 11, 26), False, NOW)
    assert week_known("bo", WEEK, [], [rec])
    assert not week_known("bo", (D(2026, 11, 30), D(2026, 12, 7)), [], [rec])
    assert not week_known("bo", WEEK, [], [rec.model_copy(update={"removed": True})])
    # an imported record without coverage does not make the rest of the week known
    assert not week_known("bo", WEEK, [], [_rec("bo", D(2026, 11, 26), D(2026, 11, 26), source="calendar")])


def test_no_coverage_is_unknown():
    assert not week_known("ada", WEEK, [], [])


def test_time_off_coverage_keeps_its_storage_path(tmp_path):
    """The record moved to em.model; stored files must stay where they were."""
    assert (TimeOffCoverage.SOURCE, TimeOffCoverage.ENTITY, TimeOffCoverage.PARTITION_FIELD) == (
        "em", "time_off_coverage", None)
    JsonlStore(tmp_path).upsert([_cov("ada", D(2026, 1, 1), D(2026, 1, 31))])
    path = tmp_path / "raw" / "em" / "time_off_coverage" / "static.jsonl"
    assert path.is_file()
    assert "ada:2026-01-01:2026-01-31" in path.read_text()
