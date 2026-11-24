import json
from pathlib import Path

import httpx
import pytest
import respx

from em.model import Cycle, Issue, IssueEvent, LinearUser, Project, State, TeamSettings
from em.sources import SourceError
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


def _route(r, issue_pages, tail=None):
    settings = load("settings.json")
    pages = [load(p) for p in issue_pages]
    state = {"i": 0}

    def handler(request):
        body = json.loads(request.content)
        if "team(id" in body["query"]:
            return httpx.Response(200, json=settings)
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
    return [c for c in respx.calls if "team(id" not in json.loads(c.request.content)["query"]]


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
def test_rate_limit_mid_pagination_stores_nothing(tmp_path):
    mock_linear_page_then_429(respx)
    sleeps = []
    r = sync_linear(client(sleep=sleeps.append), JsonlStore(tmp_path), example_team(),
                    {"linear:EXA": "2026-11-01T00:00:00Z"}, NOW)
    assert not r.ok and r.cursor == "2026-11-01T00:00:00Z" and r.error
    assert not (tmp_path / "raw").exists()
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


@pytest.mark.parametrize("status", [400, 500])
@respx.mock
def test_other_http_errors_raise(status):
    respx.post(URL).mock(return_value=httpx.Response(status, json={"errors": [{"message": "bad"}]}))
    with pytest.raises(SourceError):
        client().query("q", {})
