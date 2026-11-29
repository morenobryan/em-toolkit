import json
from datetime import date, datetime, timezone

import httpx
import respx
from typer.testing import CliRunner

from conftest import NOW
from em.cli import app
from em.config import Review, load_team, save_team
from em.detect import detect_team
from em.sources.github import GitHubClient
from em.sources.linear import LinearClient

LIN = "https://api.linear.app/graphql"
GH = "https://api.github.com"


def _issue(i, assignee, prs, created="2026-03-01T00:00:00Z", estimate=None, labels=()):
    return {
        "id": f"i{i}", "identifier": f"ENG-{i}", "title": "t", "estimate": estimate, "priority": 0,
        "createdAt": created, "startedAt": created, "completedAt": None, "canceledAt": None,
        "updatedAt": created, "team": {"id": "t1"}, "project": None, "cycle": None,
        "assignee": {"id": assignee} if assignee else None, "creator": None, "parent": None,
        "state": {"id": "s-prog"}, "labels": {"nodes": [{"name": n} for n in labels]},
        "relations": {"nodes": []}, "attachments": {"nodes": [{"url": u, "sourceType": "github"} for u in prs]},
        "history": {"nodes": []},
    }


def _settings(estimation="exponential", labels=("Bug", "Tech Debt", "incident", "Feature"), states=None):
    states = states or [("s-todo", "Todo", "unstarted"), ("s-prog", "In Progress", "started"),
                        ("s-rev", "In Review", "started"), ("s-done", "Done", "completed"),
                        ("s-bl", "Backlog", "backlog"), ("s-x", "Canceled", "canceled")]
    return {"data": {"team": {
        "id": "t1", "issueEstimationType": estimation, "cyclesEnabled": True, "cycleDuration": 2,
        "states": {"nodes": [{"id": i, "name": n, "type": t} for i, n, t in states]},
        "labels": {"nodes": [{"id": f"l{k}", "name": n} for k, n in enumerate(labels)]},
        "members": {"nodes": [{"id": "u1", "name": "Alex Example", "email": "alex@example.com"},
                              {"id": "u2", "name": "Blake Sample", "email": None},
                              {"id": "u3", "name": "Casey Demo", "email": None}]},
        "cycles": {"nodes": []}, "projects": {"nodes": []}}}}


def pr_url(repo, n):
    return f"https://github.com/{repo}/pull/{n}"


