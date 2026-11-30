import json
import re
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from em.model import Cycle, Issue, IssueComment, IssueEvent, LinearUser, Project, ProjectMilestone, State, TeamSettings
from em.sources import SourceError, backfill_since
from em.sources.linear import LinearClient, fetch_settings, sync_linear
from em.store.jsonl import JsonlStore
from conftest import NOW, example_team

FIX = Path(__file__).parent / "fixtures" / "linear"
URL = "https://api.linear.app/graphql"
P1 = "tests/fixtures/linear/issues_page1.json"
P2 = "tests/fixtures/linear/issues_page2.json"


def load(name):
    return json.loads((FIX / name).read_text())


def client(sleep=lambda s: None):
    return LinearClient("key-123", sleep=sleep)


def fixture_nodes() -> dict[str, dict]:
    """Every fixture issue node by id: what Linear holds, for the by-id recheck (I3)."""
    return {n["id"]: n for p in ("issues_page1.json", "issues_page2.json") for n in load(p)["data"]["issues"]["nodes"]}


def by_id_response(nodes: dict[str, dict], ids: list[str]) -> httpx.Response:
    found = [nodes[i] for i in ids if i in nodes]
    return httpx.Response(200, json={"data": {"issues": {"nodes": found,
                                                         "pageInfo": {"hasNextPage": False, "endCursor": None}}}})


def _route(r, issue_pages, tail=None, by_id=None):
    settings = load("settings.json")
    pages = [load(p) for p in issue_pages]
    state = {"i": 0}
    known = fixture_nodes()

    def handler(request):
        body = json.loads(request.content)
        if "team(id" in body["query"]:
            return httpx.Response(200, json=settings)
        if "IssuesById" in body["query"]:
            return (by_id or (lambda ids: by_id_response(known, ids)))(body["variables"]["ids"])
        i = state["i"]
        state["i"] += 1
        if i < len(pages):
            return httpx.Response(200, json=pages[i])
        return tail(request)

    r.post(URL).mock(side_effect=handler)


def mock_linear_pages(r, *paths):
    _route(r, [Path(p).name for p in paths])


def mock_linear_page_then_429(r):
    _route(r, ["issues_page1.json"], tail=lambda req: httpx.Response(429))


def issue_calls():
    return [c for c in respx.calls if "team(id" not in (q := json.loads(c.request.content)["query"])
            and "IssuesById" not in q]


@respx.mock
def test_sync_linear_paginates_and_maps_history(tmp_path):
    mock_linear_pages(respx, P1, P2)
    r = sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    assert r.ok and r.records["issues"] == 150
    store = JsonlStore(tmp_path)
    events = store.load(IssueEvent)
    assert {e.kind for e in events} == {"state", "estimate", "cycle", "assignee"}
    ids = {e.id for e in events}
    assert {"h1:state", "h2:estimate", "h2:cycle", "h2:assignee"} <= ids
    assert not any(e.id.startswith("h3") for e in events)
    est = next(e for e in events if e.id == "h2:estimate")
    assert (est.from_value, est.to_value) == (2, 3)
    assert r.cursor == max(i.updated_at for i in store.load(Issue)).strftime("%Y-%m-%dT%H:%M:%SZ")
    first = next(i for i in store.load(Issue) if i.id == "iss-001")
    assert first.key == "EXA-1" and first.labels == ["feature", "incident"]
    assert first.pr_urls == ["https://github.com/example/repo/pull/12"]
    assert first.relations[0].issue_id == "iss-002" and first.project_id == "proj-1"
    assert len(store.load(Cycle)) == 1 and len(store.load(Project)) == 2
    assert len(store.load(State)) == 3 and len(store.load(LinearUser)) == 2
    assert store.load(TeamSettings)[0].cycle_duration_weeks == 2


