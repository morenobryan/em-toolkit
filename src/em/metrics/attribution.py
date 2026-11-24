"""Which PRs and deploys belong to the team, per repo attribution mode."""

from __future__ import annotations

from fnmatch import fnmatchcase

from em.config import RepoConfig
from em.metrics.rows import ComputeContext
from em.model import Deploy, PullRequest


def same_login(a: str, b: str) -> bool:
    """GitHub logins are case-insensitive."""
    return a.lower() == b.lower()


def is_bot(login: str) -> bool:
    return login.endswith("[bot]")


def _belongs(ctx: ComputeContext, repo: RepoConfig, pr: PullRequest) -> bool:
    mode = repo.attribution
    if mode == "whole_repo":
        return True
    if mode == "linked_linear_team":
        prefix = ctx.team.linear_team_key.upper() + "-"
        return any(k.upper().startswith(prefix) for k in pr.linear_keys)
    if mode == "author":
        return pr.author.lower() in {p.github.lower() for p in ctx.team.people if p.github}
    # paths (Ruling R1): any changed file matching any glob
    return any(fnmatchcase(f, g) for f in pr.files for g in repo.paths)


def team_prs(ctx: ComputeContext) -> list[PullRequest]:
    repos = {r.name: r for r in ctx.team.repos}
    return [p for p in ctx.prs if p.repo in repos and _belongs(ctx, repos[p.repo], p)]


def team_deploys(ctx: ComputeContext) -> list[Deploy]:
    repos = {r.name: r for r in ctx.team.repos}
    shas_by_repo: dict[str, set[str]] = {}
    for p in team_prs(ctx):
        if p.merge_commit_sha and p.merged_at is not None:
            shas_by_repo.setdefault(p.repo, set()).add(p.merge_commit_sha)
    out = []
    for d in ctx.deploys:
        repo = repos.get(d.repo)
        if repo is None:
            continue
        if repo.attribution == "whole_repo" or shas_by_repo.get(d.repo, set()).intersection(d.commit_shas):
            out.append(d)
    return out
