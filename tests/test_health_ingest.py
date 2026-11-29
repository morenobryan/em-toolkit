import json
import shutil
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from em.ceremonies.capture import CaptureError, CaptureResult, validate_capture
from em.ceremonies.config import CeremoniesConfig
from em.ceremonies.items import ActionItem
from em.cli import app
from em.config import load_catalogue, save_team
from em.dashboard_config import HealthConfig, load_health
from em.health.followthrough import LinearTicket, followthrough_rows
from em.health.healthcheck import health_check_rows
from em.health.rows import latest_rows
from em.store.jsonl import JsonlStore
from fixtures.synth import synth_config

ROOT = Path(__file__).resolve().parent.parent
TOPICS = ["Easy to release", "Fun", "Teamwork"]
runner = CliRunner()


def team():
    return synth_config()


def hcfg():
    return HealthConfig(areas=[], health_check_topics=TOPICS)


def cc():
    return CeremoniesConfig(team="exa", bryan_email="bryan@example.com",
                            manager_email="manager@example.com", timezone="UTC")


def item(id_, due, status="open"):
    return ActionItem(id=id_, title="t", owner_kind="bryan", source_type="retro", source_event="e1",
                      due=due, status=status, created=date(2026, 11, 1))


def ticket(id_, retros, status="open"):
    return LinearTicket(id=id_, title="t", status=status, created=date(2026, 10, 1), label="retro",
                        retros_since_created=retros)


def hc(topic, rating, trend, evidence="we said so"):
    return {"topic": topic, "rating": rating, "trend": trend, "evidence": evidence}


def retro_result(entries, meeting_type="retro", **kw):
    base = dict(event_id="evt-retro-1", meeting_type=meeting_type, health_check=entries)
    if meeting_type == "retro":
        base["retro"] = {}
    base.update(kw)
    return base


def parsed(entries):
    return CaptureResult.model_validate(retro_result(entries))


def test_followthrough_counts_and_week():
    rows = followthrough_rows(
        [item("A1", date(2026, 11, 20)), item("A2", date(2026, 12, 10)), item("A3", date(2026, 11, 1), "done"),
         item("A4", None)],
        [ticket("L1", 2), ticket("L2", 1), ticket("L3", 3, "done")], date(2026, 11, 25), team(), [])
    assert {r.metric_id: r.value for r in rows} == {
        "followthrough.overdue_items": 1, "followthrough.stale_retro_tickets": 1}
    for r in rows:
        assert (r.period, r.period_kind, r.status, r.n, r.coverage, r.method_version, r.team, r.segment) == (
            "2026-W48", "week", "ok", r.value, 1.0, 1, "EXA", None)
        assert "open_period" not in r.extras


def test_followthrough_holidays_remove_overdue():
    # due Fri 20th, today Mon 23rd: one working day overdue, unless Monday is a holiday.
    items = [item("A1", date(2026, 11, 20))]

    def over(hol):
        return followthrough_rows(items, [], date(2026, 11, 23), team(), hol)[0].value

    assert over([]) == 1 and over([date(2026, 11, 23)]) == 0


def test_health_check_rows_encoding():
    rows = health_check_rows(parsed([hc("Fun", "green", "down"), hc("Teamwork", "red", "flat"),
                                     hc("Easy to release", "yellow", "up")]),
                             date(2026, 11, 20), team(), hcfg())
    assert {r.metric_id: (r.value, r.extras["trend"]) for r in rows} == {
        "health_check.fun": (2, "down"), "health_check.teamwork": (0, "flat"),
        "health_check.easy_to_release": (1, "up")}
    r = rows[0]
    assert r.extras["rated_on"] == "2026-11-20" and r.extras["event_id"] == "evt-retro-1"
    assert (r.period, r.n, r.status, r.segment, r.team) == ("2026-W47", 1, "ok", None, "EXA")
    assert "open_period" not in r.extras


def test_capture_rejects_health_check_outside_retro():
    with pytest.raises(CaptureError, match="health_check"):
        validate_capture(retro_result([hc("Fun", "green", "up")], meeting_type="daily"), [], cc(),
                         health_topics=TOPICS)


