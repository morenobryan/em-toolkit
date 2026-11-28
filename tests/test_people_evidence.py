import json
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from em.model import Project, ProjectMilestone
from em.people.availability import TimeOffCoverage
from em.people.config import EvidenceConfig, PeopleConfig, save_people, writable_people_path
from em.people.evidence import (
    FORGET_WARNING,
    SEARCHED_STATE,
    EvidenceEntry,
    add_manual,
    forget,
    import_entries,
    set_status,
    upsert_suggestions,
)
from em.people.finders import find_cross_team_reviews, find_evidence
from em.people.roles import LevelEntry, RoleChange
from em.sources.github import GitHubClient
from fixtures.peoplefix import people_ctx
from fixtures.synth import CATALOGUE

runner = CliRunner()
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
CONFIG_DIR = Path(CATALOGUE).parent
API = "https://api.github.com"


def at(day: int, hour: int = 10) -> datetime:
    return datetime(2026, 11, day, hour, 0, tzinfo=UTC)


def _cfg(**off) -> PeopleConfig:
    sources = {"cross_team_reviews": "off", **{k: "off" for k in off}}
    return PeopleConfig(evidence=EvidenceConfig(sources=sources))


ISSUES = [
    {"id": "p1a", "assignee": "bo", "started": at(10), "done": at(12), "project": "proj-1"},
    {"id": "p1b", "assignee": "ada", "started": at(11), "done": at(16), "project": "proj-1", "milestone": "ms-1"},
    {"id": "inc1", "key": "EXA-91", "title": "Checkout down", "assignee": "bo", "started": at(18), "done": at(19),
     "labels": ["incident"]},
    {"id": "inc2", "key": "EXA-92", "title": "Login errors", "assignee": "cy", "state": "done", "started": at(18),
     "labels": ["Incident"],
     "events": [{"at": at(20), "kind": "state", "from": "state-in-progress", "to": "state-done", "by": "ada"}]},
    {"id": "inc3", "assignee": "ada", "started": at(18), "labels": ["incident"]},  # still open
]
PROJECTS = [Project(id="proj-1", name="Search revamp", status="completed", target_date=date(2026, 11, 13),
                    lead_id="lin-ada"),
            ProjectMilestone(id="ms-1", project_id="proj-1", name="Beta", target_date=date(2026, 11, 20))]


def _setup(tmp_path=None):
    ctx, store = people_ctx({"issues": ISSUES}, NOW, store_root=tmp_path)
    store.upsert(PROJECTS)
    return ctx, store


def _mine(store, person):
    return sorted((e for e in store.load(EvidenceEntry) if e.person == person), key=lambda e: e.source_ref)


def test_finders_idempotent_and_never_resurrect_dismissed():
    ctx, store = _setup()
    first = find_evidence(ctx, store, _cfg(), NOW)
    assert first["skipped"] == {"cross_team_reviews": "off"}
    ada = _mine(store, "ada")
    assert [(e.source, e.source_ref, e.theme, e.status) for e in ada] == [
        ("incidents", "inc2", "leadership", "suggested"),
        ("milestones", "milestone:ms-1", "delivery", "suggested"),
        ("linear_project_lead", "proj-1", "leadership", "suggested"),
        ("milestones", "project:proj-1", "delivery", "suggested"),
    ]
    assert ada[3].title == "Shipped Search revamp on 2026-11-16 (target 2026-11-13)"
    assert ada[1].title == "Shipped Beta on 2026-11-16 (target 2026-11-20)"
    assert [e.source_ref for e in _mine(store, "bo")] == ["inc1"]  # owner
    assert [e.source_ref for e in _mine(store, "cy")] == ["inc2"]  # owner; ada resolved it
    total = len(store.load(EvidenceEntry))

    second = find_evidence(ctx, store, _cfg(), NOW)
    assert sum(second["added"].values()) == 0 and len(store.load(EvidenceEntry)) == total

    set_status(store, ada[0].id, "dismissed", NOW)
    find_evidence(ctx, store, _cfg(), NOW)
    again = {e.id: e for e in store.load(EvidenceEntry)}
    assert len(again) == total and again[ada[0].id].status == "dismissed"
    assert upsert_suggestions(store, [ada[0].model_copy(update={"status": "suggested", "title": "x"})]) == 0
    assert {e.id: e for e in store.load(EvidenceEntry)}[ada[0].id].title == ada[0].title


