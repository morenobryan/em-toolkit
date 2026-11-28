import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from em.ceremonies.capture import CaptureError, validate_capture
from em.ceremonies.config import CeremoniesConfig
from em.ceremonies.items import ActionItem
from em.cli import app

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "ceremonies"


def cfg():
    return CeremoniesConfig(team="exa", bryan_email="bryan@example.com",
                            manager_email="manager@example.com", timezone="UTC")


def known(id_, title="t", person_id="alex", status="open", **kw):
    base = dict(id=id_, title=title, owner_kind="report", person_id=person_id, source_type="report_1on1",
                source_event="e1", due=None, status=status, created=date(2026, 11, 1))
    base.update(kw)
    return ActionItem(**base)


def fixture_known_items():
    return [known("A1", "Finish the onboarding checklist", "alex"),
            known("A2", "Pair on the release checklist", "blake", source_type="daily")]


def new(**kw):
    base = dict(title="Do it", owner_kind="bryan", person_id=None, due=None, confidence="high", evidence="said so")
    base.update(kw)
    return base


def upd(item_id, **kw):
    base = dict(item_id=item_id, evidence="said so")
    base.update(kw)
    return base


def result(**kw):
    base = dict(event_id="e", meeting_type="report_1on1")
    base.update(kw)
    return base


def test_evidence_over_limit_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(new_items=[new(evidence="x" * 201)]), [], cfg())


def test_update_evidence_over_limit_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(updates=[upd("A1", status="done", evidence="x" * 201)]), [known("A1")], cfg())


def test_empty_evidence_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(new_items=[new(evidence="  ")]), [], cfg())


def test_unknown_update_id_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(updates=[upd("A99", status="done")]), [known("A1")], cfg())


def test_report_item_without_person_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(new_items=[new(owner_kind="report", person_id=None)]), [], cfg())


def test_low_confidence_becomes_question():
    r, q = validate_capture(result(new_items=[new(title="Write the RFC", confidence="low", person_id="alex")]), [], cfg())
    assert r.new_items == [] and q == ["Did alex commit to: Write the RFC?"]


def test_low_confidence_question_falls_back_to_owner_kind():
    _, q = validate_capture(result(new_items=[new(title="X", confidence="low", owner_kind="manager")]), [], cfg())
    assert q == ["Did manager commit to: X?"]


def test_restated_open_item_is_not_duplicated():
    # owner_kind must match too (final finding 19): A1 is a report-owned item.
    r, _ = validate_capture(result(new_items=[new(title="  Write the  RFC ", owner_kind="report", person_id="alex")]),
                            [known("A1", title="write the rfc", person_id="alex")], cfg())
    assert r.new_items == []
    assert [(u.item_id, u.status, u.due, u.note) for u in r.updates] == [("A1", None, None, None)]


def test_closed_or_other_person_item_is_not_a_duplicate():
    r, _ = validate_capture(result(new_items=[new(title="Write the RFC", person_id="alex")]),
                            [known("A1", title="Write the RFC", person_id="alex", status="done"),
                             known("A2", title="Write the RFC", person_id="blake")], cfg())
    assert len(r.new_items) == 1 and r.updates == []


def test_observations_not_allowed_in_daily():
    with pytest.raises(CaptureError):
        validate_capture(result(meeting_type="daily", observations=["seems tired"]), [], cfg())


def test_observations_not_allowed_in_retro():
    with pytest.raises(CaptureError):
        validate_capture(result(meeting_type="retro", observations=["x"], retro={}), [], cfg())


def test_blockers_only_daily_growth_only_report():
    with pytest.raises(CaptureError):
        validate_capture(result(blockers=["x"]), [], cfg())
    with pytest.raises(CaptureError):
        validate_capture(result(meeting_type="manager_1on1", growth_mentions=["x"]), [], cfg())


def test_retro_rules():
    with pytest.raises(CaptureError):
        validate_capture(result(retro={"went_well": [], "didnt": [], "themes": []}), [], cfg())
    with pytest.raises(CaptureError):
        validate_capture(result(meeting_type="retro"), [], cfg())


def test_eval_fixtures_are_valid_capture_results():
    files = sorted(FIX.glob("*.expected.json"))
    assert len(files) == 6
    for exp in files:
        validate_capture(json.loads(exp.read_text()), fixture_known_items(), cfg())