def test_capture_rejects_unknown_and_duplicate_topics():
    with pytest.raises(CaptureError, match="unknown"):
        validate_capture(retro_result([hc("Gravity", "green", "up")]), [], cc(), health_topics=TOPICS)
    with pytest.raises(CaptureError, match="duplicate"):
        validate_capture(retro_result([hc("Fun", "green", "up"), hc("fun", "red", "up")]), [], cc(),
                         health_topics=TOPICS)
    with pytest.raises(CaptureError, match="no health topics"):
        validate_capture(retro_result([hc("Fun", "green", "up")]), [], cc())  # health_topics None


def test_capture_rejects_long_or_empty_evidence():
    with pytest.raises(CaptureError):
        validate_capture(retro_result([hc("Fun", "green", "up", "x" * 201)]), [], cc(), health_topics=TOPICS)
    with pytest.raises(CaptureError):
        validate_capture(retro_result([hc("Fun", "green", "up", "  ")]), [], cc(), health_topics=TOPICS)


def test_capture_accepts_and_canonicalises_topic():
    res, _ = validate_capture(retro_result([hc("fun", "green", "up", " ok ")]), [], cc(), health_topics=TOPICS)
    assert [(e.topic, e.evidence) for e in res.health_check] == [("Fun", "ok")]


def test_health_yaml_loads_without_pending_ids():
    import em.dashboard_config as config
    assert not hasattr(config, "PENDING_IDS")
    cat = load_catalogue(ROOT / "config" / "metrics.yaml")
    health = load_health(ROOT / "config" / "health.yaml", cat)
    ids = {m.id for m in cat.metrics}
    assert {"followthrough.overdue_items", "followthrough.stale_retro_tickets"} <= ids
    assert {f"health_check.{t.lower().replace(' ', '_')}" for t in health.health_check_topics} <= ids


def _cli(tmp_path):
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    (tmp_path / "config" / "teams").mkdir(parents=True)
    for f in ("metrics.yaml", "health.yaml"):
        shutil.copy(ROOT / "config" / f, tmp_path / "config" / f)
    save_team(synth_config(), tmp_path / "config" / "teams" / "exa.yaml")
    (data / "config" / "ceremonies.yaml").write_text(
        "team: exa\nbryan_email: bryan@example.com\nmanager_email: manager@example.com\ntimezone: UTC\n")
    return ["--config", str(tmp_path / "config"), "--data", str(data)], data


def test_ingest_idempotent(tmp_path):
    base, data = _cli(tmp_path)
    items = tmp_path / "items.json"
    items.write_text(json.dumps([item("A1", date(2026, 11, 20)).model_dump(mode="json")]))
    tickets = tmp_path / "tickets.json"
    tickets.write_text(json.dumps([ticket("L1", 2).model_dump(mode="json")]))
    res = tmp_path / "res.json"
    res.write_text(json.dumps(retro_result([hc("Fun", "green", "down")])))
    ft = ["dashboard", "followthrough", "--items", str(items), "--tickets", str(tickets),
          "--today", "2026-11-25", *base]
    hcc = ["dashboard", "health-check", "--file", str(res), "--rated-on", "2026-11-20", *base]
    for cmd, expect in ((ft, 2), (hcc, 1)):
        first = runner.invoke(app, cmd)
        assert first.exit_code == 0, first.output
        assert f"{expect} rows changed" in first.output
        again = runner.invoke(app, cmd)
        assert again.exit_code == 0 and "0 rows changed" in again.output
    got = latest_rows(JsonlStore(data), "EXA", ["health_check.fun", "followthrough.overdue_items"])
    assert [r.value for r in got["health_check.fun"]] == [2]
    assert [r.value for r in got["followthrough.overdue_items"]] == [1]


def test_cli_health_check_rejects_bad_topic(tmp_path):
    base, _ = _cli(tmp_path)
    res = tmp_path / "res.json"
    res.write_text(json.dumps(retro_result([hc("Gravity", "green", "up")])))
    out = runner.invoke(app, ["dashboard", "health-check", "--file", str(res), "--rated-on", "2026-11-20", *base])
    assert out.exit_code == 1