def test_accepted_entry_survives_lead_change():
    ctx, store = _setup()
    find_evidence(ctx, store, _cfg(), NOW)
    lead = next(e for e in _mine(store, "ada") if e.source == "linear_project_lead")
    set_status(store, lead.id, "accepted", NOW, note="Ran the kickoff")
    store.upsert([PROJECTS[0].model_copy(update={"lead_id": "lin-bo"})])
    find_evidence(ctx, store, _cfg(), NOW)
    kept = {e.id: e for e in store.load(EvidenceEntry)}[lead.id]
    assert (kept.status, kept.note, kept.person) == ("accepted", "Ran the kickoff", "ada")
    assert kept.reviewed_at == NOW
    bo = [e for e in _mine(store, "bo") if e.source == "linear_project_lead"]
    assert [(e.source_ref, e.status) for e in bo] == [("proj-1", "suggested")]


def _search_item(repo: str, n: int, author: str) -> dict:
    return {"number": n, "repository_url": f"{API}/repos/{repo}", "user": {"login": author},
            "html_url": f"https://github.com/{repo}/pull/{n}", "title": f"Secret plan {n}"}


@respx.mock
def test_cross_team_reviews_counts_only():
    ctx, store = people_ctx({"people": [{"id": "ada"}, {"id": "bo", "github": None}]}, NOW)
    seen = []

    def handler(request):
        seen.append(request)
        items = [_search_item("other-org/x", 1, "zed-other"), _search_item("other-org/x", 2, "yan-other"),
                 _search_item("Other-Org/Y", 7, "zed-other")]
        return httpx.Response(200, json={"total_count": 3, "incomplete_results": False, "items": items})

    respx.get(f"{API}/search/issues").mock(side_effect=handler)
    client = GitHubClient("tok", sleep=lambda s: None)
    out = find_cross_team_reviews(client, ctx, store, PeopleConfig(), NOW)
    assert len(seen) == 1  # bo has no GitHub login: no search
    q = parse_qs(urlparse(str(seen[0].url)).query)["q"][0]
    assert q == ("is:pr reviewed-by:ada-synth -author:ada-synth -repo:example-org/app "
                 "created:2026-07-01..2026-09-30")
    [e] = out
    assert (e.person, e.theme, e.source, e.source_ref, e.date) == (
        "ada", "collaboration", "cross_team_reviews", "2026-Q3", date(2026, 9, 30))
    assert e.counts == {"other-org/x": 2, "other-org/y": 1}
    assert e.title == "Reviewed 3 PRs in 2 repos outside the team in 2026-Q3"
    assert e.link.startswith("https://github.com/search?") and "reviewed-by%3Aada-synth" in e.link
    raw = e.model_dump_json()
    assert "zed-other" not in raw and "yan-other" not in raw and "Secret plan" not in raw

    upsert_suggestions(store, out)
    assert find_cross_team_reviews(client, ctx, store, PeopleConfig(), NOW) == []
    assert len(seen) == 1  # one search per person per quarter


@respx.mock
def test_cross_team_reviews_zero_is_searched_once():
    ctx, store = people_ctx({"people": [{"id": "ada"}]}, NOW)
    route = respx.get(f"{API}/search/issues").mock(
        return_value=httpx.Response(200, json={"total_count": 0, "incomplete_results": False, "items": []}))
    client = GitHubClient("tok", sleep=lambda s: None)
    assert find_cross_team_reviews(client, ctx, store, PeopleConfig(), NOW) == []
    assert find_cross_team_reviews(client, ctx, store, PeopleConfig(), NOW) == []
    assert route.call_count == 1


