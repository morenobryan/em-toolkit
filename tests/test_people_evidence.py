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
from em.model import Project, ProjectMilestone, TimeOffCoverage
from em.people.config import EvidenceConfig, PeopleConfig, save_people, writable_people_path
from em.people.evidence import (
    FORGET_WARNING,
    FORGOTTEN_STATE,
    SEARCHED_STATE,
    EvidenceEntry,
    add_manual,
    entry_id,
    forget,
    import_entries,
    set_status,
    upsert_suggestions,
)
from em.people.finders import find_cross_team_reviews, find_evidence, searchable_quarter
from em.people.roles import LevelEntry, RoleChange
from em.plan.timeoff import TimeOff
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
        items = [_search_item("example-org/x", 1, "zed-other"), _search_item("example-org/x", 2, "yan-other"),
                 _search_item("Example-Org/Y", 7, "zed-other"),
                 _search_item("example-org/app", 8, "zed-other"),  # a team repo: never counted
                 _search_item("wil-personal/toy", 9, "wil-personal")]  # user-owned: owner is a login
        return httpx.Response(200, json={"total_count": 5, "incomplete_results": False, "items": items})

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
    assert e.counts == {"example-org/x": 2, "example-org/y": 1, "other repos": 1}
    assert e.title == "Reviewed 4 PRs in 3 repos outside the team in 2026-Q3"
    assert e.link.startswith("https://github.com/search?") and "reviewed-by%3Aada-synth" in e.link
    link_q = parse_qs(urlparse(e.link).query)["q"][0]
    assert link_q == q  # only the person's own login and the team's repos
    raw = e.model_dump_json()
    for other in ("zed-other", "yan-other", "wil-personal", "Secret plan"):
        assert other not in raw
    assert [x.id for x in store.load(EvidenceEntry)] == [e.id]  # stored before the quarter is marked

    assert find_cross_team_reviews(client, ctx, store, PeopleConfig(), NOW) == []
    assert len(seen) == 1  # one search per person per quarter


@respx.mock
def test_cross_team_reviews_partial_failure_keeps_earlier_people():
    ctx, store = people_ctx({"people": [{"id": "ada"}, {"id": "bo"}]}, NOW)

    def handler(request):
        if "bo-synth" in parse_qs(urlparse(str(request.url)).query)["q"][0]:
            return httpx.Response(422, json={"message": "Validation Failed"})
        return httpx.Response(200, json={"total_count": 1, "incomplete_results": False,
                                         "items": [_search_item("example-org/x", 1, "zed-other")]})

    respx.get(f"{API}/search/issues").mock(side_effect=handler)
    out = find_evidence(ctx, store, PeopleConfig(), NOW, client=GitHubClient("tok", sleep=lambda s: None))
    assert out["added"]["cross_team_reviews"] == 1 and list(out["errors"]) == ["bo"]
    assert [e.person for e in store.load(EvidenceEntry) if e.source == "cross_team_reviews"] == ["ada"]
    assert store.read_state(SEARCHED_STATE) == {"ada": ["2026-Q3"]}  # bo's quarter is not marked


@respx.mock
def test_cross_team_reviews_incomplete_results_not_marked():
    ctx, store = people_ctx({"people": [{"id": "ada"}]}, NOW)
    item = _search_item("example-org/x", 1, "zed-other")
    route = respx.get(f"{API}/search/issues").mock(side_effect=[
        httpx.Response(200, json={"total_count": 1, "incomplete_results": True, "items": [item]}),
        httpx.Response(200, json={"total_count": 2, "incomplete_results": False,
                                  "items": [item, _search_item("example-org/x", 2, "zed-other")]})])
    client = GitHubClient("tok", sleep=lambda s: None)
    errors: dict = {}
    assert find_cross_team_reviews(client, ctx, store, PeopleConfig(), NOW, errors=errors) == []
    assert "ada" in errors and store.read_state(SEARCHED_STATE) == {} and store.load(EvidenceEntry) == []
    [e] = find_cross_team_reviews(client, ctx, store, PeopleConfig(), NOW)
    assert e.counts == {"example-org/x": 2} and route.call_count == 2