def test_cli_validate_capture(tmp_path):
    (tmp_path / "data" / "config").mkdir(parents=True)
    (tmp_path / "data" / "config" / "ceremonies.yaml").write_text(
        "team: exa\nbryan_email: bryan@example.com\nmanager_email: manager@example.com\ntimezone: UTC\n")
    items = tmp_path / "items.json"
    items.write_text(json.dumps([i.model_dump(mode="json") for i in fixture_known_items()]))
    good = tmp_path / "good.json"
    good.write_text((FIX / "r2.expected.json").read_text())
    args = ["--items", str(items), "--config", str(tmp_path), "--data", str(tmp_path / "data"), "--json"]
    out = CliRunner().invoke(app, ["ceremonies", "validate-capture", "--file", str(good), *args])
    assert out.exit_code == 0, out.output
    body = json.loads(out.output)
    assert body["questions"] == ["Did blake commit to: Write the runbook?"]
    assert len(body["result"]["new_items"]) == 1
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(result(new_items=[new(evidence="x" * 201)])))
    out = CliRunner().invoke(app, ["ceremonies", "validate-capture", "--file", str(bad), *args])
    assert out.exit_code == 1


def test_eval_script_smoke():
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "eval_capture.py")], capture_output=True, text=True)
    assert p.returncode == 0
    assert "r1.md" in p.stdout and "EXPECTED" in p.stdout


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_update_to_closed_item_rejected(status):
    with pytest.raises(CaptureError):
        validate_capture(result(updates=[upd("A1", status="done")]), [known("A1", status=status)], cfg())


def test_text_cap_300_ok_301_rejected():
    r, _ = validate_capture(result(decisions=["x" * 300]), [], cfg())
    assert len(r.decisions[0]) == 300
    with pytest.raises(CaptureError, match="decisions"):
        validate_capture(result(decisions=["x" * 301]), [], cfg())
    with pytest.raises(CaptureError, match="retro.themes"):
        validate_capture(result(meeting_type="retro", retro={"themes": ["x" * 301]}), [], cfg())
    with pytest.raises(CaptureError, match="note"):
        validate_capture(result(updates=[upd("A1", note="x" * 301)]), [known("A1")], cfg())
    with pytest.raises(CaptureError, match="title"):
        validate_capture(result(new_items=[new(title="x" * 301)]), [], cfg())


def test_text_is_stripped_before_cap_and_stored():
    r, _ = validate_capture(result(decisions=["  " + "x" * 300 + " "], new_items=[new(evidence="  hi  ")]), [], cfg())
    assert r.decisions == ["x" * 300] and r.new_items[0].evidence == "hi"


def test_evidence_200_accepted():
    r, _ = validate_capture(result(new_items=[new(evidence="x" * 200)]), [], cfg())
    assert len(r.new_items[0].evidence) == 200


def test_team_member_without_person_rejected():
    with pytest.raises(CaptureError):
        validate_capture(result(new_items=[new(owner_kind="team_member", person_id=None)]), [], cfg())


def test_r2_vague_caching_talk_is_not_an_item_or_question():
    raw = json.loads((FIX / "r2.expected.json").read_text())
    r, q = validate_capture(raw, fixture_known_items(), cfg())
    assert not any("caching" in i.title.lower() or "caching" in i.evidence.lower() for i in r.new_items)
    assert not any("caching" in x.lower() for x in q)


# Final finding 3 (Ruling P14): Notion Unique IDs ("A-12") normalize to "A12".
@pytest.mark.parametrize("raw", ["A-12", "A12"])
def test_action_item_id_normalizes(raw):
    assert known(raw).id == "A12"


@pytest.mark.parametrize("bad", ["A-", "B12", "A-1-2", "12", "a12"])
def test_action_item_id_rejects_other_shapes(bad):
    with pytest.raises(ValueError):
        known(bad)


def test_parse_tag_accepts_both_forms_and_tag_emits_compact():
    from em.ceremonies.items import parse_tag, tag
    assert parse_tag("Send the RFC [A-12]") == "A12"
    assert parse_tag("Send the RFC [A12]") == "A12"
    assert parse_tag("[A-1] then [A2]") == "A2"
    assert tag("A-12") == "[A12]" and tag("A12") == "[A12]"


def test_update_item_id_normalizes_against_known():
    r, _ = validate_capture(result(updates=[upd("A-1", status="done")]), [known("A-1")], cfg())
    assert [u.item_id for u in r.updates] == ["A1"]