def _write(tmp_path, items) -> Path:
    f = tmp_path / "items.json"
    f.write_text(json.dumps(items), encoding="utf-8")
    return f


ITEM = {"person": "ada", "date": "2026-11-20", "theme": "growth", "title": "Mentored the new joiner",
        "link": "https://www.notion.so/private-note-1", "source_ref": "1on1-2026-11-20-1"}


def test_manual_import_rejects_quote_field(tmp_path):
    store = people_ctx({}, NOW)[1]
    with pytest.raises(ValueError, match="quote"):
        import_entries(store, _write(tmp_path, [ITEM, {**ITEM, "source_ref": "x", "quote": "She said..."}]),
                       "manual", NOW)
    assert store.load(EvidenceEntry) == []
    with pytest.raises(ValueError):
        import_entries(store, _write(tmp_path, [{**ITEM, "title": "line one\nline two"}]), "manual", NOW)
    with pytest.raises(ValueError):
        import_entries(store, _write(tmp_path, [{**ITEM, "title": "x" * 121}]), "manual", NOW)
    with pytest.raises(ValueError, match="unknown person"):
        import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW, people={"bo"})
    assert store.load(EvidenceEntry) == []


def test_capture_impact_lands_suggested(tmp_path):
    store = people_ctx({}, NOW)[1]
    assert import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW) == 1
    [e] = store.load(EvidenceEntry)
    assert (e.status, e.source, e.kind, e.theme, e.link) == (
        "suggested", "manual", "impact", "growth", "https://www.notion.so/private-note-1")
    set_status(store, e.id, "dismissed", NOW)
    assert import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW) == 0  # never resurrected
    assert store.load(EvidenceEntry)[0].status == "dismissed"

    doc = {**ITEM, "theme": "leadership", "title": "RFC: queue design", "source_ref": "notion:abc"}
    assert import_entries(store, _write(tmp_path, [doc]), "design_docs", NOW) == 1
    d = next(e for e in store.load(EvidenceEntry) if e.source == "design_docs")
    assert (d.status, d.kind) == ("suggested", "design_doc")

    added = add_manual(store, "ada", date(2026, 11, 25), "delivery", "Unblocked the release", "https://x/y",
                       accepted=True, now=NOW)
    assert added.status == "accepted" and added.source == "manual"


def test_forget_removes_person_records_and_warns():
    store = people_ctx({}, NOW)[1]
    for p in ("ada", "bo"):
        add_manual(store, p, date(2026, 11, 2), "delivery", f"Shipped for {p}", "https://x", True, NOW)
        store.upsert([RoleChange(id=f"{p}:2026-01-01", person=p, on=date(2026, 1, 1), level="L3", recorded_at=NOW),
                      TimeOffCoverage(id=f"hr:{p}:2026-01-01:2026-12-31", person=p, source="hr",
                                      start=date(2026, 1, 1), end=date(2026, 12, 31), recorded_at=NOW),
                      LevelEntry(id=f"github:{p}-synth", identity=f"github:{p}-synth", level="L3")])
    store.upsert([LevelEntry(id="linear:lin-ada", identity="linear:lin-ada", level="L3")])
    store.write_state(SEARCHED_STATE, {"ada": ["2026-Q3"], "bo": ["2026-Q3"]})
    out = forget(store, "ada", identities=["github:ada-synth", "linear:lin-ada"])
    assert out == {"person": "ada", "evidence": 1, "role_changes": 1, "time_off_coverage": 1, "levels": 2,
                   "warning": FORGET_WARNING}
    assert FORGET_WARNING == ("Old versions remain in the data repo's git history; an admin can purge it "
                              "if retention rules require.")
    for cls in (EvidenceEntry, RoleChange, TimeOffCoverage):
        assert {r.person for r in store.load(cls)} == {"bo"}
    assert [lv.identity for lv in store.load(LevelEntry)] == ["github:bo-synth"]
    assert store.read_state(SEARCHED_STATE) == {"bo": ["2026-Q3"]}


