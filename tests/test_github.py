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
    store = JsonlStore(tmp_path)
    mock_github(respx)
    first = sync_github(gh(), store, example_team(), {}, NOW)
    for path in (tmp_path / "raw" / "github" / "deploys").glob("*.jsonl"):
        path.unlink()
    respx.clear()
    seen = []
    mock_github(respx, seen=seen)
    r = sync_github(gh(), store, example_team(), first.cursors, NOW)
    # PR 43 sits exactly on the cursor, so it is listed again (M1), but it is stored unchanged
    assert r.ok and r.records["pull_requests"] == 0
    assert not any("/pulls/" in u for u in seen)
    assert r.cursors == {"github:example-org/app": "2026-11-12T10:00:00Z"}
    # no deploys stored: every deploy in the window is new
    assert r.records["deploys"] == 2


@respx.mock
def test_pr_updated_in_the_cursor_second_is_not_skipped(tmp_path):
    """M1: GitHub times have 1 s resolution, so a PR updated later within the cursor's second
    has updated_at == cursor and must still be read."""
    pulls = fx("pulls.json")
    store = JsonlStore(tmp_path)
    mock_github(respx)
    r1 = sync_github(gh(), store, example_team(), {}, NOW)
    respx.clear()
    edited = [pulls[0], {**pulls[1], "updated_at": pulls[0]["updated_at"], "title": "EXA-12 add widget (edited)"}]
    mock_github(respx)
    respx.get(API + R + "/pulls").mock(return_value=httpx.Response(200, json=edited))
    r2 = sync_github(gh(), store, example_team(), r1.cursors, NOW)
    assert r2.ok and r2.records["pull_requests"] == 1
    assert {p.number: p.title for p in store.load(PullRequest)}[42] == "EXA-12 add widget (edited)"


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
    # deploy time is run_started_at (fallback created_at), never updated_at, which moves
    # on re-runs and would shift the record across partitions (final finding 3)
    assert [d.at for d in deploys] == [dt("2026-11-05T10:00:30Z"), dt("2026-11-11T10:01:00Z")]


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
def test_deploy_failure_keeps_the_fully_stored_prs_and_their_cursor(tmp_path):
    """I2: the PR listing finished, so its PRs and cursor are kept; no deploy is stored, so the
    deploy chain starts from the same place next time."""
    mock_github(respx)
    respx.get(API + R + "/deployments").mock(return_value=httpx.Response(500))
    store = JsonlStore(tmp_path)
    r = sync_github(gh(), store, example_team(), {}, NOW)
    assert not r.ok
    assert sorted(p.number for p in store.load(PullRequest)) == [30, 42, 43]
    assert r.cursors == {"github:example-org/app": "2026-11-12T10:00:00Z"}
    assert store.load(Deploy) == []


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


# ------------------------------------------------- deploy cursor (final findings 1, 2)

DEP_2003 = {"id": 2003, "sha": "sha-c", "environment": "production", "created_at": "2027-11-01T10:00:00Z"}
LATER = datetime.fromisoformat("2027-11-08T12:00:00+00:00")  # dep-2001 is now outside the backfill


def _mock_with_2003(compare_c=None, seen=None):
    if compare_c is not None:  # registered first: respx matches routes in order
        def compare(request):
            if seen is not None:
                seen.append(str(request.url))
            return compare_c
        respx.get(API + R + "/compare/sha-b...sha-c").mock(side_effect=compare)
    mock_github(respx, seen=seen)
    deps = [DEP_2003, *fx("deployments.json")]

    def deployments(request):
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(200, json=deps)

    respx.get(API + R + "/deployments").mock(side_effect=deployments)
    respx.get(API + R + "/deployments/2003/statuses").mock(return_value=httpx.Response(
        200, json=[{"state": "success", "created_at": "2027-11-01T10:05:00Z"}]))


@respx.mock
def test_sliding_window_keeps_stored_deploys(tmp_path):
    store = JsonlStore(tmp_path)
    mock_github(respx)
    assert sync_github(gh(), store, example_team(), {}, NOW).ok
    before = {d.id: d for d in store.load(Deploy)}
    respx.clear()
    seen = []
    _mock_with_2003(httpx.Response(200, json={"commits": [{"sha": "c9"}]}), seen=seen)
    r = sync_github(gh(), store, example_team(), {}, LATER)
    after = {d.id: d for d in store.load(Deploy)}
    assert r.ok and r.records["deploys"] == 1
    assert {k: after[k] for k in before} == before  # stored deploys are never rewritten
    new = after["example-org/app:dep-2003"]
    assert not new.baseline and new.commit_shas == ["c9"] and not new.commits_unknown
    assert any("/compare/sha-b...sha-c" in u for u in seen)
    assert not any("/deployments/2001/statuses" in u or "/deployments/2002/statuses" in u for u in seen)