def mocked_clients(r, estimation="exponential", labels=("Bug", "Tech Debt", "incident", "Feature"),
                   states=None, deployments=True, workflows=None, other_team=False, tz=None):
    issues = []
    for n in range(1, 6):  # 5 PRs in org/app
        issues.append(_issue(n, "u1" if n < 4 else "u2", [pr_url("org/app", n)],
                             created=f"2026-0{n}-01T00:00:00Z", estimate=n))
    issues.append(_issue(9, "u3", [pr_url("org/small", 1)]))  # below threshold; no PR match
    issues.append(_issue(10, None, [pr_url("org/small", 2)]))
    page = {"data": {"issues": {"nodes": issues, "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
    team = {"data": {"teams": {"nodes": [{"id": "t1", "name": "Engineering", "key": "ENG", "timezone": tz}]}}}
    settings = _settings(estimation, labels, states)

    def handler(request):
        q = json.loads(request.content)["query"]
        if "teams(" in q:
            return httpx.Response(200, json=team)
        if "team(id" in q:
            return httpx.Response(200, json=settings)
        return httpx.Response(200, json=page)

    r.post(LIN).mock(side_effect=handler)
    authors = {1: "alexg", 2: "alexg", 3: "alexg", 4: "bsample", 5: "bsample"}
    for n, a in authors.items():
        r.get(f"{GH}/repos/org/app/pulls/{n}").mock(return_value=httpx.Response(200, json={"user": {"login": a}}))
    r.get(f"{GH}/users/alexg").mock(return_value=httpx.Response(200, json={"name": "Alex Example", "email": "alex@example.com"}))
    r.get(f"{GH}/users/bsample").mock(return_value=httpx.Response(200, json={"name": "blake  sample", "email": None}))
    r.get(f"{GH}/repos/org/app/deployments").mock(
        return_value=httpx.Response(200, json=[{"id": 1}] if deployments else []))
    r.get(f"{GH}/repos/org/app/actions/workflows").mock(
        return_value=httpx.Response(200, json={"workflows": workflows or []}))
    closed = [{"title": "ENG-1 thing", "head": {"ref": "eng-1-x"}}]
    if other_team:
        closed.append({"title": "PLAT-77 shared", "head": {"ref": "plat-77"}})
    r.get(f"{GH}/repos/org/app/pulls", params={"state": "closed", "per_page": "100"}).mock(
        return_value=httpx.Response(200, json=closed))
    return LinearClient("k", sleep=lambda s: None), GitHubClient("t", sleep=lambda s: None)


@respx.mock
def test_detect_workflow_needs_review_and_waiting_by_name():
    cfg, todo = detect_team(*mocked_clients(respx), "ENG", NOW)
    w = cfg.workflow
    assert w.states["s-rev"] == "waiting" and w.states["s-prog"] == "active"
    assert w.states["s-todo"] == "todo" and w.states["s-done"] == "done"
    assert w.states["s-bl"] == "backlog" and w.states["s-x"] == "canceled"
    assert w.review.status == "needs_review" and any("workflow" in t for t in todo)
    assert cfg.key == "eng" and cfg.linear_team_key == "ENG" and cfg.linear_team_id == "t1"


@respx.mock
def test_detect_workflow_detected_without_started_states():
    cfg, _ = detect_team(*mocked_clients(respx, states=[("a", "Todo", "unstarted"), ("b", "Done", "completed")]),
                         "ENG", NOW)
    assert cfg.workflow.review.status == "detected"


@respx.mock
def test_detect_tshirt_needs_review():
    cfg, todo = detect_team(*mocked_clients(respx, estimation="tShirt"), "ENG", NOW)
    assert cfg.estimates.scale == "tshirt" and cfg.estimates.review.status == "needs_review"
    assert "check XS–XL weights" in cfg.estimates.review.note
    assert cfg.estimates.mapping == {"1": 1.0, "2": 2.0, "3": 3.0, "4": 4.0, "5": 5.0}
    assert any("estimates" in t for t in todo)


@respx.mock
def test_detect_estimates_cycles_detected():
    cfg, _ = detect_team(*mocked_clients(respx, estimation="notUsed"), "ENG", NOW)
    assert cfg.estimates.scale == "none" and cfg.estimates.review.status == "detected"
    assert cfg.cycles.enabled and cfg.cycles.length_weeks == 2 and cfg.cycles.review.status == "detected"


@respx.mock
def test_detect_work_types_and_incidents():
    cfg, _ = detect_team(*mocked_clients(respx), "ENG", NOW)
    assert cfg.work_types.labels == {"Bug": "defect", "Tech Debt": "debt", "Feature": "feature"}
    assert cfg.work_types.review.status == "detected"
    assert cfg.incidents.linear_labels == ["incident"] and cfg.incidents.review.status == "detected"


@respx.mock
def test_detect_no_matching_labels_needs_review():
    cfg, todo = detect_team(*mocked_clients(respx, labels=("zzz",)), "ENG", NOW)
    assert cfg.work_types.review.status == "needs_review" and cfg.incidents.review.status == "needs_review"
    assert any("work_types" in t for t in todo) and any("incidents" in t for t in todo)


@respx.mock
def test_detect_repos_deployments_whole_repo():
    cfg, _ = detect_team(*mocked_clients(respx), "ENG", NOW)
    assert [r.name for r in cfg.repos] == ["org/app"]  # org/small has < 5 PRs
    r = cfg.repos[0]
    assert r.deploy_source == "deployments" and r.attribution == "whole_repo" and r.review.status == "detected"


@respx.mock
def test_detect_repos_workflow_and_linked_team():
    wf = [{"name": "CI", "path": ".github/workflows/ci.yml"},
          {"name": "Deploy prod", "path": ".github/workflows/release.yml"}]
    cfg, todo = detect_team(*mocked_clients(respx, deployments=False, workflows=wf, other_team=True), "ENG", NOW)
    r = cfg.repos[0]
    # the runs endpoint takes the file name (or id), not the path: a path is a 404 (I1)
    assert r.deploy_source == "workflow" and r.workflow_file == "release.yml"
    assert r.attribution == "linked_linear_team" and r.review.status == "needs_review"
    assert any("org/app" in t for t in todo)


@respx.mock
def test_detect_repos_releases_fallback():
    cfg, _ = detect_team(*mocked_clients(respx, deployments=False), "ENG", NOW)
    assert cfg.repos[0].deploy_source == "releases" and cfg.repos[0].review.status == "needs_review"


@respx.mock
def test_detect_people_matching():
    cfg, todo = detect_team(*mocked_clients(respx), "ENG", NOW)
    by = {p.name: p for p in cfg.people}
    assert set(by) == {"Alex Example", "Blake Sample", "Casey Demo"}
    assert by["Alex Example"].github == "alexg" and by["Alex Example"].review.status == "detected"
    assert by["Blake Sample"].github == "bsample" and by["Blake Sample"].review.status == "detected"
    assert by["Casey Demo"].github is None and by["Casey Demo"].review.status == "needs_review"
    assert by["Alex Example"].team_start == date(2026, 1, 1) and by["Alex Example"].linear_id == "u1"
    assert any("Casey Demo" in t for t in todo)


@respx.mock
def test_detect_timezone_default_and_linear():
    cfg, todo = detect_team(*mocked_clients(respx), "ENG", NOW)
    assert cfg.timezone == "Europe/Berlin" and any("timezone" in t for t in todo)
    cfg, todo = detect_team(*mocked_clients(respx, tz="America/New_York"), "ENG", NOW)
    assert cfg.timezone == "America/New_York" and not any("timezone" in t for t in todo)


def run_cli(tmp_path, *extra):
    return CliRunner().invoke(
        app, ["detect", "--team-key", "ENG", "--now", "2026-11-24T12:00:00Z", *extra],
        env={"LINEAR_API_KEY": "k", "GITHUB_TOKEN": "t"})


@respx.mock
def test_detect_does_not_overwrite_confirmed(tmp_path):
    mocked_clients(respx)
    path = tmp_path / "eng.yaml"
    first = run_cli(tmp_path, "--out", str(path))
    assert first.exit_code == 0, first.output
    cfg = load_team(path)
    assert cfg.workflow.review.status == "needs_review"
    cfg.workflow.review = Review(status="confirmed", note="ok")
    cfg.workflow.states["s-rev"] = "active"
    cfg.estimates.review = Review(status="confirmed")
    cfg.estimates.scale = "fibonacci"
    cfg.repos[0].review = Review(status="confirmed")
    cfg.repos[0].attribution = "paths"
    cfg.people[0].review = Review(status="confirmed")
    cfg.people[0].github = "mine"
    cfg.timezone = "Asia/Tokyo"
    cfg.timezone_review = Review(status="confirmed")
    ghost = cfg.people[0].model_copy(update={"id": "ghost", "name": "Ghost", "linear_id": "gone"})
    cfg.people.append(ghost)
    cfg.repos.append(cfg.repos[0].model_copy(update={"name": "org/gone"}))
    save_team(cfg, path)
    res = run_cli(tmp_path, "--out", str(path))
    assert res.exit_code == 0, res.output
    out = load_team(path)
    assert out.workflow.review.status == "confirmed" and out.workflow.states["s-rev"] == "active"
    assert out.estimates.scale == "fibonacci"
    assert out.repos[0].attribution == "paths"
    assert out.people[0].github == "mine" and out.people[0].name == cfg.people[0].name
    assert {p.linear_id for p in out.people} == {"u1", "u2", "u3", "gone"}
    assert "org/gone" in {r.name for r in out.repos}
    assert out.timezone == "Asia/Tokyo"
    assert out.work_types.review.status == "detected"


@respx.mock
def test_detect_cli_json(tmp_path):
    mocked_clients(respx)
    path = tmp_path / "eng.yaml"
    res = run_cli(tmp_path, "--out", str(path), "--json")
    data = json.loads(res.output)
    assert data["path"] == str(path) and data["needs_review"] == sorted(data["needs_review"])
    assert any(t.startswith("workflow") for t in data["needs_review"])


@respx.mock
def test_detect_write_defaults_to_data_repo(tmp_path):
    # final finding 13 (Ruling R10): per-person team data goes to <data>/config/teams/<key>.yaml.
    mocked_clients(respx)
    data, config = tmp_path / "data", tmp_path / "config"
    res = run_cli(tmp_path, "--write", "--data", str(data), "--config", str(config), "--json")
    assert res.exit_code == 0, res.output
    target = data / "config" / "teams" / "eng.yaml"
    assert json.loads(res.output)["path"] == str(target) and load_team(target).key == "eng"
    assert not (config / "teams").exists()


@respx.mock
def test_detect_write_migrates_legacy_code_repo_team_file(tmp_path):
    mocked_clients(respx)
    data, config = tmp_path / "data", tmp_path / "config"
    legacy = config / "teams" / "eng.yaml"
    legacy.parent.mkdir(parents=True)
    run_cli(tmp_path, "--out", str(legacy))
    cfg = load_team(legacy)
    cfg.estimates.review = Review(status="confirmed")
    cfg.estimates.scale = "fibonacci"
    save_team(cfg, legacy)
    res = run_cli(tmp_path, "--write", "--data", str(data), "--config", str(config))
    assert res.exit_code == 0, res.output
    assert load_team(data / "config" / "teams" / "eng.yaml").estimates.scale == "fibonacci"


@respx.mock
def test_detect_cli_source_error_exits_1(tmp_path, monkeypatch):
    import em.sources.linear as linear_mod
    monkeypatch.setattr(linear_mod, "BACKOFF", (0, 0, 0, 0, 0))  # 5xx is retried (M6): don't sleep 31 s
    respx.post(LIN).mock(return_value=httpx.Response(500))
    res = run_cli(tmp_path)
    assert res.exit_code == 1


@respx.mock
def test_detect_guessed_timezone_persisted_needs_review(tmp_path):
    mocked_clients(respx)
    path = tmp_path / "eng.yaml"
    run_cli(tmp_path, "--out", str(path))
    assert load_team(path).section_status("timezone") == "needs_review"
    res = run_cli(tmp_path, "--out", str(path), "--json")
    assert any(t.startswith("timezone") for t in json.loads(res.output)["needs_review"])
    assert load_team(path).timezone_review.status == "needs_review"


@respx.mock
def test_detect_linear_timezone_is_detected():
    cfg, _ = detect_team(*mocked_clients(respx, tz="America/New_York"), "ENG", NOW)
    assert cfg.timezone_review.status == "detected"


@respx.mock
def test_detect_censored_team_start_needs_review():
    linear, gh = mocked_clients(respx)
    cfg, todo = detect_team(linear, gh, "ENG", datetime(2026, 12, 30, tzinfo=timezone.utc))
    alex = next(p for p in cfg.people if p.name == "Alex Example")  # first activity 2026-01-01; window starts 2025-12-30
    assert alex.review.status == "needs_review" and "window start" in alex.review.note
    assert any("Alex Example" in t for t in todo)


@respx.mock
def test_detect_unknown_state_type_needs_review():
    cfg, _ = detect_team(*mocked_clients(respx, states=[("a", "Weird", "mystery"), ("b", "Done", "completed")]),
                         "ENG", NOW)
    assert cfg.workflow.review.status == "needs_review" and "mystery" in cfg.workflow.review.note