@respx.mock
def test_cross_team_reviews_wait_14_days_after_quarter_end():
    assert searchable_quarter(date(2026, 10, 13)) == ("2026-Q2", date(2026, 4, 1), date(2026, 6, 30))
    assert searchable_quarter(date(2026, 10, 14)) == ("2026-Q3", date(2026, 7, 1), date(2026, 9, 30))
    assert searchable_quarter(date(2027, 1, 5)) == ("2026-Q3", date(2026, 7, 1), date(2026, 9, 30))
    assert searchable_quarter(date(2027, 1, 14)) == ("2026-Q4", date(2026, 10, 1), date(2026, 12, 31))
    early = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
    ctx, store = people_ctx({"people": [{"id": "ada"}]}, early)
    seen = []
    respx.get(f"{API}/search/issues").mock(side_effect=lambda r: seen.append(r) or httpx.Response(
        200, json={"total_count": 0, "incomplete_results": False, "items": []}))
    find_cross_team_reviews(GitHubClient("tok", sleep=lambda s: None), ctx, store, PeopleConfig(), early)
    assert parse_qs(urlparse(str(seen[0].url)).query)["q"][0].endswith("created:2026-04-01..2026-06-30")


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
    assert import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW)["imported"] == 1
    [e] = store.load(EvidenceEntry)
    assert (e.status, e.source, e.kind, e.theme, e.link) == (
        "suggested", "manual", "impact", "growth", "https://www.notion.so/private-note-1")
    set_status(store, e.id, "dismissed", NOW)
    assert import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW)["imported"] == 0  # never resurrected
    assert store.load(EvidenceEntry)[0].status == "dismissed"

    doc = {**ITEM, "theme": "leadership", "title": "RFC: queue design", "source_ref": "notion:abc"}
    assert import_entries(store, _write(tmp_path, [doc]), "design_docs", NOW)["imported"] == 1
    d = next(e for e in store.load(EvidenceEntry) if e.source == "design_docs")
    assert (d.status, d.kind) == ("suggested", "design_doc")

    added = add_manual(store, "ada", date(2026, 11, 25), "delivery", "Unblocked the release", "https://x/y",
                       accepted=True, now=NOW)
    assert added.status == "accepted" and added.source == "manual"


def test_two_impact_items_from_one_meeting_import_as_two(tmp_path):
    store = people_ctx({}, NOW)[1]
    other = {**ITEM, "title": "Second thing she did"}
    assert import_entries(store, _write(tmp_path, [ITEM, other]), "manual", NOW)["imported"] == 2
    assert import_entries(store, _write(tmp_path, [ITEM, other]), "manual", NOW)["imported"] == 0  # idempotent
    assert len({e.id for e in store.load(EvidenceEntry)}) == 2


def test_import_rejects_a_duplicate_person_source_ref_title_row(tmp_path):
    store = people_ctx({}, NOW)[1]
    with pytest.raises(ValueError, match="entry 1: duplicate row"):
        import_entries(store, _write(tmp_path, [ITEM, {**ITEM, "theme": "leadership"}]), "manual", NOW)
    assert store.load(EvidenceEntry) == []


def test_forget_marker_never_moves_back_and_today_is_required():
    store = people_ctx({}, NOW)[1]
    forget(store, "ada", today=date(2026, 11, 27))
    forget(store, "ada", today=date(2026, 11, 1))
    assert store.read_state(FORGOTTEN_STATE) == {"ada": "2026-11-27"}
    with pytest.raises(TypeError):
        forget(store, "ada")