def test_sources_off_are_skipped():
    ctx, store = _setup()
    out = find_evidence(ctx, store, _cfg(milestones=1, incidents=1), NOW)
    assert out["skipped"] == {"cross_team_reviews": "off", "incidents": "off", "milestones": "off"}
    assert {e.source for e in store.load(EvidenceEntry)} == {"linear_project_lead"}
    # cross-team reviews on but no GitHub client: skipped with a note, no request made
    out = find_evidence(ctx, store, PeopleConfig(), NOW, client=None)
    assert out["skipped"] == {"cross_team_reviews": "GITHUB_TOKEN not set"}


def test_cli_evidence_flow(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    data = tmp_path / "data"
    ctx, store = _setup(data)
    (data / "config" / "teams").mkdir(parents=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    save_people(PeopleConfig(), writable_people_path(data))
    base = ["--config", str(CONFIG_DIR), "--data", str(data)]

    r = runner.invoke(app, ["person", "evidence", "find", *base, "--now", NOW.isoformat()])
    assert r.exit_code == 0, r.output
    assert "cross_team_reviews: skipped (GITHUB_TOKEN not set)" in r.output
    r = runner.invoke(app, ["person", "evidence", "list", "--data", str(data), "--person", "ada", "--json"])
    rows = json.loads(r.output)
    assert len(rows) == 4 and {x["person"] for x in rows} == {"ada"}
    eid = rows[0]["id"]
    assert runner.invoke(app, ["person", "evidence", "accept", eid, "--data", str(data)]).exit_code == 0
    r = runner.invoke(app, ["person", "evidence", "edit", eid, "--theme", "growth", "--note", "n",
                            "--data", str(data)])
    assert r.exit_code == 0, r.output
    e = {x.id: x for x in store.load(EvidenceEntry)}[eid]
    assert (e.status, e.theme, e.note) == ("accepted", "growth", "n")
    assert runner.invoke(app, ["person", "evidence", "dismiss", "nope", "--data", str(data)]).exit_code == 1
    r = runner.invoke(app, ["person", "evidence", "list", "--data", str(data), "--status", "accepted"])
    assert r.exit_code == 0 and eid in r.output

    r = runner.invoke(app, ["person", "evidence", "add", *base, "--person", "bo", "--date", "2026-11-20",
                            "--theme", "collaboration", "--title", "Paired with support", "--link", "https://n/1"])
    assert r.exit_code == 0, r.output
    assert any(x.person == "bo" and x.status == "accepted" and x.source == "manual"
               for x in store.load(EvidenceEntry))
    bad = runner.invoke(app, ["person", "evidence", "add", *base, "--person", "zz", "--date", "2026-11-20",
                              "--theme", "growth", "--title", "t", "--link", "l"])
    assert bad.exit_code == 1

    f = _write(tmp_path, [ITEM])
    r = runner.invoke(app, ["person", "evidence", "import", *base, "--file", str(f), "--source", "design_docs"])
    assert r.exit_code == 0 and "imported 1" in r.output
    f = _write(tmp_path, [{**ITEM, "quote": "q"}])
    r = runner.invoke(app, ["person", "evidence", "import", *base, "--file", str(f), "--source", "manual"])
    assert r.exit_code == 1

    assert runner.invoke(app, ["person", "forget", "ada", *base]).exit_code == 1  # needs --yes
    r = runner.invoke(app, ["person", "forget", "ada", *base, "--yes"])
    assert r.exit_code == 0, r.output
    assert FORGET_WARNING in r.output
    assert {x.person for x in store.load(EvidenceEntry)} == {"bo", "cy"}
