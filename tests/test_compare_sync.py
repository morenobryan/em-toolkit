import hashlib
import hmac
import os
import stat
import json
from datetime import datetime, timezone

import httpx
import pytest
import respx
from typer.testing import CliRunner

from conftest import NOW, TEST_COMPARE_SECRET
from em.cli import app
from em.compare import sync as compare_sync_mod
from em.compare.config import CompareTeam, compare_store, team_dir
from em.compare.sync import CompareDisabled, compare_keep, compare_sync, opaque_linear_user, opaque_login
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
    assert res["github"]["error"] == "unsupported_attribution"
    assert "example-org/app" in res["github"]["detail"] and "unsupported" in res["github"]["detail"]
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
    # C5 (revised): HMAC-SHA256 with the per-install secret, case-insensitive; never a plain hash
    want = hmac.new(TEST_COMPARE_SECRET.encode(), b"alex-example", hashlib.sha256).hexdigest()[:12]
    assert out.author == "gh:" + want
    assert out.author != "gh:" + hashlib.sha256(b"alex-example").hexdigest()[:12]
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
                  pr_urls=["https://github.com/example-org/app/pull/1"], sort_order=1.0,
                  url="https://linear.app/real-org/issue/EXA-5/secret-title")
    out = k(issue)
    assert out.url is None  # the url holds the real key and a title slug
    assert out.key == "t1-5" and out.title == "" and out.pr_urls == []
    assert (out.cycle_id, out.estimate, out.labels) == ("c1", 3, ["incident"])  # canary label dropped
    assert out.assignee_id == opaque_linear_user("u1")  # M4: no raw Linear user id
    assert k(out).assignee_id == out.assignee_id  # a stored issue kept again (the I3 recheck) is unchanged
    assert out.relations == issue.relations
    assert (out.project_id, out.creator_id, out.parent_id, out.priority) == (None, None, None, None)
    ev = k(IssueEvent(id="e", issue_id="i1", at=ts, kind="state", from_value="a", to_value="b", actor_id="u9"))
    assert ev.actor_id is None and (ev.from_value, ev.to_value) == ("a", "b")
    moved = k(IssueEvent(id="e2", issue_id="i1", at=ts, kind="assignee", from_value=None, to_value="u1"))
    assert (moved.from_value, moved.to_value) == (None, opaque_linear_user("u1"))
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
                   "add widget", "Implements EXA-12", "lin-alex", "lin-blake"):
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


# ---------------------------------------------------------------- final review fixes


def test_linear_user_ids_use_the_secret(monkeypatch):
    a = opaque_linear_user("lin-alex")
    assert a.startswith("ln:") and len(a) == 15 and a == opaque_linear_user("lin-alex")
    assert a == "ln:" + hmac.new(TEST_COMPARE_SECRET.encode(), b"lin-alex", hashlib.sha256).hexdigest()[:12]
    monkeypatch.setenv("EM_COMPARE_SECRET", "another-secret-0123456789abcdef0123456789")
    assert opaque_linear_user("lin-alex") != a


def test_login_ids_use_the_secret(monkeypatch):
    a = opaque_login("Alex-Example")
    monkeypatch.setenv("EM_COMPARE_SECRET", "another-secret-0123456789abcdef0123456789")
    assert opaque_login("alex-example") != a and opaque_login("ALEX-example") == opaque_login("alex-example")
    assert opaque_login("dependabot[bot]") == "dependabot[bot]"


def test_secret_file_created_once_with_mode_0600(tmp_path, monkeypatch):
    from em.compare.sync import compare_secret, secret_path
    monkeypatch.delenv("EM_COMPARE_SECRET")
    monkeypatch.setenv("HOME", str(tmp_path))
    path = secret_path()
    assert path == tmp_path / ".config" / "em" / "compare-secret" and not path.exists()
    first = compare_secret()
    assert len(first) == 32 and path.read_bytes() == first
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert compare_secret() == first  # reused, never regenerated
    a = opaque_login("alex-example")
    path.unlink()
    assert opaque_login("alex-example") != a  # a lost secret changes the ids (documented)