# Final finding 19: the restated-item key includes owner_kind; duplicate updates are rejected.
def test_restated_title_with_other_owner_kind_is_new():
    # A1 is alex's own (report) item; Bryan committing to the same title for alex is a new item.
    r, _ = validate_capture(result(new_items=[new(title="Write the RFC", owner_kind="bryan", person_id="alex")]),
                            [known("A1", title="Write the RFC", person_id="alex")], cfg())
    assert len(r.new_items) == 1 and r.updates == []


def test_two_updates_for_one_item_rejected():
    with pytest.raises(CaptureError, match="more than one update for A1"):
        validate_capture(result(updates=[upd("A1", status="done"), upd("A-1", note="x")]), [known("A1")], cfg())


def test_restated_item_plus_explicit_update_rejected():
    with pytest.raises(CaptureError, match="more than one update for A1"):
        validate_capture(result(new_items=[new(title="Write the RFC", owner_kind="report", person_id="alex")],
                                updates=[upd("A1", status="done")]),
                         [known("A1", title="Write the RFC", person_id="alex")], cfg())


# Final finding 6 (Ruling P16): each question carries its cleaned low-confidence item, so
# "yes N" in em-approve can create it through validate-capture without re-extracting.
def test_cli_validate_capture_returns_low_confidence_items(tmp_path):
    (tmp_path / "data" / "config").mkdir(parents=True)
    (tmp_path / "data" / "config" / "ceremonies.yaml").write_text(
        "team: exa\nbryan_email: bryan@example.com\nmanager_email: manager@example.com\ntimezone: UTC\n")
    items = tmp_path / "items.json"
    items.write_text(json.dumps([i.model_dump(mode="json") for i in fixture_known_items()]))
    good = tmp_path / "good.json"
    good.write_text((FIX / "r2.expected.json").read_text())
    args = ["--items", str(items), "--config", str(tmp_path), "--data", str(tmp_path / "data"), "--json"]
    body = json.loads(CliRunner().invoke(app, ["ceremonies", "validate-capture", "--file", str(good), *args]).output)
    assert body["low_confidence"] == [{
        "question": "Did blake commit to: Write the runbook?",
        "item": {"title": "Write the runbook", "owner_kind": "report", "person_id": "blake", "due": None,
                 "confidence": "low", "evidence": "the runbook was mentioned in passing"}}]


# ------------------------------------------------------------ impact (Project 5)

MEMBERS = ["alex", "blake"]


def impact(**kw):
    base = dict(person_id="alex", theme="leadership", title="Led the release rollback", evidence="Alex ran the rollback")
    base.update(kw)
    return base


def impact_result(items, meeting_type="report_1on1", **kw):
    base = dict(event_id="e1", meeting_type=meeting_type, impact=items)
    if meeting_type == "retro":
        base["retro"] = {}
    base.update(kw)
    return base


def test_capture_impact_validation():
    res, _ = validate_capture(impact_result([impact(evidence=" quote ")]), [], cfg(), members=MEMBERS)
    assert res.impact[0].evidence == "quote" and res.impact[0].private_note_link is None
    res, _ = validate_capture(impact_result([impact()], meeting_type="retro"), [], cfg(), members=MEMBERS)
    assert len(res.impact) == 1
    for mt in ("manager_1on1", "daily"):
        with pytest.raises(CaptureError, match="impact"):
            validate_capture(impact_result([impact()], meeting_type=mt), [], cfg(), members=MEMBERS)
    with pytest.raises(CaptureError, match="not a team member"):
        validate_capture(impact_result([impact(person_id="zed")]), [], cfg(), members=MEMBERS)
    with pytest.raises(CaptureError, match="no team members"):
        validate_capture(impact_result([impact()]), [], cfg())
    for bad in ("", "   "):
        with pytest.raises(CaptureError, match="evidence"):
            validate_capture(impact_result([impact(evidence=bad)]), [], cfg(), members=MEMBERS)
    with pytest.raises(CaptureError, match="evidence"):
        validate_capture(impact_result([impact(evidence="x" * 201)]), [], cfg(), members=MEMBERS)
    with pytest.raises(CaptureError, match="title"):
        validate_capture(impact_result([impact(title="x" * 121)]), [], cfg(), members=MEMBERS)
