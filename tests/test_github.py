import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest
import respx

from em.model import Deploy, PrReview, PullRequest
from em.sources import SourceError
from em.sources.github import GitHubClient, sync_github
from em.store.jsonl import JsonlStore
from conftest import NOW, example_team

FIX = Path(__file__).parent / "fixtures" / "github"
API = "https://api.github.com"
R = "/repos/example-org/app"


def dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def gh(sleep=lambda s: None, **kw):
    return GitHubClient("tok", sleep=sleep, **kw)


def fx(name):
    return json.loads((FIX / name).read_text())


def mock_github(r, _dir="tests/fixtures/github/", source="deployments", seen=None):
    def j(path, body):
        def handler(request):
            if seen is not None:
                seen.append(str(request.url))
            return httpx.Response(200, json=body)
        r.get(API + R + path).mock(side_effect=handler)

    r.get(API + R).mock(return_value=httpx.Response(200, json=fx("repo.json")))
    j("/pulls", fx("pulls.json"))
    for n in (42, 43, 30):
        j(f"/pulls/{n}/reviews", fx(f"reviews_{n}.json"))
        j(f"/pulls/{n}/commits", fx(f"commits_{n}.json"))
        j(f"/pulls/{n}/files", fx(f"files_{n}.json"))
    j("/deployments", fx("deployments.json"))
    for i in (2001, 2002):
        j(f"/deployments/{i}/statuses", fx(f"statuses_{i}.json"))
    j("/actions/workflows/deploy.yml/runs", fx("runs.json"))
    j("/releases", fx("releases.json"))
    j("/commits/v1", {"sha": "sha-a"})
    j("/commits/v2", {"sha": "sha-b"})
    r.get(url__regex=rf"{API}{R}/compare/.+").mock(return_value=httpx.Response(200, json=fx("compare.json")))


def mock_github_5xx(r):
    r.get(url__regex=rf"{API}/.*").mock(return_value=httpx.Response(502))


@respx.mock
def test_sync_prs_reviews_first_commit(tmp_path):
    mock_github(respx)
    r = sync_github(gh(), JsonlStore(tmp_path), example_team(), {}, NOW)
    pr = {p.number: p for p in JsonlStore(tmp_path).load(PullRequest)}[42]
    assert r.ok and pr.linear_keys == ["EXA-12"] and pr.first_commit_at == dt("2026-11-02T09:00:00Z")
    assert pr.files == ["src/widget.py", "tests/test_widget.py"]
    assert (pr.additions, pr.deletions) == (40, 2)
    assert pr.merged_at == dt("2026-11-10T09:00:00Z") and pr.author == "alex-example"
    reviews = JsonlStore(tmp_path).load(PrReview)
    assert [(v.pr_id, v.author, v.state) for v in reviews] == [("example-org/app#42", "blake-sample", "APPROVED")]
    assert r.cursors == {"github:example-org/app": "2026-11-12T10:00:00Z"}


@respx.mock
def test_revert_pr_parsed(tmp_path):
    mock_github(respx)
    sync_github(gh(), JsonlStore(tmp_path), example_team(), {}, NOW)
    pr = {p.number: p for p in JsonlStore(tmp_path).load(PullRequest)}[43]
    assert pr.reverts_shas == ["abc1234def"] and pr.reverts_pr == 42


@respx.mock
def test_first_deploy_is_baseline(tmp_path):
    mock_github(respx)
    sync_github(gh(), JsonlStore(tmp_path), example_team(), {}, NOW)
    deploys = sorted(JsonlStore(tmp_path).load(Deploy), key=lambda d: d.at)
    assert [d.id for d in deploys] == ["example-org/app:dep-2001", "example-org/app:dep-2002"]
    assert deploys[0].baseline and deploys[0].commit_shas == []
    assert not deploys[1].baseline and deploys[1].commit_shas == ["c1", "c2", "merge42"]
    assert deploys[1].sha == "sha-b" and deploys[1].status == "success" and deploys[1].environment == "production"
    # superseded deployment (latest status inactive) still counts via its success status
    assert deploys[0].at == dt("2026-11-05T10:04:00Z")


@respx.mock
def test_unchanged_prs_not_refetched(tmp_path):
    seen = []
    mock_github(respx, seen=seen)
    r = sync_github(gh(), JsonlStore(tmp_path), example_team(), {"github:example-org/app": "2026-11-12T10:00:00Z"}, NOW)
    assert r.ok and r.records["pull_requests"] == 0
    assert not any("/pulls/" in u for u in seen)
    assert r.cursors == {"github:example-org/app": "2026-11-12T10:00:00Z"}
    # deploys are still fully recomputed
    assert r.records["deploys"] == 2


