from datetime import datetime, timezone

from em.metrics.attribution import is_bot, team_deploys, team_prs
from em.model import Deploy, PullRequest
from fixtures.synth import synth_ctx

T = datetime(2026, 11, 3, 10, tzinfo=timezone.utc)


def pr(number=900, repo="example-org/app", author="ada", linear_keys=(), files=(), merge_sha=None, **kw):
    return PullRequest(
        id=f"{repo}#{number}", repo=repo, number=number, author=author, title="t", body="",
        head_ref="h", created_at=T, merged_at=T, merge_commit_sha=merge_sha or f"x{number}",
        additions=1, deletions=1, linear_keys=list(linear_keys), updated_at=T, files=list(files), **kw)


def set_repo(ctx, **kw):
    for k, v in kw.items():
        setattr(ctx.team.repos[0], k, v)


def test_linked_team_filters_other_team_prs():
    ctx = synth_ctx(extra_prs=[pr(linear_keys=["OPS-1"])])
    got = team_prs(ctx)
    assert all("EXA" in k for p in got for k in p.linear_keys)
    assert 900 not in {p.number for p in got}


def test_whole_repo_includes_all():
    ctx = synth_ctx(extra_prs=[pr(linear_keys=["OPS-1"])])
    set_repo(ctx, attribution="whole_repo")
    assert 900 in {p.number for p in team_prs(ctx)}


def test_author_attribution():
    ctx = synth_ctx(extra_prs=[pr(901, author="ada-synth"), pr(902, author="stranger")])
    set_repo(ctx, attribution="author")
    nums = {p.number for p in team_prs(ctx)}
    assert 901 in nums and 902 not in nums


def test_paths_attribution_globs():
    ctx = synth_ctx(extra_prs=[pr(903, files=["services/api/x.py"]), pr(904, files=["web/y.ts"]), pr(905)])
    set_repo(ctx, attribution="paths", paths=["services/api/*"])
    nums = {p.number for p in team_prs(ctx)}
    assert nums == {903}


def test_unconfigured_repo_excluded():
    ctx = synth_ctx(extra_prs=[pr(906, repo="other/repo", linear_keys=["EXA-1"])])
    assert 906 not in {p.number for p in team_prs(ctx)}


def test_team_deploys_by_merge_sha_and_whole_repo():
    ctx = synth_ctx()
    ids = {d.id.split(":")[-1] for d in team_deploys(ctx)}
    assert {"dep-2", "dep-6", "dep-7"} <= ids
    assert not ids & {"dep-1", "dep-8", "dep-9", "dep-10"}  # baseline / direct commits only
    set_repo(ctx, attribution="whole_repo")
    assert team_deploys(ctx) == ctx.deploys
    d = Deploy(id="d", repo="other/repo", sha="s", at=T, environment="production", source="x",
               status="success", commit_shas=["x1"])
    ctx.deploys.append(d)
    assert d not in team_deploys(ctx)


def test_is_bot():
    assert is_bot("ci-bot[bot]") and not is_bot("ada")


def test_author_login_case_insensitive():
    ctx = synth_ctx(extra_prs=[pr(907, author="ADA-Synth")])
    set_repo(ctx, attribution="author")
    ctx.team.people[0].github = "Ada-SYNTH"
    assert 907 in {p.number for p in team_prs(ctx)}


def test_linear_key_case_insensitive():
    ctx = synth_ctx(extra_prs=[pr(908, linear_keys=["exa-9"])])
    assert 908 in {p.number for p in team_prs(ctx)}
