import hashlib
import json
from datetime import datetime, timezone

import httpx
import pytest
import respx
from typer.testing import CliRunner

from conftest import NOW
from em.cli import app
from em.compare import sync as compare_sync_mod
from em.compare.config import CompareTeam, compare_store, team_dir
from em.compare.sync import CompareDisabled, compare_keep, compare_sync, opaque_login
from em.model import Deploy, IssueComment, LinearUser, PrReview, PullRequest, Issue, IssueEvent, Project, Relation
from em.store.jsonl import JsonlStore
from fixtures.comparefix import REAL_KEY, write_compare
from test_github import API, R, fx, gh, mock_github
from test_linear import P1, P2, client, mock_linear_pages

runner = CliRunner()
TEAM = CompareTeam(key="t1", linear_team_id="team-exa", repos=["example-org/app"])
SHARED = CompareTeam(key="t1", linear_team_id="team-exa", repos=["example-org/app"], shared_repos=["example-org/app"])
T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def real_key(monkeypatch):
    monkeypatch.setattr(compare_sync_mod, "resolve_team_key", lambda linear, tid: REAL_KEY)


def pr(**kw) -> PullRequest:
    base = dict(id="example-org/app#1", repo="example-org/app", number=1, author="Alex-Example", title="Secret title",
                body="Secret body", head_ref="feature/exa-12-widget", labels=["feature"], created_at=T0, merged_at=T0,
                merge_commit_sha="m1", first_commit_at=T0, additions=3, deletions=1, linear_keys=["EXA-12"],
                reverts_shas=["abc"], reverts_pr=7, updated_at=T0, files=["src/secret.py"])
    base.update(kw)
    return PullRequest(**base)


def keep(team=TEAM, **kw):
    return compare_keep(team, **kw)


def run_sync(tmp_path, linear=None, github=None):
    return compare_sync(tmp_path / "config", tmp_path / "data", NOW,
                        linear if linear is not None else client(), github if github is not None else gh())


def stored_text(data) -> str:
    return "\n".join(p.read_text() for p in sorted((data / "compare").rglob("*")) if p.is_file() and p.suffix != ".yaml")


# ---------------------------------------------------------------- gate


class Boom:
    def __getattr__(self, name):
        raise AssertionError(f"client used while comparison is off: {name}")


@respx.mock
def test_disabled_syncs_nothing(tmp_path):
    write_compare(tmp_path / "data", enabled=False)
    before = sorted(p.relative_to(tmp_path) for p in (tmp_path / "data" / "compare").rglob("*"))
    with pytest.raises(CompareDisabled):
        run_sync(tmp_path, linear=Boom(), github=Boom())
    assert len(respx.calls) == 0
    assert sorted(p.relative_to(tmp_path) for p in (tmp_path / "data" / "compare").rglob("*")) == before
    assert not (tmp_path / "data" / "compare" / "t1" / "raw").exists()


def test_foreign_prefixes_neutralised():
    k = keep()
    out = k(pr(linear_keys=["OTHER-7", "EXA-12"]))
    assert out.linear_keys == ["t1-7", "t1-12"]
    issue = Issue(id="i1", key="MOVED-9", team_id="tm", title="x", state_id="s", created_at=T0, updated_at=T0)
    assert k(issue).key == "t1-9"


@respx.mock
def test_unsupported_attribution_fails_loudly_but_linear_syncs(tmp_path):
    from em.compare.config import team_config_path
    from em.config import load_team, save_team
    write_compare(tmp_path / "data")
    path = team_config_path(tmp_path / "data", "t1")
    team = load_team(path)
    team.repos[0].attribution = "author"
    save_team(team, path)
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    res = run_sync(tmp_path)["t1"]
    assert res["linear"]["ok"] and res["github"]["ok"] is False
    assert "example-org/app" in res["github"]["error"] and "unsupported" in res["github"]["error"]
    assert not any(c.request.url.host == "api.github.com" for c in respx.calls)
    assert compare_store(tmp_path / "data", "t1").load(Issue)


def test_cli_disabled_prints_reason_and_exits_zero(tmp_path):
    write_compare(tmp_path / "data", enabled=False)
    res = runner.invoke(app, ["compare", "sync", "--config", str(tmp_path / "config"), "--data", str(tmp_path / "data")])
    assert res.exit_code == 0
    assert "Cross-team comparison is off until access and approval are confirmed" in res.output
    assert not (tmp_path / "data" / "compare" / "t1" / "raw").exists()


# ---------------------------------------------------------------- keep


def test_pull_request_minimised():
    out = keep()(pr())
    assert (out.title, out.body, out.labels, out.files) == ("", "", [], [])
    assert out.head_ref == ""  # no hotfix prefix matched: branch slug dropped (C6)
    assert out.linear_keys == ["t1-12"]  # real prefix rewritten (C4)
    assert out.author == "gh:" + hashlib.sha256(b"alex-example").hexdigest()[:12]  # C5, case-insensitive
    assert (out.merge_commit_sha, out.first_commit_at, out.reverts_shas, out.reverts_pr) == ("m1", T0, ["abc"], 7)


def test_hotfix_detection_survives_minimisation():
    out = keep(hotfix_branch_prefixes=["hotfix/"], hotfix_labels=["hotfix"])(
        pr(head_ref="hotfix/exa-12-leaky-title", labels=["Hotfix", "feature"]))
    assert out.head_ref == "hotfix/" and out.labels == ["hotfix"]