@respx.mock
def test_cursor_skips_older_prs(tmp_path):
    mock_github(respx)
    sync_github(gh(), JsonlStore(tmp_path), example_team(), {"github:example-org/app": "2026-11-11T00:00:00Z"}, NOW)
    assert [p.number for p in JsonlStore(tmp_path).load(PullRequest)] == [43]


@respx.mock
def test_workflow_source(tmp_path):
    seen = []
    mock_github(respx, source="workflow", seen=seen)
    team = example_team()
    team.repos[0] = team.repos[0].model_copy(update={"deploy_source": "workflow", "workflow_file": "deploy.yml"})
    r = sync_github(gh(), JsonlStore(tmp_path), team, {}, NOW)
    deploys = sorted(JsonlStore(tmp_path).load(Deploy), key=lambda d: d.at)
    assert r.ok and [d.id for d in deploys] == ["example-org/app:run-7001", "example-org/app:run-7002"]
    assert deploys[0].baseline and deploys[1].commit_shas == ["c1", "c2", "merge42"]
    assert any("branch=main" in u and "status=success" in u for u in seen)


@respx.mock
def test_releases_source_skips_draft_and_prerelease(tmp_path):
    mock_github(respx)
    team = example_team()
    team.repos[0] = team.repos[0].model_copy(update={"deploy_source": "releases"})
    r = sync_github(gh(), JsonlStore(tmp_path), team, {}, NOW)
    deploys = sorted(JsonlStore(tmp_path).load(Deploy), key=lambda d: d.at)
    assert r.ok and [(d.id, d.sha) for d in deploys] == [
        ("example-org/app:rel-5001", "sha-a"), ("example-org/app:rel-5002", "sha-b")]


@respx.mock
def test_server_error_stores_nothing(tmp_path):
    mock_github_5xx(respx)
    r = sync_github(gh(sleep=lambda s: None), JsonlStore(tmp_path), example_team(), {"github:example-org/app": "x"}, NOW)
    assert not r.ok and not (tmp_path / "raw").exists()
    assert r.cursors == {"github:example-org/app": "x"}


@respx.mock
def test_failure_after_prs_fetched_stores_nothing(tmp_path):
    mock_github(respx)
    respx.get(API + R + "/deployments").mock(return_value=httpx.Response(500))
    r = sync_github(gh(), JsonlStore(tmp_path), example_team(), {}, NOW)
    assert not r.ok and not (tmp_path / "raw").exists()


@respx.mock
def test_5xx_retried_three_times():
    route = respx.get(API + "/x").mock(return_value=httpx.Response(503))
    with pytest.raises(SourceError):
        gh().get("/x")
    assert route.call_count == 4  # first try + 3 retries


@respx.mock
def test_paginate_follows_link_header():
    respx.get(API + "/x", params={"page": "2"}).mock(return_value=httpx.Response(200, json=[{"n": 3}]))
    respx.get(API + "/x").mock(return_value=httpx.Response(
        200, json=[{"n": 1}, {"n": 2}], headers={"Link": f'<{API}/x?page=2>; rel="next", <{API}/x?page=9>; rel="last"'}))
    assert [i["n"] for i in gh().paginate("/x", {"per_page": 2})] == [1, 2, 3]


@respx.mock
def test_rate_limit_waits_until_reset_then_succeeds():
    reset = 1_000_100
    limited = httpx.Response(403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})
    respx.get(API + "/x").mock(side_effect=[limited, httpx.Response(200, json={"ok": 1})])
    slept = []
    c = GitHubClient("tok", sleep=slept.append, now=lambda: 1_000_000.0)
    assert c.get("/x") == {"ok": 1}
    assert slept and 100 <= slept[0] <= 102


@respx.mock
def test_rate_limit_gives_up_after_three_waits():
    limited = httpx.Response(429, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "5"})
    route = respx.get(API + "/x").mock(return_value=limited)
    with pytest.raises(SourceError):
        GitHubClient("tok", sleep=lambda s: None, now=lambda: 0.0).get("/x")
    assert route.call_count == 4


@respx.mock
def test_plain_403_is_not_retried():
    route = respx.get(API + "/x").mock(return_value=httpx.Response(403))
    with pytest.raises(SourceError):
        gh().get("/x")
    assert route.call_count == 1