@respx.mock
def test_uses_backfill_then_cursor_and_auth_header(tmp_path):
    mock_linear_pages(respx, P1, P2)
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    assert json.loads(issue_calls()[0].request.content)["variables"]["since"] == "2025-11-24T12:00:00Z"
    assert issue_calls()[0].request.headers["Authorization"] == "key-123"
    respx.reset()
    mock_linear_pages(respx, P1, P2)
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {"linear:EXA": "2026-11-01T00:00:00Z"}, NOW)
    assert json.loads(issue_calls()[0].request.content)["variables"]["since"] == "2026-11-01T00:00:00Z"


@respx.mock
def test_rate_limit_mid_pagination_keeps_stored_pages_but_not_the_cursor(tmp_path):
    """I2: each fully read page is stored, but the cursor stays: the issue order is not known to
    be oldest first, so a later page may hold older updates."""
    mock_linear_page_then_429(respx)
    sleeps = []
    store = JsonlStore(tmp_path)
    r = sync_linear(client(sleep=sleeps.append), store, example_team(),
                    {"linear:EXA": "2026-11-01T00:00:00Z"}, NOW)
    assert not r.ok and r.cursor == "2026-11-01T00:00:00Z" and r.error
    page1 = {n["id"] for n in load("issues_page1.json")["data"]["issues"]["nodes"]}
    assert {i.id for i in store.load(Issue)} == page1
    assert len(store.load(State)) == 3  # the team settings are read first
    assert sleeps == [1, 2, 4, 8, 16]


@respx.mock
def test_graphql_ratelimited_code_retries_then_succeeds():
    calls = {"n": 0}

    def h(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"errors": [{"extensions": {"code": "RATELIMITED"}}]})
        return httpx.Response(200, json={"data": {"ok": 1}})

    respx.post(URL).mock(side_effect=h)
    sleeps = []
    assert client(sleep=sleeps.append).query("q", {}) == {"ok": 1}
    assert sleeps == [1]


@respx.mock
def test_other_graphql_error_raises():
    respx.post(URL).mock(return_value=httpx.Response(200, json={"errors": [{"message": "boom"}]}))
    with pytest.raises(SourceError):
        client().query("q", {})


@respx.mock
def test_fetch_settings():
    respx.post(URL).mock(return_value=httpx.Response(200, json=load("settings.json")))
    ts, states, labels, users = fetch_settings(client(), "team-example-0001")
    assert ts.estimation_type == "exponential" and ts.cycles_enabled
    assert [s.type for s in states] == ["unstarted", "started", "completed"]
    assert {u.name for u in users} == {"Alex Example", "Blake Sample"}
    assert labels[0].team_id == "team-example-0001"


