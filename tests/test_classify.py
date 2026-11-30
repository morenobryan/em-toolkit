import json
from datetime import UTC, datetime, timedelta

from typer.testing import CliRunner

from em.ceremonies.classify import classify
from em.ceremonies.config import CeremoniesConfig
from em.ceremonies.events import Attendee, CalendarEvent
from em.cli import app
from em.config import Person, TeamConfig

ALL = ["bryan@example.com", "alex@example.com", "blake@example.com"]
TWO = ["bryan@example.com", "alex@example.com"]
_n = [0]


def cfg():
    return CeremoniesConfig(team="exa", bryan_email="bryan@example.com",
                            manager_email="manager@example.com", timezone="UTC")


def team():
    people = [Person.model_construct(id=i, email=f"{i}@example.com") for i in ("alex", "blake")]
    return TeamConfig.model_construct(key="exa", people=people)


def ev(emails, title="Sync x", status="confirmed", bryan_response="accepted", hour=9, self_email=None):
    _n[0] += 1
    atts = []
    for e in emails:
        is_bryan = e.lower() == "bryan@example.com"
        atts.append(Attendee(email=e, response=bryan_response if is_bryan else "accepted",
                             is_self=(e == self_email)))
    s = datetime(2026, 11, 25, hour, tzinfo=UTC)
    return CalendarEvent(id=f"e{_n[0]}", title=title, start=s, end=s + timedelta(minutes=30),
                         status=status, attendees=atts)


def types(cs):
    return [(c.type, c.person_id) for c in cs]


def test_report_one_on_one():
    assert types(classify([ev(TWO)], cfg(), team())) == [("report_1on1", "alex")]


def test_third_attendee_is_not_a_one_on_one():
    assert classify([ev(ALL + ["buddy@example.com"], title="Alex / Bryan")], cfg(), team()) == []


def test_manager_one_on_one():
    assert types(classify([ev(["bryan@example.com", "manager@example.com"])], cfg(), team())) == [("manager_1on1", None)]


def test_retro_and_daily_by_title():
    out = classify([ev(ALL, title="Sprint Retro", hour=9), ev(ALL, title="Daily standup", hour=10)], cfg(), team())
    assert [c.type for c in out] == ["retro", "daily"]


def test_retro_needs_a_team_member():
    """Another team's retro on Bryan's calendar is not ours."""
    outsiders = ["bryan@example.com", "x@example.com", "y@example.com"]
    assert classify([ev(outsiders, title="Sprint Retro")], cfg(), team()) == []
    assert [c.type for c in classify([ev(outsiders + ["alex@example.com"], title="Sprint Retro")], cfg(), team())] == ["retro"]


def test_daily_needs_team_member():
    assert classify([ev(["bryan@example.com", "x@example.com", "y@example.com"], title="Daily")], cfg(), team()) == []


def test_declined_and_cancelled_ignored():
    assert classify([ev(TWO, status="cancelled"), ev(TWO, bryan_response="declined")], cfg(), team()) == []


def test_declined_attendee_not_counted():
    e = ev(ALL)
    e.attendees[2].response = "declined"
    assert types(classify([e], cfg(), team())) == [("report_1on1", "alex")]


def test_is_self_is_bryan():
    e = ev(["me@other.com", "alex@example.com"], self_email="me@other.com")
    assert types(classify([e], cfg(), team())) == [("report_1on1", "alex")]


def test_email_case_insensitive():
    assert types(classify([ev(["Bryan@Example.com", "ALEX@example.com"])], cfg(), team())) == [("report_1on1", "alex")]


def test_order_report_wins_over_title():
    assert types(classify([ev(TWO, title="Retro prep")], cfg(), team())) == [("report_1on1", "alex")]


def test_sorted_by_start():
    out = classify([ev(TWO, hour=11), ev(TWO, hour=8)], cfg(), team())
    assert [c.start.hour for c in out] == [8, 11]


def _cli(tmp_path, events, *extra):
    f = tmp_path / "ev.json"
    f.write_text(json.dumps(events))
    d = tmp_path / "data/config"
    d.mkdir(parents=True)
    (d / "ceremonies.yaml").write_text(
        "team: example\nbryan_email: bryan@example.com\nmanager_email: manager@example.com\ntimezone: UTC\n")
    return CliRunner().invoke(app, ["meetings", "classify", "--events", str(f), "--json",
                                    "--config", "config", "--data", str(tmp_path / "data"), *extra])


def _raw(**kw):
    d = {"id": "a1", "title": "1:1", "start": "2026-11-25T09:00:00Z", "end": "2026-11-25T09:30:00Z",
         "attendees": [{"email": "bryan@example.com"}, {"email": "alex@example.com"}]}
    d.update(kw)
    return d


def test_cli_classifies(tmp_path):
    r = _cli(tmp_path, [_raw()])
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out[0]["type"] == "report_1on1" and out[0]["person_id"] == "alex" and out[0]["event_id"] == "a1"


def test_cli_rejects_unknown_event_keys(tmp_path):
    r = _cli(tmp_path, [_raw(bogus=1)])
    assert r.exit_code == 1
    assert "bogus" in r.output