@pytest.mark.parametrize("msg,category", [
    ("GitHub HTTP 404 for /repos/canary-org/secret-service/pulls", "not_found"),
    ("Linear team not found: 1234", "not_found"),
    ("GitHub HTTP 401 for /repos/x/y", "auth"),
    ("Linear HTTP 401", "auth"),
    ("Linear GraphQL error: Authentication required, not authenticated", "auth"),
    ("GitHub HTTP 403 for /repos/x/y", "auth"),
    ("GitHub rate limit: retries exhausted", "rate_limit"),
    ("Linear rate limit: retries exhausted", "rate_limit"),
    ("attribution mode unsupported for comparison teams: a/b (author)", "unsupported_attribution"),
    ("missing token", "config"),
    ("t1 team config: bad yaml", "config"),
    ("t1 has no Linear team id", "config"),
    ("a/b: deploy_source workflow needs workflow_file", "config"),
    ("GitHub payload error: KeyError('x')", "payload"),
    ("Linear returned invalid JSON", "payload"),
    ("GitHub search returned an unexpected body", "payload"),
    ("GitHub HTTP 502: retries exhausted", "other"),
    ("something else entirely", "other"),
])
def test_error_categories(msg, category):
    from em.compare.sync import error_category
    assert error_category(msg) == category


@respx.mock
def test_cli_sync_output_names_no_repo(tmp_path, monkeypatch):
    from em.compare.config import load_compare, save_compare, writable_compare_path, team_config_path
    from em.config import load_team, save_team
    canary = "canary-org/secret-service"
    data = tmp_path / "data"
    write_compare(data)
    cc = load_compare(tmp_path / "config", data)
    cc.teams[0].repos = [canary]
    save_compare(cc, writable_compare_path(data))
    team = load_team(team_config_path(data, "t1"))
    team.repos[0].name = canary
    save_team(team, team_config_path(data, "t1"))
    monkeypatch.setenv("LINEAR_API_KEY", "key-123")
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    mock_linear_pages(respx, P1, P2)
    respx.get(url__regex=rf"{API}/repos/canary-org/secret-service.*").mock(return_value=httpx.Response(404))
    base = ["compare", "sync", "--config", str(tmp_path / "config"), "--data", str(data),
            "--now", "2026-11-24T12:00:00Z"]
    for extra in ((), ("--json",)):
        r = runner.invoke(app, [*base, *extra])
        assert r.exit_code == 0, r.output
        assert canary not in r.output and "secret-service" not in r.output and "canary" not in r.output
    out = json.loads(runner.invoke(app, [*base, "--json"]).output)
    assert out["t1"]["github"] == {"ok": False, "records": {}, "error": "not_found"}
    assert "t1 github: failed (not_found)" in runner.invoke(app, base).output
    detail = runner.invoke(app, [*base, "--detail"])
    assert detail.exit_code == 0 and canary in detail.output  # only em-compare-setup uses --detail


def test_backfill_covers_window_plus_trailing_windows():
    from em.compare.sync import comparison_backfill_months
    from em.config import CatalogueParams
    p = CatalogueParams()
    # 12 + max(26 estimation weeks, 6 cycles x 2 weeks) = 38 weeks -> ceil(38 / 4.3) + 1
    assert comparison_backfill_months(12, p, 2) == 10
    assert comparison_backfill_months(12, p.model_copy(update={"velocity_window": 20}), 2) == 14  # 12+40=52
    assert comparison_backfill_months(12, p.model_copy(update={"estimation_window_weeks": 4}), None) == 5  # 16 wks
    assert comparison_backfill_months(26, p, 2) == 14  # 52 weeks


@respx.mock
def test_sync_uses_the_computed_backfill(tmp_path, monkeypatch):
    seen = {}
    real = compare_sync_mod.sync_linear

    def spy(linear, target, team, cursors, now, **kw):
        seen["backfill"] = team.backfill_months
        return real(linear, target, team, cursors, now, **kw)

    monkeypatch.setattr(compare_sync_mod, "sync_linear", spy)
    write_compare(tmp_path / "data")
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    run_sync(tmp_path)
    from em.compare.config import team_config_path
    from em.config import load_team
    cycle = load_team(team_config_path(tmp_path / "data", "t1")).cycles.length_weeks
    from em.config import CatalogueParams
    assert seen["backfill"] == compare_sync_mod.comparison_backfill_months(12, CatalogueParams(), cycle)


@respx.mock
def test_sync_records_per_source_last_success(tmp_path):
    from em.compare.sync import LAST_SUCCESS_STATE
    from em.compare.config import team_config_path
    from em.config import load_team, save_team
    write_compare(tmp_path / "data")
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    run_sync(tmp_path)
    store = compare_store(tmp_path / "data", "t1")
    assert store.read_state(LAST_SUCCESS_STATE) == {"linear": NOW.isoformat(), "github": NOW.isoformat()}
    # a later failing github keeps the old github time
    path = team_config_path(tmp_path / "data", "t1")
    team = load_team(path)
    team.repos[0].attribution = "author"
    save_team(team, path)
    later = NOW.replace(hour=NOW.hour + 1)
    respx.calls.clear()
    mock_linear_pages(respx, P1, P2)
    compare_sync(tmp_path / "config", tmp_path / "data", later, client(), gh())
    assert store.read_state(LAST_SUCCESS_STATE) == {"linear": later.isoformat(), "github": NOW.isoformat()}
    text = (store.root / "state" / f"{LAST_SUCCESS_STATE}.json").read_text()
    assert REAL_KEY not in text and "example-org" not in text