@pytest.mark.parametrize("status", [200, 400])
@respx.mock
def test_ratelimited_code_retried_at_any_status(status):
    calls = {"n": 0}

    def h(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(status, json={"errors": [{"extensions": {"code": "RATELIMITED"}}]})
        return httpx.Response(200, json={"data": {"ok": 1}})

    respx.post(URL).mock(side_effect=h)
    sleeps = []
    assert client(sleep=sleeps.append).query("q", {}) == {"ok": 1}
    assert sleeps == [1]


def _cycle_node(n):
    return {"id": f"cyc-{n}", "number": n, "startsAt": "2026-01-05T00:00:00.000Z",
            "endsAt": "2026-01-19T00:00:00.000Z"}


EMPTY_ISSUES = {"data": {"issues": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}


@respx.mock
def test_team_sub_connections_paginated(tmp_path):
    # final finding 4: 60 cycles over two pages; the second page is fetched by cursor.
    settings = load("settings.json")
    settings["data"]["team"]["cycles"] = {
        "nodes": [_cycle_node(n) for n in range(1, 51)],
        "pageInfo": {"hasNextPage": True, "endCursor": "cyc-cur-50"}}
    page2 = {"data": {"team": {"cycles": {
        "nodes": [_cycle_node(n) for n in range(51, 61)],
        "pageInfo": {"hasNextPage": False, "endCursor": "cyc-cur-60"}}}}}
    seen = []

    def handler(request):
        body = json.loads(request.content)
        q, v = body["query"], body["variables"]
        if "issues(" in q:
            return httpx.Response(200, json=EMPTY_ISSUES)
        if v.get("cursor") == "cyc-cur-50":
            seen.append(q)
            return httpx.Response(200, json=page2)
        return httpx.Response(200, json=settings)

    respx.post(URL).mock(side_effect=handler)
    r = sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    assert r.ok and r.records["cycles"] == 60
    assert len(JsonlStore(tmp_path).load(Cycle)) == 60
    assert len(seen) == 1 and "cycles(" in seen[0]


def _hist(i):
    return {"id": f"hx{i}", "createdAt": f"2026-11-0{i}T10:00:00.000Z", "fromStateId": "st-todo",
            "toStateId": "st-prog", "fromEstimate": None, "toEstimate": None, "fromCycleId": None,
            "toCycleId": None, "fromAssigneeId": None, "toAssigneeId": None}


@respx.mock
def test_issue_history_paginated(tmp_path):
    # final finding 9: an issue with more history than one page gets follow-up queries.
    page = load("issues_page1.json")
    node = page["data"]["issues"]["nodes"][0]
    node["history"] = {"nodes": [_hist(1)], "pageInfo": {"hasNextPage": True, "endCursor": "hc-1"}}
    page["data"]["issues"]["nodes"] = [node]
    page["data"]["issues"]["pageInfo"] = {"hasNextPage": False, "endCursor": None}
    more = {"data": {"issue": {"history": {"nodes": [_hist(2)],
                                           "pageInfo": {"hasNextPage": False, "endCursor": "hc-2"}}}}}
    asked = []

    def handler(request):
        body = json.loads(request.content)
        q, v = body["query"], body["variables"]
        if "issues(" in q:
            return httpx.Response(200, json=page)
        if "issue(id" in q:
            asked.append(v)
            return httpx.Response(200, json=more)
        return httpx.Response(200, json=load("settings.json"))

    respx.post(URL).mock(side_effect=handler)
    r = sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    ids = {e.id for e in JsonlStore(tmp_path).load(IssueEvent)}
    assert r.ok and {"hx1:state", "hx2:state"} <= ids
    assert asked == [{"id": node["id"], "cursor": "hc-1"}]


@pytest.mark.parametrize("status", [400, 500])
@respx.mock
def test_other_http_errors_raise(status):
    respx.post(URL).mock(return_value=httpx.Response(status, json={"errors": [{"message": "bad"}]}))
    with pytest.raises(SourceError):
        client().query("q", {})


def _planning_pages():
    page = load("issues_page1.json")
    page["data"]["issues"]["pageInfo"] = {"hasNextPage": False, "endCursor": None}
    first = page["data"]["issues"]["nodes"][0]
    first["sortOrder"] = -12.5
    first["projectMilestone"] = {"id": "ms1"}
    first["history"]["nodes"].append(
        {"id": "hp1", "createdAt": "2026-11-04T10:00:00.000Z", "fromProjectId": None, "toProjectId": "p1"})
    settings = load("settings.json")
    p = settings["data"]["team"]["projects"]["nodes"][0]
    p["id"] = "p1"
    p["startDate"] = "2026-10-01"
    p["projectMilestones"] = {"nodes": [
        {"id": "ms1", "name": "MVP", "targetDate": "2027-03-06", "sortOrder": 1.0}]}
    return page, settings


def _planning_route(r, page, settings):
    def handler(request):
        if "team(id" in json.loads(request.content)["query"]:
            return httpx.Response(200, json=settings)
        return httpx.Response(200, json=page)

    r.post(URL).mock(side_effect=handler)


@respx.mock
def test_issue_sort_order_and_milestone_parsed(tmp_path):
    page, settings = _planning_pages()
    _planning_route(respx, page, settings)
    assert sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW).ok
    first = next(i for i in JsonlStore(tmp_path).load(Issue) if i.id == "iss-001")
    assert first.sort_order == -12.5 and first.project_milestone_id == "ms1"


@respx.mock
def test_project_start_date_and_milestones_stored(tmp_path):
    page, settings = _planning_pages()
    _planning_route(respx, page, settings)
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    store = JsonlStore(tmp_path)
    assert store.load(ProjectMilestone) == [
        ProjectMilestone(id="ms1", project_id="p1", name="MVP", target_date=date(2027, 3, 6), sort_order=1.0)]
    assert next(p for p in store.load(Project) if p.id == "p1").start_date == date(2026, 10, 1)


@respx.mock
def test_project_history_events(tmp_path):
    page, settings = _planning_pages()
    _planning_route(respx, page, settings)
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    ev = next(e for e in JsonlStore(tmp_path).load(IssueEvent) if e.kind == "project")
    assert (ev.issue_id, ev.from_value, ev.to_value) == ("iss-001", None, "p1")


def test_old_store_without_new_fields_loads(tmp_path):
    store = JsonlStore(tmp_path)
    store.upsert([Issue(id="a", key="EXA-9", team_id="t", title="x", state_id="s",
                        created_at=NOW, updated_at=NOW)])
    f = next((tmp_path / "raw" / "linear" / "issues").glob("*.jsonl"))
    row = json.loads(f.read_text().strip())
    row.pop("sort_order", None)
    row.pop("project_milestone_id", None)
    row.pop("archived_at", None)
    row.pop("trashed", None)
    f.write_text(json.dumps(row) + "\n")
    got = store.load(Issue)[0]
    assert got.sort_order is None and got.project_milestone_id is None
    assert got.archived_at is None and got.trashed is False


@respx.mock
def test_sync_full_history_ignores_cursor(tmp_path):
    page, settings = _planning_pages()
    _planning_route(respx, page, settings)
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {"linear:EXA": "2026-11-01T00:00:00Z"}, NOW,
                full_history=True)
    team = example_team()
    assert (json.loads(issue_calls()[0].request.content)["variables"]["since"]
            == backfill_since(NOW, team.backfill_months))


