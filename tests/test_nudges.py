import json
from datetime import date

from typer.testing import CliRunner

from em.ceremonies.config import CeremoniesConfig
from em.ceremonies.items import ActionItem, parse_tag, tag
from em.ceremonies.nudges import select_nudges
from em.cli import app
from em.config import Person, TeamConfig

OLD = date(2026, 11, 2)
TODAY = date(2026, 11, 30)


def cfg():
    return CeremoniesConfig(team="exa", bryan_email="bryan@example.com",
                            manager_email="manager@example.com", timezone="UTC")


def team(extra=()):
    people = [Person.model_construct(id="alex", email="alex@example.com", slack="U1"),
              Person.model_construct(id="blake", email="blake@example.com", slack="U2")]
    people += list(extra)
    return TeamConfig.model_construct(key="exa", people=people)


def item(id_, **kw):
    base = dict(id=id_, title="t", owner_kind="report", person_id="alex", source_type="report_1on1",
                source_event="e1", due=OLD, status="open", created=date(2026, 11, 1))
    base.update(kw)
    return ActionItem(**base)


def test_report_item_overdue_after_weekend_drafts_once():
    d, b = select_nudges([item("A1", due=date(2026, 11, 27))], date(2026, 11, 30), cfg(), team())
    assert [(x.person_id, x.item_ids) for x in d] == [("alex", ["A1"])]
    assert d[0].reasons == {"A1": "overdue_1on1"} and d[0].channel == "slack"


def test_three_overdue_items_merge_into_one_draft():
    d, _ = select_nudges([item(f"A{i}", due=date(2026, 11, 20)) for i in (3, 1, 10, 2)],
                         date(2026, 11, 30), cfg(), team())
    assert len(d) == 1 and d[0].item_ids == ["A1", "A2", "A3", "A10"]


def test_throttle_three_working_days():
    d, _ = select_nudges([item("A1", due=date(2026, 11, 20), last_nudged=date(2026, 11, 26))],
                         date(2026, 11, 30), cfg(), team())
    assert d == []


def test_throttle_released_after_three_working_days():
    d, _ = select_nudges([item("A1", due=date(2026, 11, 20), last_nudged=date(2026, 11, 26))],
                         date(2026, 12, 1), cfg(), team())
    assert len(d) == 1


def test_daily_commitment_needs_more_than_two_working_days():
    i = item("A1", source_type="daily", owner_kind="team_member", due=date(2026, 11, 26))
    assert select_nudges([i], date(2026, 11, 30), cfg(), team())[0] == []
    d = select_nudges([i], date(2026, 12, 1), cfg(), team())[0]
    assert d and d[0].reasons == {"A1": "overdue_daily"}


def test_not_overdue_and_non_open_ignored():
    items = [item("A1", due=TODAY), item("A2", due=None), item("A3", status="done"),
             item("A4", owner_kind="bryan", due=TODAY)]
    assert select_nudges(items, TODAY, cfg(), team()) == ([], [])


def test_bryan_manager_other_and_retro_never_drafted():
    d, b = select_nudges([item("A1", owner_kind="bryan", due=OLD), item("A2", owner_kind="manager", due=OLD),
                          item("A3", owner_kind="other", due=OLD), item("A4", source_type="retro", due=OLD)],
                         TODAY, cfg(), team())
    assert d == [] and {x.reason for x in b} == {"bryan_owned", "manager_owned", "other_owner"}
    assert [x.item_id for x in b] == ["A1", "A2", "A3"]


def test_missing_contact_listed_for_bryan():
    p = Person.model_construct(id="nosl", email="n@example.com", slack=None)
    d, b = select_nudges([item("A1", person_id="nosl", due=OLD)], TODAY, cfg(), team([p]))
    assert d == [] and b[0].reason == "no_contact"


def test_channel_by_person_email():
    c = cfg()
    c.nudges.channel_by_person = {"alex": "email"}
    d, _ = select_nudges([item("A1")], TODAY, c, team())
    assert d[0].channel == "email"


def test_tag_round_trip():
    assert parse_tag(f"Send the RFC draft {tag('A12')}") == "A12" and parse_tag("no tag here") is None
    assert parse_tag("[A1] and [A2]") == "A2"


def _cli(tmp_path, payload, *extra):
    f = tmp_path / "items.json"
    f.write_text(json.dumps(payload))
    d = tmp_path / "data/config"
    d.mkdir(parents=True)
    (d / "ceremonies.yaml").write_text(
        "team: example\nbryan_email: bryan@example.com\nmanager_email: manager@example.com\n"
        "timezone: UTC\nnudges:\n  default_channel: email\n")
    return CliRunner().invoke(app, ["nudges", "due", "--items", str(f), "--today", "2026-11-30", "--json",
                                    "--config", "config", "--data", str(tmp_path / "data"), *extra])


def test_cli_due(tmp_path):
    items = [item("A2", owner_kind="bryan").model_dump(mode="json"), item("A1").model_dump(mode="json")]
    r = _cli(tmp_path, items)
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out["drafts"] == [{"channel": "email", "item_ids": ["A1"], "person_id": "alex",
                              "reasons": {"A1": "overdue_1on1"}}]
    assert out["for_bryan"] == [{"item_id": "A2", "reason": "bryan_owned"}]


def test_cli_rejects_bad_items(tmp_path):
    r = _cli(tmp_path, [{"id": "X1"}])
    assert r.exit_code == 1


def test_holidays_pass_through():
    c = cfg()
    c.holidays = [date(2026, 11, 30)]
    i = item("A1", due=date(2026, 11, 27))
    assert select_nudges([i], date(2026, 11, 30), c, team())[0] == []
    assert select_nudges([i], date(2026, 12, 1), c, team())[0] != []


def test_retro_item_with_report_owner_ignored():
    assert select_nudges([item("A1", source_type="retro")], TODAY, cfg(), team()) == ([], [])


def test_team_member_owned_report_1on1_drafted():
    d, _ = select_nudges([item("A1", owner_kind="team_member")], TODAY, cfg(), team())
    assert [(x.person_id, x.item_ids) for x in d] == [("alex", ["A1"])]


def test_unknown_person_is_no_contact():
    d, b = select_nudges([item("A1", person_id="ghost")], TODAY, cfg(), team())
    assert d == [] and [(x.item_id, x.reason) for x in b] == [("A1", "no_contact")]


def test_manager_1on1_report_item_listed_for_bryan():
    d, b = select_nudges([item("A1", source_type="manager_1on1"),
                          item("A2", source_type="manager_1on1", owner_kind="team_member"),
                          item("A3", source_type="manager_1on1", due=TODAY)], TODAY, cfg(), team())
    assert d == [] and [(x.item_id, x.reason) for x in b] == [("A1", "from_manager_1on1"),
                                                             ("A2", "from_manager_1on1")]