def test_validate_capture_cli_loads_health_topics(tmp_path):
    base, _ = _cli(tmp_path)
    items = tmp_path / "items.json"
    items.write_text("[]")
    res = tmp_path / "res.json"
    res.write_text(json.dumps(retro_result([hc("Fun", "green", "up")])))
    args = ["ceremonies", "validate-capture", "--file", str(res), "--items", str(items), *base, "--json"]
    out = runner.invoke(app, args)
    assert out.exit_code == 0, out.output
    assert json.loads(out.output)["result"]["health_check"][0]["topic"] == "Fun"
    (tmp_path / "config" / "health.yaml").unlink()  # no health.yaml: every entry is rejected
    assert runner.invoke(app, args).exit_code == 1


def test_followthrough_fails_without_or_with_bad_ceremonies_config(tmp_path):
    base, data = _cli(tmp_path)
    items, tickets = tmp_path / "items.json", tmp_path / "tickets.json"
    items.write_text("[]")
    tickets.write_text("[]")
    cmd = ["dashboard", "followthrough", "--items", str(items), "--tickets", str(tickets),
           "--today", "2026-11-25", *base]
    (data / "config" / "ceremonies.yaml").write_text("not: [valid")
    bad = runner.invoke(app, cmd)
    assert bad.exit_code == 1
    (data / "config" / "ceremonies.yaml").unlink()
    out = runner.invoke(app, cmd)
    assert out.exit_code == 1 and "no ceremonies config" in out.output
    assert not (data / "snapshots").exists()


def test_health_check_rejects_empty_health_check(tmp_path):
    base, data = _cli(tmp_path)
    res = tmp_path / "res.json"
    res.write_text(json.dumps(retro_result([])))
    out = runner.invoke(app, ["dashboard", "health-check", "--file", str(res), "--rated-on", "2026-11-20", *base])
    assert out.exit_code == 1 and "no health_check entries" in out.output
    assert not (data / "snapshots").exists()


# ------------------------------------------------------------------- B: polish


def test_health_check_rows_reject_a_future_rated_on():
    from datetime import UTC, datetime
    now = datetime(2026, 11, 25, 23, 30, tzinfo=UTC)  # already 26 Nov in Berlin (the team's zone)
    res = parsed([hc("Fun", "green", "up")])
    assert health_check_rows(res, date(2026, 11, 26), team(), hcfg(), now)  # team-local today is fine
    with pytest.raises(ValueError, match="later than today"):
        health_check_rows(res, date(2026, 11, 27), team(), hcfg(), now)


def test_cli_health_check_rejects_future_rated_on(tmp_path):
    base, data = _cli(tmp_path)
    res = tmp_path / "res.json"
    res.write_text(json.dumps(retro_result([hc("Fun", "green", "up")])))
    out = runner.invoke(app, ["dashboard", "health-check", "--file", str(res), "--rated-on", "2026-11-26",
                              "--now", "2026-11-25T10:00:00Z", *base])
    assert out.exit_code == 1 and "later than today" in out.output
    assert not (data / "snapshots").exists()


@pytest.mark.parametrize("which", ["followthrough", "health-check"])
def test_malformed_ceremonies_yaml_is_a_clean_error(tmp_path, which):
    base, data = _cli(tmp_path)
    items, tickets, res = tmp_path / "items.json", tmp_path / "tickets.json", tmp_path / "res.json"
    items.write_text("[]")
    tickets.write_text("[]")
    res.write_text(json.dumps(retro_result([hc("Fun", "green", "up")])))
    (data / "config" / "ceremonies.yaml").write_text("not: [valid")
    cmd = (["dashboard", "followthrough", "--items", str(items), "--tickets", str(tickets), "--today", "2026-11-25"]
           if which == "followthrough" else
           ["dashboard", "health-check", "--file", str(res), "--rated-on", "2026-11-20"])
    out = runner.invoke(app, [*cmd, "--now", "2026-11-25T10:00:00Z", *base])
    assert out.exit_code == 1 and "invalid input" in out.output
    assert isinstance(out.exception, SystemExit), out.exception