def _signal_pages():
    page, settings = _planning_pages()
    first = page["data"]["issues"]["nodes"][0]
    first["history"]["nodes"][0]["actor"] = {"id": "lin-alex"}
    first["history"]["nodes"][1]["actor"] = None
    first["comments"] = {"nodes": [
        {"id": "c1", "createdAt": "2026-11-05T09:00:00.000Z", "user": {"id": "lin-blake"}},
        {"id": "c2", "createdAt": "2026-11-06T09:00:00.000Z", "user": None}]}
    settings["data"]["team"]["projects"]["nodes"][0]["lead"] = {"id": "lin-alex"}
    return page, settings


@respx.mock
def test_history_actor_parsed(tmp_path):
    page, settings = _signal_pages()
    _planning_route(respx, page, settings)
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    evs = {e.id: e for e in JsonlStore(tmp_path).load(IssueEvent)}
    assert evs["h1:state"].actor_id == "lin-alex"
    assert evs["h2:estimate"].actor_id is None


@respx.mock
def test_comments_stored_without_body(tmp_path):
    page, settings = _signal_pages()
    _planning_route(respx, page, settings)
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    got = {c.id: c for c in JsonlStore(tmp_path).load(IssueComment)}
    assert (got["c1"].issue_id, got["c1"].author_id) == ("iss-001", "lin-blake")
    assert got["c2"].author_id is None
    rows = [json.loads(line) for f in (tmp_path / "raw" / "linear" / "issue_comments").glob("*.jsonl")
            for line in f.read_text().splitlines()]
    assert rows and all("body" not in r for r in rows)
    from em.sources.linear import ISSUES_QUERY
    assert "comments(last: 50) { nodes { id createdAt user { id } } }" in ISSUES_QUERY
    assert "body" not in ISSUES_QUERY


@respx.mock
def test_project_lead_parsed(tmp_path):
    page, settings = _signal_pages()
    _planning_route(respx, page, settings)
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    assert next(p for p in JsonlStore(tmp_path).load(Project) if p.id == "p1").lead_id == "lin-alex"