@pytest.mark.parametrize("code", [404, 422])
@respx.mock
def test_compare_404_or_422_stores_deploy_with_unknown_commits(tmp_path, code):
    store = JsonlStore(tmp_path)
    mock_github(respx)
    sync_github(gh(), store, example_team(), {}, NOW)
    respx.clear()
    _mock_with_2003(httpx.Response(code, json={"message": "No common ancestor"}))
    r = sync_github(gh(), store, example_team(), {}, LATER)
    d = {x.id: x for x in store.load(Deploy)}["example-org/app:dep-2003"]
    assert r.ok and d.commits_unknown and d.commit_shas == [] and not d.baseline


@respx.mock
def test_compare_500_still_fails_sync(tmp_path):
    store = JsonlStore(tmp_path)
    mock_github(respx)
    sync_github(gh(), store, example_team(), {}, NOW)
    respx.clear()
    _mock_with_2003(httpx.Response(500))
    assert not sync_github(gh(), store, example_team(), {}, LATER).ok


@respx.mock
def test_shared_repo_extracts_every_configured_teams_keys(tmp_path):
    """C1: two teams on one repo share its PR cursor, so the first team's pass must store every
    configured team's keys, or the second team (0 new PRs) loses its links."""
    from types import SimpleNamespace

    from em.metrics.attribution import team_prs
    from em.pipeline import _sync_source

    a = example_team()
    b = a.model_copy(update={"key": "oth", "linear_team_key": "OTH", "linear_team_id": "oth-id"})
    mock_github(respx)
    pulls = fx("pulls.json")
    pulls[1]["body"] = "Implements EXA-12, unblocks OTH-7"
    respx.get(API + R + "/pulls").mock(return_value=httpx.Response(200, json=pulls))
    store = JsonlStore(tmp_path)
    res = _sync_source("github", gh(), store, [a, b], {}, NOW)
    assert res.ok
    stored = store.load(PullRequest)
    assert {p.number: p.linear_keys for p in stored}[42] == ["EXA-12", "OTH-7"]
    assert [p.number for p in team_prs(SimpleNamespace(team=b, prs=stored))] == [42]


@respx.mock
def test_workflow_file_given_as_a_path_uses_its_file_name(tmp_path):
    """I1: a config written by an older `em detect` holds `.github/workflows/x.yml`; the runs
    endpoint needs the bare file name."""
    mock_github(respx)
    team = example_team()
    team.repos[0] = team.repos[0].model_copy(update={
        "deploy_source": "workflow", "environment": None, "workflow_file": ".github/workflows/deploy.yml"})
    r = sync_github(gh(), JsonlStore(tmp_path), team, {}, NOW)
    assert r.ok, r.error
    assert {d.source for d in JsonlStore(tmp_path).load(Deploy)} == {"workflow"}


LIB = "/repos/example-org/lib"


def _two_repo_team():
    from em.config import RepoConfig
    team = example_team()
    team.repos = [team.repos[0], RepoConfig(name="example-org/lib", deploy_source="releases")]
    return team


def test_rate_limit_reset_far_away_fails_fast():
    """I2: a reset more than 5 minutes away fails at once instead of sleeping for up to an hour."""
    slept = []
    with respx.mock:
        respx.get(API + "/x").mock(return_value=httpx.Response(
            403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(1_000_000 + 3600)}))
        with pytest.raises(SourceError, match="rate limit"):
            GitHubClient("tok", sleep=slept.append, now=lambda: 1_000_000.0).get("/x")
    with respx.mock:
        respx.get(API + "/x").mock(return_value=httpx.Response(429, headers={"Retry-After": "900"}))
        with pytest.raises(SourceError, match="rate limit"):
            GitHubClient("tok", sleep=slept.append, now=lambda: 1_000_000.0).get("/x")
    assert slept == []