def test_forget_then_import_brings_nothing_old_back(tmp_path):
    store = people_ctx({}, NOW)[1]
    forget(store, "ada", today=date(2026, 11, 27))
    doc = {**ITEM, "date": "2026-10-01", "theme": "leadership", "title": "RFC: old design", "source_ref": "notion:old"}
    out = import_entries(store, _write(tmp_path, [doc]), "design_docs", NOW, members={"ada", "bo"})
    assert out == {"imported": 0, "skipped_forgotten": 1, "skipped_not_member": 0, "skipped_existing": 0}
    out = import_entries(store, _write(tmp_path, [{**ITEM, "date": "2026-11-27"}]), "manual", NOW)
    assert out["imported"] == 0 and out["skipped_forgotten"] == 1  # on the forget date: skipped too
    assert store.load(EvidenceEntry) == []
    # After the forget date, new entries are accepted again.
    later = {**doc, "date": "2026-11-28", "source_ref": "notion:new"}
    assert import_entries(store, _write(tmp_path, [later]), "design_docs", NOW, members={"ada"})["imported"] == 1


def test_design_doc_import_only_for_current_members(tmp_path):
    store = people_ctx({}, NOW)[1]
    doc = {**ITEM, "person": "bo", "theme": "leadership", "title": "RFC: queue design", "source_ref": "notion:abc"}
    out = import_entries(store, _write(tmp_path, [doc]), "design_docs", NOW, people={"ada", "bo"}, members={"ada"})
    assert out == {"imported": 0, "skipped_forgotten": 0, "skipped_not_member": 1, "skipped_existing": 0}
    # The manual (capture) source accepts any team-config person.
    out = import_entries(store, _write(tmp_path, [{**ITEM, "person": "bo"}]), "manual", NOW, people={"ada", "bo"},
                         members={"ada"})
    assert out["imported"] == 1