def test_old_events_without_actor_load(tmp_path):
    store = JsonlStore(tmp_path)
    store.upsert([IssueEvent(id="e:state", issue_id="a", at=NOW, kind="state", from_value="x", to_value="y")])
    f = next((tmp_path / "raw" / "linear" / "issue_events").glob("*.jsonl"))
    row = json.loads(f.read_text().strip())
    row.pop("actor_id", None)
    f.write_text(json.dumps(row) + "\n")
    assert store.load(IssueEvent)[0].actor_id is None


@respx.mock
def test_sync_without_comments_or_actor_still_works(tmp_path):
    page, settings = _planning_pages()
    _planning_route(respx, page, settings)
    assert sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW).ok
    assert JsonlStore(tmp_path).load(IssueComment) == []


def test_issues_query_sizes_every_connection():
    """I5: Linear counts an unsized connection as 50 nodes and refuses a query over 10,000 points,
    so every connection is sized and an issues page is at most 25."""
    import re

    from em.sources.linear import ISSUES_QUERY
    conns = re.findall(r"(\w+)(\([^)]*\))?\s*\{\s*nodes", ISSUES_QUERY)
    assert {c for c, _ in conns} >= {"issues", "labels", "comments", "relations", "attachments", "history"}
    for name, args in conns:
        assert re.search(r"\b(first|last): \d+", args), name
    assert int(re.search(r"issues\([^)]*\bfirst: (\d+)", ISSUES_QUERY).group(1)) <= 25


EMPTY_PAGE = {"data": {"issues": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}


@respx.mock
def test_stored_open_issues_rechecked_by_id(tmp_path):
    """I3: an issue moved to another team, or deleted, no longer matches the team query; the by-id
    recheck updates its team or marks it gone, so it leaves the team's context."""
    store = JsonlStore(tmp_path)
    mock_linear_pages(respx, P1, P2)
    r = sync_linear(client(), store, example_team(), {}, NOW)
    respx.reset()
    nodes = fixture_nodes()
    nodes["iss-001"] = {**nodes["iss-001"], "team": {"id": "team-elsewhere"}}
    del nodes["iss-002"]
    asked = []

    def by_id(ids):
        asked.extend(ids)
        return by_id_response(nodes, ids)

    respx.post(URL).mock(side_effect=lambda req: (
        httpx.Response(200, json=load("settings.json")) if "team(id" in (q := json.loads(req.content))["query"]
        else by_id(q["variables"]["ids"]) if "IssuesById" in q["query"] else httpx.Response(200, json=EMPTY_PAGE)))
    r = sync_linear(client(), store, example_team(), {"linear:EXA": r.cursor}, NOW)
    assert r.ok
    got = {i.id: i for i in store.load(Issue)}
    assert got["iss-001"].team_id == "team-elsewhere" and got["iss-002"].trashed
    assert "iss-001" in asked and "iss-002" in asked
    assert all(not (got[i].completed_at or got[i].canceled_at) for i in asked)  # only open issues
    # compute keeps a team's issues by team id and drops gone ones (test_compute covers the filter)
    assert got["iss-001"].team_id != example_team().linear_team_id and got["iss-002"].trashed and got["iss-002"].gone_at == NOW


def test_issue_queries_include_archived_issues():
    from em.sources.linear import ISSUES_BY_ID_QUERY, ISSUES_QUERY
    for q in (ISSUES_QUERY, ISSUES_BY_ID_QUERY):
        assert "includeArchived: true" in q and "archivedAt" in q and "trashed" in q


@respx.mock
def test_archived_and_trashed_fields_parsed(tmp_path):
    page = load("issues_page2.json")
    page["data"]["issues"]["nodes"][0].update({"archivedAt": "2026-11-20T10:00:00.000Z", "trashed": True})
    first = page["data"]["issues"]["nodes"][0]["id"]
    respx.post(URL).mock(side_effect=lambda req: httpx.Response(
        200, json=load("settings.json") if "team(id" in json.loads(req.content)["query"] else page))
    sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW)
    got = {i.id: i for i in JsonlStore(tmp_path).load(Issue)}
    assert got[first].trashed and got[first].archived_at is not None
    assert not any(i.trashed or i.archived_at for k, i in got.items() if k != first)


