"""DORA metrics with causal change-failure attribution.

A change failure is attributed to a deploy only through an explicit causal link, never by
time proximity:

- revert: a merged revert PR whose `reverts_shas` (a PR merge sha, or any commit sha
  shipped in a deploy) or `reverts_pr` resolves to something shipped in deploy D.
- hotfix: a merged PR on a hotfix branch / with a hotfix label whose `linear_keys` name an
  issue whose (other) PR shipped in D.
- incident: an issue labelled with an incident label whose `pr_urls` or relations (either side) lead to a
  PR shipped in D. Incidents with no such link are kept as unattributed failures.

The only time rule is causal ordering: a deploy that happened after the failure was
detected cannot have caused it. When several deploys qualify, the earliest one is blamed.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from em.metrics.attribution import team_deploys, team_prs
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.model import Deploy, Issue, PullRequest
from em.periods import Period
from em.stats.summary import median, p85

HOUR = 3600.0


@dataclass(frozen=True)
class Failure:
    deploy_id: str | None
    kind: Literal["revert", "hotfix", "incident"]
    detected_at: datetime
    restored_at: datetime | None
    source_id: str


# ------------------------------------------------------------------------ helpers


def _ratio(num: float, den: float) -> float | None:
    return num / den if den else None


def _repo_names(ctx: ComputeContext) -> set[str]:
    return {r.name for r in ctx.team.repos}


def _deploys(ctx: ComputeContext) -> list[Deploy]:
    """Non-baseline team deploys in time order."""
    return sorted((d for d in team_deploys(ctx) if not d.baseline), key=lambda d: (d.at, d.id))


def _first_deploy_with(deploys: list[Deploy], repo: str, sha: str) -> Deploy | None:
    return next((d for d in deploys if d.repo == repo and sha in d.commit_shas), None)


def shipped_in(ctx: ComputeContext) -> dict[str, str]:
    """PR id -> id of the first non-baseline team deploy whose commit_shas contain its merge sha."""
    deploys = _deploys(ctx)
    out: dict[str, str] = {}
    for p in team_prs(ctx):
        if p.merged_at is None or not p.merge_commit_sha:
            continue
        d = _first_deploy_with(deploys, p.repo, p.merge_commit_sha)
        if d is not None:
            out[p.id] = d.id
    return out


def _is_revert(p: PullRequest) -> bool:
    return bool(p.reverts_shas) or p.reverts_pr is not None


def _is_hotfix(ctx: ComputeContext, p: PullRequest) -> bool:
    inc = ctx.team.incidents
    labels = {lbl.casefold() for lbl in p.labels}
    return (any(p.head_ref.startswith(prefix) for prefix in inc.hotfix_branch_prefixes)
            or any(h.casefold() in labels for h in inc.hotfix_labels))


def _pr_id_from_url(url: str) -> str | None:
    """'https://github.com/owner/repo/pull/12' -> 'owner/repo#12'."""
    parts = url.rstrip("/").split("/")
    if len(parts) >= 4 and parts[-2] == "pull" and parts[-1].isdigit():
        return f"{parts[-4]}/{parts[-3]}#{parts[-1]}"
    return None


class _Index:
    """Lookups shared by the failure detectors."""

    def __init__(self, ctx: ComputeContext):
        repos = _repo_names(ctx)
        self.deploys = _deploys(ctx)
        self.deploy_by_id = {d.id: d for d in self.deploys}
        self.shipped = shipped_in(ctx)
        self.repo_prs = [p for p in ctx.prs if p.repo in repos]
        self.pr_by_sha = {(p.repo, p.merge_commit_sha): p for p in self.repo_prs if p.merge_commit_sha}
        self.pr_by_number = {(p.repo, p.number): p for p in self.repo_prs}
        self.issue_by_id = {i.id: i for i in ctx.issues}
        self.prs_by_key: dict[str, set[str]] = defaultdict(set)
        for p in self.repo_prs:
            for k in p.linear_keys:
                self.prs_by_key[k.upper()].add(p.id)
        self.issue_by_key = {i.key.upper(): i for i in ctx.issues}
        # Linear stores a relation only on the side that created it: index the reverse
        # direction so a link made from the ticket to the incident is still seen.
        self.related_from: dict[str, set[str]] = defaultdict(set)
        for i in ctx.issues:
            for rel in i.relations:
                self.related_from[rel.issue_id].add(i.id)
        # Restoration happens when the fix ships, in any production deploy of the repo.
        self.all_deploys = sorted((d for d in ctx.deploys if d.repo in repos and not d.baseline),
                                  key=lambda d: (d.at, d.id))

    def issue_prs(self, issue: Issue) -> set[str]:
        out = set(self.prs_by_key.get(issue.key.upper(), set()))
        out.update(pid for pid in map(_pr_id_from_url, issue.pr_urls) if pid)
        return out

    def earliest(self, deploy_ids, before: datetime) -> str | None:
        """Earliest deploy among `deploy_ids` that happened no later than `before`."""
        cands = [self.deploy_by_id[d] for d in deploy_ids if d in self.deploy_by_id]
        cands = [d for d in cands if d.at <= before]
        return min(cands, key=lambda d: (d.at, d.id)).id if cands else None

    def deployed_at(self, p: PullRequest) -> datetime | None:
        if p.merged_at is None or not p.merge_commit_sha:
            return None
        d = _first_deploy_with(self.all_deploys, p.repo, p.merge_commit_sha)
        return d.at if d else None


# ------------------------------------------------------------------------ failures


def _revert_targets(ix: _Index, p: PullRequest) -> set[str]:
    """Deploy ids shipping what revert PR `p` reverts."""
    out: set[str] = set()
    for sha in p.reverts_shas:
        target = ix.pr_by_sha.get((p.repo, sha))
        if target is not None and target.id in ix.shipped:
            out.add(ix.shipped[target.id])
            continue
        d = _first_deploy_with(ix.deploys, p.repo, sha)
        if d is not None:
            out.add(d.id)
    if p.reverts_pr is not None:
        target = ix.pr_by_number.get((p.repo, p.reverts_pr))
        if target is not None and target.id in ix.shipped:
            out.add(ix.shipped[target.id])
    return out


def _hotfix_targets(ix: _Index, p: PullRequest) -> set[str]:
    """Deploy ids that shipped another PR of an issue named by hotfix PR `p`."""
    out: set[str] = set()
    for key in p.linear_keys:
        issue = ix.issue_by_key.get(key.upper())
        prs = ix.issue_prs(issue) if issue else set(ix.prs_by_key.get(key.upper(), set()))
        out.update(ix.shipped[pid] for pid in prs if pid != p.id and pid in ix.shipped)
    return out


def _incident_targets(ix: _Index, inc: Issue) -> set[str]:
    prs = {pid for pid in map(_pr_id_from_url, inc.pr_urls) if pid}
    related = {rel.issue_id for rel in inc.relations} | ix.related_from.get(inc.id, set())
    for iid in sorted(related):
        target = ix.issue_by_id.get(iid)
        if target is not None:
            prs |= ix.issue_prs(target)
    return {ix.shipped[pid] for pid in prs if pid in ix.shipped}


def _is_incident(ctx: ComputeContext, issue: Issue) -> bool:
    wanted = {lbl.casefold() for lbl in ctx.team.incidents.linear_labels}
    return issue.canceled_at is None and any(lbl.casefold() in wanted for lbl in issue.labels)


def failures(ctx: ComputeContext) -> list[Failure]:
    return _failures(ctx, _Index(ctx))


def _failures(ctx: ComputeContext, ix: _Index) -> list[Failure]:
    out: list[Failure] = []
    use_reverts = ctx.team.incidents.use_reverts
    for p in ix.repo_prs:
        if p.merged_at is None:
            continue
        if use_reverts and _is_revert(p):
            kind, targets = "revert", _revert_targets(ix, p)
        elif _is_hotfix(ctx, p):
            kind, targets = "hotfix", _hotfix_targets(ix, p)
        else:
            continue
        deploy_id = ix.earliest(targets, before=p.created_at)
        if deploy_id is not None:  # reverts/hotfixes of unshipped changes are not failures
            out.append(Failure(deploy_id, kind, p.created_at, ix.deployed_at(p), p.id))
    for issue in ctx.issues:
        if _is_incident(ctx, issue):
            deploy_id = ix.earliest(_incident_targets(ix, issue), before=issue.created_at)
            out.append(Failure(deploy_id, "incident", issue.created_at, issue.completed_at, issue.id))
    return sorted(out, key=lambda f: (f.detected_at, f.source_id))


# ------------------------------------------------------------------------ rows


def compute_dora(ctx: ComputeContext) -> list[MetricRow]:
    ix = _Index(ctx)
    if not ix.deploys:
        return []  # no team deploy with known commits yet: nothing to measure
    # Weeks before the first non-baseline team deploy are not emitted: a baseline deploy only
    # marks where tracking began and ships nothing, so earlier weeks would be false zeros.
    start = ix.deploys[0].at
    unknown = [d for d in ix.all_deploys if d.commits_unknown]
    fails = _failures(ctx, ix)
    failed = {f.deploy_id for f in fails if f.deploy_id is not None}
    prs_by_id = {p.id: p for p in ix.repo_prs}
    shipped_by_deploy: dict[str, list[PullRequest]] = defaultdict(list)
    for pid, did in ix.shipped.items():
        shipped_by_deploy[did].append(prs_by_id[pid])
    rows: list[MetricRow] = []
    for wk in ctx.weeks:
        if wk.start > ctx.now or wk.end <= start:
            continue
        rows += _week_rows(ctx, wk, ix.deploys, fails, failed, shipped_by_deploy, unknown)
    return rows


def _week_rows(ctx: ComputeContext, wk: Period, deploys: list[Deploy], fails: list[Failure],
               failed: set[str], shipped_by_deploy: dict[str, list[PullRequest]],
               unknown: list[Deploy]) -> list[MetricRow]:
    deps = [d for d in deploys if wk.start <= d.at < wk.end]
    n_dep = len(deps)
    # A deploy whose compare failed (commits_unknown) cannot be attributed or linked to PRs:
    # coverage = team deploys with known commits / (those + the repo's unknown deploys).
    n_unknown = sum(1 for d in unknown if wk.start <= d.at < wk.end)
    n_known = sum(1 for d in deps if not d.commits_unknown)
    cov = _ratio(n_known, n_known + n_unknown) if n_known + n_unknown else 1.0
    out = [make_row(ctx, "dora.deploy_frequency", wk, float(n_dep), n_dep, cov,
                    extras={"commits_unknown_deploys": n_unknown})]

    shipped = [(p, d) for d in deps for p in shipped_by_deploy.get(d.id, [])]
    leads = [(d.at - p.first_commit_at).total_seconds() / HOUR for p, d in shipped if p.first_commit_at]
    out.append(make_row(ctx, "dora.lead_time", wk, median(leads), len(leads),
                        _ratio(len(leads), len(shipped)), extras={"p85": p85(leads)}))

    n_failed = sum(1 for d in deps if d.id in failed)
    out.append(make_row(ctx, "dora.change_failure_rate", wk, _ratio(n_failed, n_dep), n_dep,
                        cov if n_dep else None, extras={"failed_deploys": n_failed}))

    detected = [f for f in fails if wk.start <= f.detected_at < wk.end]
    incidents = [f for f in detected if f.kind == "incident"]
    unattributed = sum(1 for f in incidents if f.deploy_id is None)
    out.append(make_row(ctx, "dora.unattributed_failures", wk, float(unattributed), unattributed, 1.0,
                        extras={"attribution_coverage": _ratio(len(incidents) - unattributed, len(incidents)),
                                "incidents": len(incidents)}))

    attributed = [f for f in detected if f.deploy_id is not None]
    restored = [(f.restored_at - f.detected_at).total_seconds() / HOUR
                for f in attributed if f.restored_at is not None]
    out.append(make_row(ctx, "dora.recovery_time", wk, median(restored), len(restored),
                        _ratio(len(restored), len(attributed)),
                        extras={"p85": p85(restored), "unrestored": len(attributed) - len(restored)}))

    rework = sum(1 for d in deps
                 if any(_is_revert(p) or _is_hotfix(ctx, p) for p in shipped_by_deploy.get(d.id, [])))
    out.append(make_row(ctx, "dora.rework_rate", wk, _ratio(rework, n_dep), n_dep,
                        cov if n_dep else None, extras={"rework_deploys": rework}))
    return out