def test_cli_import_skips_former_members(tmp_path):
    data = tmp_path / "data"
    ctx, _ = people_ctx({"people": [{"id": "ada"}, {"id": "bo", "team_end": date(2026, 10, 1)}]}, NOW, store_root=data)
    (data / "config" / "teams").mkdir(parents=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    save_people(PeopleConfig(), writable_people_path(data))
    f = _write(tmp_path, [{**ITEM, "person": "bo", "source_ref": "notion:bo"}, {**ITEM, "source_ref": "notion:ada"}])
    r = runner.invoke(app, ["person", "evidence", "import", "--config", str(CONFIG_DIR), "--data", str(data),
                            "--now", NOW.isoformat(), "--file", str(f), "--source", "design_docs"])
    assert r.exit_code == 0, r.output
    assert "imported 1 new suggestions" in r.output and "1 skipped (not a current member)" in r.output


def test_forget_removes_person_records_and_warns():
    store = people_ctx({}, NOW)[1]
    for p in ("ada", "bo"):
        add_manual(store, p, date(2026, 11, 2), "delivery", f"Shipped for {p}", "https://x", True, NOW)
        store.upsert([RoleChange(id=f"{p}:2026-01-01", person=p, on=date(2026, 1, 1), level="L3", recorded_at=NOW),
                      TimeOffCoverage(id=f"hr:{p}:2026-01-01:2026-12-31", person=p, source="hr",
                                      start=date(2026, 1, 1), end=date(2026, 12, 31), recorded_at=NOW),
                      TimeOff(id=f"to-{p}", person=p, start=date(2026, 2, 1), end=date(2026, 2, 2), source="manual",
                              note="HR note", recorded_at=NOW),
                      LevelEntry(id=f"github:{p}-synth", identity=f"github:{p}-synth", level="L3")])
    store.upsert([LevelEntry(id="linear:lin-ada", identity="linear:lin-ada", level="L3")])
    store.write_state(SEARCHED_STATE, {"ada": ["2026-Q3"], "bo": ["2026-Q3"]})
    out = forget(store, "ada", identities=["github:ada-synth", "linear:lin-ada"], today=date(2026, 11, 27))
    assert out == {"person": "ada", "evidence": 1, "role_changes": 1, "time_off_coverage": 1, "time_off": 1,
                   "levels": 2, "warning": FORGET_WARNING}
    assert FORGET_WARNING == ("Old versions remain in the data repo's git history; an admin can purge it "
                              "if retention rules require.")
    for cls in (EvidenceEntry, RoleChange, TimeOffCoverage, TimeOff):
        assert {r.person for r in store.load(cls)} == {"bo"}
    assert [lv.identity for lv in store.load(LevelEntry)] == ["github:bo-synth"]
    assert store.read_state(SEARCHED_STATE) == {"bo": ["2026-Q3"]}


@respx.mock
def test_forget_then_find_brings_nothing_old_back(tmp_path):
    ctx, store = _setup(tmp_path)
    find_evidence(ctx, store, _cfg(), NOW)
    ada = _mine(store, "ada")
    set_status(store, ada[0].id, "dismissed", NOW)
    set_status(store, ada[1].id, "accepted", NOW)
    forget(store, "ada", today=date(2026, 11, 27))
    assert store.read_state(FORGOTTEN_STATE) == {"ada": "2026-11-27"}

    find_evidence(ctx, store, _cfg(), NOW)  # same day: everything is on or before the forget date
    assert _mine(store, "ada") == []
    assert [e.source_ref for e in _mine(store, "bo")] == ["inc1"]  # others unaffected

    later = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    new = {"id": "inc4", "key": "EXA-94", "title": "Queue backlog", "assignee": "ada",
           "started": datetime(2026, 12, 1, 9, tzinfo=UTC), "done": datetime(2026, 12, 1, 15, tzinfo=UTC),
           "labels": ["incident"]}
    ctx2, _ = people_ctx({"issues": [*ISSUES, new]}, later, store_root=tmp_path)
    find_evidence(ctx2, store, _cfg(), later)  # undated project lead and older items stay gone
    assert [(e.source_ref, e.date) for e in _mine(store, "ada")] == [("inc4", date(2026, 12, 1))]

    # cross-team: quarters ending on or before the forget date are never searched again
    route = respx.get(f"{API}/search/issues").mock(
        return_value=httpx.Response(200, json={"total_count": 0, "incomplete_results": False, "items": []}))
    find_cross_team_reviews(GitHubClient("tok", sleep=lambda s: None), ctx2, store, PeopleConfig(), later)
    queries = [parse_qs(urlparse(str(c.request.url)).query)["q"][0] for c in route.calls]
    assert not any("ada-synth" in x for x in queries) and any("bo-synth" in x for x in queries)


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
    assert ("ada is still on the team; evidence after today will be collected again. Turn evidence sources "
            "off or remove them from the team config to stop.") in r.output
    bad = runner.invoke(app, ["person", "evidence", "list", "--data", str(data), "--status", "bogus"])
    assert bad.exit_code == 1 and "--status must be one of suggested, accepted, dismissed" in bad.output
    assert {x.person for x in store.load(EvidenceEntry)} == {"bo", "cy"}


def test_cli_find_errors_print_a_count(tmp_path, monkeypatch):
    data = tmp_path / "data"
    ctx, _ = _setup(data)
    (data / "config" / "teams").mkdir(parents=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    save_people(PeopleConfig(), writable_people_path(data))
    monkeypatch.setattr("em.people.cli.find_evidence", lambda *a, **k: {
        "added": {}, "skipped": {}, "errors": {"ada": "HTTP 502", "bo": "HTTP 502"}})
    r = runner.invoke(app, ["person", "evidence", "find", "--config", str(CONFIG_DIR), "--data", str(data),
                            "--now", NOW.isoformat()])
    assert r.exit_code == 0, r.output
    assert "cross_team_reviews: 2 people not searched; retried on the next run" in r.output
    assert "ada" not in r.output and "bo" not in r.output


def test_finders_link_to_linear_urls_and_relink_stored_references():
    import dataclasses
    ctx, store = _setup()
    find_evidence(ctx, store, _cfg(), NOW)  # synced before urls were fetched: references
    old = {e.id: e for e in store.load(EvidenceEntry)}
    assert old and all(e.link.startswith("linear:") for e in old.values())
    inc = next(e for e in _mine(store, "bo") if e.source == "incidents")
    set_status(store, inc.id, "accepted", NOW, note="kept")
    manual = add_manual(store, "bo", date(2026, 11, 2), "delivery", "Shipped x", "linear:issue/EXA-1", True, NOW)

    store.upsert([p.model_copy(update={"url": "https://linear.app/o/project/search-revamp-abc"})
                  for p in PROJECTS if isinstance(p, Project)])
    ctx2 = dataclasses.replace(ctx, issues=[i.model_copy(update={"url": f"https://linear.app/o/issue/{i.key}/x"})
                                            for i in ctx.issues])
    out = find_evidence(ctx2, store, _cfg(), NOW)
    assert sum(out["added"].values()) == 0  # same ids: nothing new
    new = {e.id: e for e in store.load(EvidenceEntry)}
    assert set(new) == set(old) | {manual.id}
    for i, e in old.items():
        assert e.link.startswith("linear:") and new[i].link.startswith("https://linear.app/"), new[i].link
        if i != inc.id:
            assert new[i].model_copy(update={"link": e.link}) == e  # only the link changed
    assert new[inc.id].link == "https://linear.app/o/issue/EXA-91/x" and (new[inc.id].status, new[inc.id].note) == ("accepted", "kept")
    assert new[manual.id].link == "linear:issue/EXA-1"  # not a found entry: untouched
    ms = next(e for e in new.values() if e.source_ref == "milestone:ms-1")
    assert ms.link == "https://linear.app/o/project/search-revamp-abc"  # the project's url


def test_manual_reimport_skips_items_stored_under_the_legacy_id(tmp_path):
    store = people_ctx({}, NOW)[1]
    assert import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW)["imported"] == 1
    [new] = store.load(EvidenceEntry)
    # An entry an older version stored: id from source and source_ref only, and already accepted.
    store.delete(EvidenceEntry, [new.id])
    legacy = new.model_copy(update={"id": entry_id("manual", ITEM["source_ref"], "ada"), "status": "accepted"})
    store.upsert([legacy])
    assert import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW)["imported"] == 0
    assert [(e.id, e.status) for e in store.load(EvidenceEntry)] == [(legacy.id, "accepted")]
    # The same person, source_ref and title under any other id (a changed theme) is the same item.
    store.delete(EvidenceEntry, [legacy.id])
    store.upsert([legacy.model_copy(update={"id": "other", "theme": "leadership"})])
    assert import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW)["imported"] == 0
    # A different title from the same meeting is new.
    assert import_entries(store, _write(tmp_path, [{**ITEM, "title": "Another thing"}]), "manual", NOW)["imported"] == 1


def test_manual_reimport_imports_a_new_title_from_a_meeting_with_a_legacy_entry(tmp_path):
    """M5: the legacy entry (id from source_ref alone) only covers its own title; another item
    from the same meeting is imported, and what is already stored is counted as skipped."""
    store = people_ctx({}, NOW)[1]
    assert import_entries(store, _write(tmp_path, [ITEM]), "manual", NOW)["imported"] == 1
    [new] = store.load(EvidenceEntry)
    store.delete(EvidenceEntry, [new.id])
    store.upsert([new.model_copy(update={"id": entry_id("manual", ITEM["source_ref"], "ada")})])
    out = import_entries(store, _write(tmp_path, [ITEM, {**ITEM, "title": "Mentored a new hire", "theme": "growth"}]),
                         "manual", NOW)
    assert out["imported"] == 1 and out["skipped_existing"] == 1
    assert sorted(e.title for e in store.load(EvidenceEntry)) == sorted([ITEM["title"], "Mentored a new hire"])
    again = import_entries(store, _write(tmp_path, [ITEM, {**ITEM, "title": "Mentored a new hire", "theme": "growth"}]),
                           "manual", NOW)
    assert again["imported"] == 0 and again["skipped_existing"] == 2