@respx.mock
def test_transient_errors_retried_with_backoff():
    """M6: a 5xx or a dropped connection is retried with the same backoff as a rate limit."""
    ok = httpx.Response(200, json={"data": {"ok": 1}})
    respx.post(URL).mock(side_effect=[httpx.Response(502), httpx.ConnectError("reset"),
                                      httpx.Response(503, json={"errors": [{"message": "unavailable"}]}), ok])
    sleeps = []
    assert client(sleep=sleeps.append).query("q", {}) == {"ok": 1}
    assert sleeps == [1, 2, 4]


@respx.mock
def test_recheck_of_a_moved_issue_stores_only_its_new_team_id(tmp_path):
    """Review fix: an issue moved to another team keeps our stored record with only its team id
    changed; the foreign record (key, title, comments, history) is never stored."""
    store = JsonlStore(tmp_path)
    mock_linear_pages(respx, P1, P2)
    r = sync_linear(client(), store, example_team(), {}, NOW)
    before = {i.id: i for i in store.load(Issue)}["iss-001"]
    events_before = {e.id for e in store.load(IssueEvent) if e.issue_id == "iss-001"}
    respx.reset()
    nodes = fixture_nodes()
    nodes["iss-001"] = {**nodes["iss-001"], "team": {"id": "team-elsewhere"}, "identifier": "OTH-77",
                        "title": "Foreign title",
                        "comments": {"nodes": [{"id": "c-foreign", "createdAt": "2026-11-20T10:00:00.000Z",
                                                "user": {"id": "lin-foreign"}}]},
                        "history": {"nodes": [{"id": "h-foreign", "createdAt": "2026-11-20T10:00:00.000Z",
                                               "fromStateId": "st-todo", "toStateId": "st-prog"}],
                                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}
    respx.post(URL).mock(side_effect=lambda req: (
        httpx.Response(200, json=load("settings.json")) if "team(id" in (q := json.loads(req.content))["query"]
        else by_id_response(nodes, q["variables"]["ids"]) if "IssuesById" in q["query"]
        else httpx.Response(200, json=EMPTY_PAGE)))
    assert sync_linear(client(), store, example_team(), {"linear:EXA": r.cursor}, NOW).ok
    after = {i.id: i for i in store.load(Issue)}["iss-001"]
    assert after == before.model_copy(update={"team_id": "team-elsewhere"})
    assert {e.id for e in store.load(IssueEvent) if e.issue_id == "iss-001"} == events_before
    assert "c-foreign" not in {c.id for c in store.load(IssueComment)}


@respx.mock
def test_failed_walk_resumes_from_the_last_stored_page(tmp_path):
    """Review fix: after page 2 fails, the next run resumes at page 2 (same since) instead of
    refetching page 1; on completion the cursor is set and the resume state cleared."""
    from datetime import timedelta
    store = JsonlStore(tmp_path)
    mock_linear_page_then_429(respx)
    first = sync_linear(client(), store, example_team(), {}, NOW)
    assert not first.ok
    resume = store.read_state("linear-resume_example")
    assert resume["end_cursor"] == "cur-1" and resume["since"] == "2025-11-24T12:00:00Z"
    respx.reset()
    asked = []
    pages = {None: load("issues_page1.json"), "cur-1": load("issues_page2.json")}

    def handler(request):
        body = json.loads(request.content)
        if "team(id" in body["query"]:
            return httpx.Response(200, json=load("settings.json"))
        if "IssuesById" in body["query"]:
            return by_id_response(fixture_nodes(), body["variables"]["ids"])
        asked.append(body["variables"])
        return httpx.Response(200, json=pages[body["variables"]["cursor"]])

    respx.post(URL).mock(side_effect=handler)
    later = NOW + timedelta(hours=1)  # a new backfill window start, but the walk resumes on its own
    r = sync_linear(client(), store, example_team(), {}, later)
    assert r.ok and [(a["cursor"], a["since"]) for a in asked] == [("cur-1", "2025-11-24T12:00:00Z")]
    assert r.cursor == max(i.updated_at for i in store.load(Issue)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert store.read_state("linear-resume_example") == {}


@respx.mock
def test_rejected_resume_cursor_starts_over(tmp_path):
    store = JsonlStore(tmp_path)
    store.write_state("linear-resume_example", {"from": None, "full_history": False, "since": "2025-11-24T12:00:00Z",
                                            "end_cursor": "stale", "newest_so_far": "2026-11-01T00:00:00Z",
                                            "written_at": "2026-11-24T11:00:00Z"})
    asked = []

    def handler(request):
        body = json.loads(request.content)
        if "team(id" in body["query"]:
            return httpx.Response(200, json=load("settings.json"))
        if "IssuesById" in body["query"]:
            return by_id_response(fixture_nodes(), body["variables"]["ids"])
        asked.append(body["variables"]["cursor"])
        if body["variables"]["cursor"] == "stale":
            return httpx.Response(400, json={"errors": [{"message": "Invalid cursor"}]})
        return httpx.Response(200, json=load("issues_page1.json" if body["variables"]["cursor"] is None
                                             else "issues_page2.json"))

    respx.post(URL).mock(side_effect=handler)
    r = sync_linear(client(), store, example_team(), {}, NOW)
    assert r.ok and asked == ["stale", None, "cur-1"] and r.records["issues"] == 150


def test_settings_queries_size_every_connection():
    """Review fix: the team query was ~18k points (250 projects x 50 unsized milestones); every
    connection is sized and projects are paged at 50."""
    import re

    from em.sources.linear import SETTINGS_QUERY, TEAM_CONNECTION_QUERY, TEAM_CONNECTIONS, connection_size
    queries = [SETTINGS_QUERY, *(TEAM_CONNECTION_QUERY % (name, connection_size(name), fields)
                                 for name, fields in TEAM_CONNECTIONS.items())]
    for q in queries:
        conns = re.findall(r"(\w+)(\([^)]*\))?\s*\{\s*nodes", q)
        assert conns
        for name, args in conns:
            assert re.search(r"\bfirst: \d+", args), (name, q)
    assert int(re.search(r"projects\(first: (\d+)", SETTINGS_QUERY).group(1)) <= 50
    assert int(re.search(r"projectMilestones\(first: (\d+)", SETTINGS_QUERY).group(1)) <= 50


@respx.mock
def test_resume_state_older_than_a_day_is_ignored(tmp_path):
    from datetime import timedelta
    store = JsonlStore(tmp_path)
    mock_linear_page_then_429(respx)
    sync_linear(client(), store, example_team(), {}, NOW)
    resume = store.read_state("linear-resume_example")
    assert resume["written_at"] == "2026-11-24T12:00:00Z"
    assert not any(":" in p.name for p in (tmp_path / "state").iterdir())  # Windows-safe names
    respx.reset()
    asked = []

    def handler(request):
        body = json.loads(request.content)
        if "team(id" in body["query"]:
            return httpx.Response(200, json=load("settings.json"))
        if "IssuesById" in body["query"]:
            return by_id_response(fixture_nodes(), body["variables"]["ids"])
        asked.append(body["variables"]["cursor"])
        return httpx.Response(200, json=load("issues_page1.json" if body["variables"]["cursor"] is None
                                             else "issues_page2.json"))

    respx.post(URL).mock(side_effect=handler)
    r = sync_linear(client(), store, example_team(), {}, NOW + timedelta(hours=25))
    assert r.ok and asked == [None, "cur-1"]  # started over


@respx.mock
def test_issue_and_project_urls_are_fetched_and_stored(tmp_path):
    from em.sources.linear import ISSUES_QUERY, TEAM_CONNECTIONS
    assert " url " in ISSUES_QUERY and "url" in TEAM_CONNECTIONS["projects"].split()
    page, settings = _planning_pages()
    page["data"]["issues"]["nodes"][0]["url"] = "https://linear.app/o/issue/EXA-1/x"
    settings["data"]["team"]["projects"]["nodes"][0]["url"] = "https://linear.app/o/project/p-1"
    _planning_route(respx, page, settings)
    assert sync_linear(client(), JsonlStore(tmp_path), example_team(), {}, NOW).ok
    store = JsonlStore(tmp_path)
    assert next(i for i in store.load(Issue) if i.id == "iss-001").url == "https://linear.app/o/issue/EXA-1/x"
    assert next(p for p in store.load(Project) if p.id == "p1").url == "https://linear.app/o/project/p-1"


def test_old_issue_and_project_rows_without_url_load(tmp_path):
    store = JsonlStore(tmp_path)
    store.upsert([Project(id="p", name="n", status="x")])
    f = next((tmp_path / "raw" / "linear" / "projects").glob("*.jsonl"))
    row = json.loads(f.read_text().strip())
    row.pop("url", None)
    f.write_text(json.dumps(row) + "\n")
    assert store.load(Project)[0].url is None


def test_the_recheck_query_is_slim_and_sized():
    from em.sources.linear import ISSUES_BY_ID_SLIM_QUERY as q
    assert re.search(r"issues\([^)]*\bfirst: (\d+)", q) and "includeArchived: true" in q
    for field in ("history", "comments", "relations", "attachments", "labels"):
        assert field not in q
    assert "team { id }" in q and "archivedAt" in q and "trashed" in q and "updatedAt" in q


@respx.mock
def test_recheck_reads_in_full_only_issues_whose_updated_at_changed(tmp_path):
    """F4: the recheck asks a slim node per open issue and re-reads in full only a changed one."""
    store = JsonlStore(tmp_path)
    mock_linear_pages(respx, P1, P2)
    r = sync_linear(client(), store, example_team(), {}, NOW)
    open_ids = sorted(i.id for i in store.load(Issue) if not (i.completed_at or i.canceled_at))
    assert len(open_ids) >= 2
    respx.reset()
    nodes = fixture_nodes()
    nodes[open_ids[0]] = {**nodes[open_ids[0]], "updatedAt": "2026-11-23T08:00:00.000Z", "title": "Edited"}
    full_asked = []

    def handler(req):
        q = json.loads(req.content)
        if "team(id" in q["query"]:
            return httpx.Response(200, json=load("settings.json"))
        if "IssuesByIdSlim" in q["query"]:
            return by_id_response({k: {f: v[f] for f in ("id", "team", "archivedAt", "trashed", "updatedAt") if f in v}
                                   for k, v in nodes.items()}, q["variables"]["ids"])
        if "IssuesById" in q["query"]:
            full_asked.extend(q["variables"]["ids"])
            return by_id_response(nodes, q["variables"]["ids"])
        return httpx.Response(200, json=EMPTY_PAGE)

    respx.post(URL).mock(side_effect=handler)
    assert sync_linear(client(), store, example_team(), {"linear:EXA": r.cursor}, NOW).ok
    assert full_asked == [open_ids[0]]
    assert {i.id: i for i in store.load(Issue)}[open_ids[0]].title == "Edited"


@respx.mock
def test_a_failed_sync_returns_the_counts_of_what_it_stored(tmp_path):
    """M6: like GitHub, a failed result carries what was stored before the failure."""
    mock_linear_page_then_429(respx)
    store = JsonlStore(tmp_path)
    r = sync_linear(client(), store, example_team(), {}, NOW)
    assert not r.ok
    assert r.records["issues"] == len(store.load(Issue)) > 0
    assert r.records["states"] == len(store.load(State)) == 3