def test_bot_logins_kept_verbatim_humans_hashed():
    k = keep()
    assert k(pr(author="dependabot[bot]")).author == "dependabot[bot]"
    rev = PrReview(id="r1", pr_id="example-org/app#1", author="Blake-Sample", state="APPROVED", submitted_at=T0)
    assert k(rev).author == opaque_login("blake-sample") != "Blake-Sample"
    assert k(rev.model_copy(update={"author": "ci[bot]"})).author == "ci[bot]"


def test_shared_repo_keeps_only_linked_prs():
    k = keep(SHARED)
    assert k(pr(linear_keys=[])) is None
    assert k(pr(linear_keys=["EXA-1"])) is not None
    assert keep(TEAM)(pr(linear_keys=[])) is not None  # owned repo: everything kept
    # a review of a dropped shared PR is dropped with it
    k2 = keep(SHARED)
    k2(pr(id="example-org/app#2", number=2, linear_keys=[]))
    k2(pr())
    rev = lambda n: PrReview(id=f"r{n}", pr_id=f"example-org/app#{n}", author="x", state="APPROVED", submitted_at=T0)
    assert k2(rev(2)) is None and k2(rev(1)) is not None


def test_issue_minimised_and_dropped_kinds():
    k = keep(issue_labels=["incident"])
    ts = T0
    issue = Issue(id="i1", key="EXA-5", team_id="tm", title="Secret", project_id="p", cycle_id="c1", estimate=3,
                  priority=1, labels=["incident", "Acme Payroll Rewrite"], assignee_id="u1", creator_id="u2", parent_id="i0", state_id="s",
                  created_at=ts, updated_at=ts, relations=[Relation(type="blocks", issue_id="i2")],
                  pr_urls=["https://github.com/example-org/app/pull/1"], sort_order=1.0)
    out = k(issue)
    assert out.key == "t1-5" and out.title == "" and out.pr_urls == []
    assert (out.cycle_id, out.estimate, out.labels, out.assignee_id) == ("c1", 3, ["incident"], "u1")  # canary label dropped
    assert out.relations == issue.relations
    assert (out.project_id, out.creator_id, out.parent_id, out.priority) == (None, None, None, None)
    ev = k(IssueEvent(id="e", issue_id="i1", at=ts, kind="state", from_value="a", to_value="b", actor_id="u9"))
    assert ev.actor_id is None and (ev.from_value, ev.to_value) == ("a", "b")
    assert k(IssueComment(id="c", issue_id="i1", created_at=ts)) is None
    assert k(LinearUser(id="u", name="Real Name")) is None
    assert k(Project(id="p", name="Real", status="x")) is None
    assert k(Deploy(id="d", repo="example-org/app", sha="s", at=ts, environment="production", source="deployments",
                    status="success")) is not None


# ---------------------------------------------------------------- end to end


@respx.mock
def test_canaries_absent_from_stored_jsonl(tmp_path):
    write_compare(tmp_path / "data")
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    res = run_sync(tmp_path)
    assert res["t1"]["linear"]["ok"] and res["t1"]["github"]["ok"]
    store = compare_store(tmp_path / "data", "t1")
    assert store.load(Issue) and store.load(PullRequest) and store.load(PrReview)
    text = stored_text(tmp_path / "data")
    for canary in (REAL_KEY, "Synthetic issue", "feature/exa-12", "revert-42", "alex-example", "blake-sample",
                   "add widget", "Implements EXA-12"):
        assert canary not in text, canary
    assert "t1-12" in text and "gh:" in text
    assert {i.key[:3] for i in store.load(Issue)} == {"t1-"}
    cursors = store.read_state("cursors")
    assert "linear:t1" in cursors and not any(REAL_KEY in k for k in cursors)  # C2/C4: neutral cursor key


@respx.mock
def test_deploys_synced_when_configured(tmp_path):
    write_compare(tmp_path / "data")
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    run_sync(tmp_path)
    deploys = compare_store(tmp_path / "data", "t1").load(Deploy)
    assert {d.id for d in deploys} == {"example-org/app:dep-2001", "example-org/app:dep-2002"}


@respx.mock
def test_shared_repo_end_to_end_keeps_only_linked(tmp_path):
    write_compare(tmp_path / "data", shared=True)
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    run_sync(tmp_path)
    prs = compare_store(tmp_path / "data", "t1").load(PullRequest)
    assert prs and all(p.linear_keys for p in prs)
    assert "example-org/app#30" not in {p.id for p in prs}  # unlinked "old change"


@respx.mock
def test_team_store_untouched(tmp_path):
    write_compare(tmp_path / "data")
    team = JsonlStore(tmp_path / "data")
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    run_sync(tmp_path)
    assert not (tmp_path / "data" / "raw").exists() and team.read_state("cursors") == {}
    assert team_dir(tmp_path / "data", "t1").is_dir()


@respx.mock
def test_second_sync_works_from_neutral_cursor_key(tmp_path):
    write_compare(tmp_path / "data")
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    run_sync(tmp_path)
    respx.calls.clear()
    mock_linear_pages(respx, P1, P2)  # fresh page sequence for the second run
    again = run_sync(tmp_path)
    assert again["t1"]["linear"]["ok"]
    assert REAL_KEY not in stored_text(tmp_path / "data")