@respx.mock
def test_full_history_ignores_stored_cursors(tmp_path):
    write_compare(tmp_path / "data")
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    run_sync(tmp_path)
    seen = []
    real_l, real_g = compare_sync_mod.sync_linear, compare_sync_mod.sync_github

    def spy_l(linear, target, team, cursors, now, **kw):
        seen.append(("linear", dict(cursors), kw.get("full_history")))
        return real_l(linear, target, team, cursors, now, **kw)

    def spy_g(github, target, team, cursors, now, **kw):
        seen.append(("github", dict(cursors)))
        return real_g(github, target, team, cursors, now, **kw)

    respx.calls.clear()
    mock_linear_pages(respx, P1, P2)
    mp = pytest.MonkeyPatch()
    mp.setattr(compare_sync_mod, "sync_linear", spy_l)
    mp.setattr(compare_sync_mod, "sync_github", spy_g)
    compare_sync(tmp_path / "config", tmp_path / "data", NOW, client(), gh(), full_history=True)
    mp.undo()
    assert seen[0] == ("linear", {}, True)
    assert seen[1][0] == "github" and not any(k.startswith("github") for k in seen[1][1])  # no stored cursor
    assert "linear:t1" in compare_store(tmp_path / "data", "t1").read_state("cursors")


def test_short_or_empty_secret_is_refused(tmp_path, monkeypatch):
    from em.compare.sync import compare_secret, secret_path
    monkeypatch.setenv("EM_COMPARE_SECRET", "short")
    with pytest.raises(ValueError):
        compare_secret()
    monkeypatch.delenv("EM_COMPARE_SECRET")
    monkeypatch.setenv("HOME", str(tmp_path))
    path = secret_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")  # e.g. a run that died mid-write under the old code
    with pytest.raises(ValueError):
        compare_secret()
    assert not list(path.parent.glob(".compare-secret.*"))  # no temp files left behind


def test_scheduled_commands_never_echo_config_error_text(tmp_path):
    from typer.testing import CliRunner
    from em.cli import app
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    (data / "config" / "compare.yaml").write_text(
        "teams:\n- key: t1\n  label: Zqx Secret Payroll Team\n  bogus_field: 1\n", encoding="utf-8")
    for cmd in (["status", "--json"], ["sync"], ["snapshot"], ["report", "--json"], ["build-vp", "--json"]):
        r = CliRunner().invoke(app, ["compare", *cmd, "--data", str(data)])
        assert r.exit_code != 0, cmd
        assert "Zqx" not in r.output and "bogus_field" not in r.output, (cmd, r.output)


@respx.mock
def test_linear_resume_state_uses_the_neutral_key(tmp_path):
    """The resume state a failed walk leaves is named by the neutral key, never the real one (C4)."""
    from test_linear import mock_linear_page_then_429
    write_compare(tmp_path / "data")
    mock_linear_page_then_429(respx)
    mock_github(respx)
    res = run_sync(tmp_path)
    assert not res["t1"]["linear"]["ok"]
    store = compare_store(tmp_path / "data", "t1")
    assert store.read_state("linear-resume_t1")["end_cursor"] == "cur-1"
    names = [p.name for p in (tmp_path / "data" / "compare").rglob("*")]
    assert not any(REAL_KEY.casefold() in n.casefold() for n in names)
    assert REAL_KEY not in stored_text(tmp_path / "data")


def test_compare_keep_uses_a_given_secret(monkeypatch):
    monkeypatch.delenv("EM_COMPARE_SECRET")
    monkeypatch.setattr("em.compare.sync.compare_secret", lambda: pytest.fail("secret file read"))
    keep = compare_keep(CompareTeam(key="t1", repos=["o/r"]), secret=b"x" * 32)
    pr = PullRequest(id="o/r#1", repo="o/r", number=1, author="alice", title="t", body="", head_ref="x",
                     created_at=NOW, additions=1, deletions=0, updated_at=NOW)
    assert keep(pr).author == opaque_login("alice", b"x" * 32)


def test_compare_keep_refuses_a_short_given_secret():
    with pytest.raises(ValueError, match="shorter than 32 bytes"):
        compare_keep(CompareTeam(key="t1", repos=["o/r"]), secret=b"short")