@respx.mock
def test_rate_limited_second_repo_keeps_the_first_repos_data_and_cursor(tmp_path):
    """I2: repo 2 hits the rate limit; repo 1's PRs, deploys and cursor persist."""
    from em.pipeline import CURSORS_STATE, _sync_source
    mock_github(respx)
    respx.get(API + LIB + "/pulls").mock(return_value=httpx.Response(
        403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "3600"}))
    store = JsonlStore(tmp_path)
    slept = []
    res = _sync_source("github", gh(sleep=slept.append, now=lambda: 0.0), store, [_two_repo_team()], {}, NOW)
    assert not res.ok and "rate limit" in res.error and slept == []
    assert sorted(p.number for p in store.load(PullRequest)) == [30, 42, 43]
    assert len(store.load(Deploy)) == 2
    assert store.read_state(CURSORS_STATE) == {"github:example-org/app": "2026-11-12T10:00:00Z"}


@respx.mock
def test_prs_stored_page_by_page_and_not_refetched_after_a_failure(tmp_path):
    """I2: page 1 is stored when page 2 fails; the cursor stays, and the next run does not fetch
    the files, commits or reviews of a PR already stored with the same updated_at."""
    pulls = fx("pulls.json")
    page2 = API + R + "/pulls?page=2"

    def pages(request):
        if request.url.params.get("page") == "2":
            return httpx.Response(500)
        return httpx.Response(200, json=pulls[:2], headers={"Link": f'<{page2}>; rel="next"'})

    mock_github(respx)
    respx.get(API + R + "/pulls").mock(side_effect=pages)
    store = JsonlStore(tmp_path)
    r = sync_github(gh(), store, example_team(), {}, NOW)
    assert not r.ok and r.cursors == {}
    assert sorted(p.number for p in store.load(PullRequest)) == [42, 43]

    respx.clear()
    seen = []
    mock_github(respx, seen=seen)
    r = sync_github(gh(), store, example_team(), {}, NOW)
    assert r.ok and r.records["pull_requests"] == 1  # only PR 30 is new
    assert not any(f"/pulls/{n}/" in u for u in seen for n in (42, 43))
    assert any("/pulls/30/files" in u for u in seen)
    assert r.cursors == {"github:example-org/app": "2026-11-12T10:00:00Z"}


@respx.mock
def test_full_history_refetches_prs_already_stored(tmp_path):
    """The compare sync's full history rewrites every record (after a lost secret), so the
    already-stored skip must not apply to it."""
    store = JsonlStore(tmp_path)
    mock_github(respx)
    sync_github(gh(), store, example_team(), {}, NOW)
    respx.clear()
    seen = []
    mock_github(respx, seen=seen)
    r = sync_github(gh(), store, example_team(), {}, NOW, full_history=True)
    assert r.ok and r.records["pull_requests"] == 3
    assert any("/pulls/42/files" in u for u in seen)


@respx.mock
def test_peer_pr_activity_rereads_the_cursor_second():
    """M1, peer store: a PR updated within the cursor's second is still read."""
    from em.pipeline import _pr_activity
    mock_github(respx)
    prs, _ = _pr_activity(gh(), "example-org/app", "2026-11-12T10:00:00Z", "2026-01-01T00:00:00Z")
    assert [p.number for p in prs] == [43]


@respx.mock
def test_deployments_without_an_environment_ask_for_production(tmp_path):
    """M5: a null environment sent `environment=` (no deployment matches it) instead of the
    production default the stored deploys use."""
    seen = []
    mock_github(respx, seen=seen)
    team = example_team()
    team.repos[0] = team.repos[0].model_copy(update={"deploy_source": "deployments", "environment": None})
    assert sync_github(gh(), JsonlStore(tmp_path), team, {}, NOW).ok
    asked = [u for u in seen if "/deployments?" in u]
    assert asked and all("environment=production" in u for u in asked)


@respx.mock
def test_transport_errors_retried_with_backoff():
    """M6: a dropped connection or timeout is retried like a 5xx."""
    respx.get(API + "/x").mock(side_effect=[httpx.ConnectError("reset"), httpx.ReadTimeout("slow"),
                                            httpx.Response(200, json={"ok": 1})])
    slept = []
    assert gh(sleep=slept.append).get("/x") == {"ok": 1}
    assert slept == [1, 2]
    respx.get(API + "/y").mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(SourceError, match="request failed"):
        gh().get("/y")


@respx.mock
def test_secondary_rate_limit_403_waits_and_retries():
    """M6: GitHub's secondary rate limit is a 403 that says so, often without rate-limit headers."""
    limited = httpx.Response(403, json={"message": "You have exceeded a secondary rate limit. Please wait."})
    respx.get(API + "/x").mock(side_effect=[limited, httpx.Response(200, json={"ok": 1})])
    slept = []
    assert gh(sleep=slept.append).get("/x") == {"ok": 1}
    assert slept == [60.0]
