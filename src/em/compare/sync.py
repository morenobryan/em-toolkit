"""Minimised sync of comparison teams into `<data>/compare/<key>/`, read-only.

Only what the compared metrics need is stored: no titles, bodies, comments, names or emails.
People are opaque ids, the real Linear key and branch slugs never reach disk."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from em.compare.config import CompareConfig, CompareTeam, compare_store, load_compare, team_config_path
from em.config import RepoConfig, TeamConfig, load_team
from em.metrics.attribution import is_bot
from em.model import Cycle, Deploy, Issue, IssueEvent, PrReview, PullRequest, Record, State, TeamSettings
from em.pipeline import CURSORS_STATE, _KeptStore
from em.sources import SourceError, SyncResult
from em.sources.github import GitHubClient, sync_github
from em.sources.linear import LinearClient, sync_linear

DISABLED_REASON = "Cross-team comparison is off until access and approval are confirmed"
TEAM_KEY_QUERY = "query TeamKey($id: String!) { team(id: $id) { key } }"


class CompareDisabled(Exception):
    """Cross-team comparison is off; nothing is synced."""


def resolve_team_key(linear, linear_team_id: str) -> str:
    """Linear team key for a team id (detect_team looks teams up by key)."""
    node = linear.query(TEAM_KEY_QUERY, {"id": linear_team_id}).get("team") or {}
    if not node.get("key"):
        raise SourceError(f"Linear team not found: {linear_team_id}")
    return node["key"]


def opaque_login(login: str) -> str:
    """People are stored as opaque ids (Ruling C5). Bots are not people, so they stay readable."""
    if is_bot(login):
        return login
    return "gh:" + hashlib.sha256(login.casefold().encode()).hexdigest()[:12]


PREFIX_RE = re.compile(r"^[A-Za-z0-9_]+-")
UNSUPPORTED_ATTRIBUTION = ("author", "paths")


def _rewrite_key(key: str, neutral: str) -> str:
    """Any team prefix (the real one, or a foreign one from an issue moved in) becomes the neutral key."""
    return PREFIX_RE.sub(f"{neutral}-", key, count=1)


def _config_labels(team: TeamConfig) -> list[str]:
    """Label names the team config refers to: work types and incidents."""
    return [*team.work_types.labels, *team.incidents.linear_labels, *team.incidents.hotfix_labels]


def compare_keep(team: CompareTeam, hotfix_branch_prefixes: list[str] = (), hotfix_labels: list[str] = (),
                 issue_labels: list[str] = ()) -> Callable[[Record], Record | None]:
    """What of a comparison record is stored (None drops it).

    Linear key prefixes are rewritten to the neutral key (C4); issue labels are limited to `issue_labels`.
    Hotfix detection keeps working without branch slugs or free-form PR labels: head_ref is reduced
    to the configured hotfix prefix it starts with (C6), labels to the configured hotfix labels."""
    shared = set(team.shared_repos)
    kept_prs: set[str] = set()
    allowed = {x.casefold() for x in issue_labels}

    def rekey(key: str) -> str:
        return _rewrite_key(key, team.key)

    def keep(rec: Record) -> Record | None:
        if isinstance(rec, Issue):
            return rec.model_copy(update={
                "key": rekey(rec.key), "title": "", "labels": [x for x in rec.labels if x.casefold() in allowed],
                 "pr_urls": [], "project_id": None, "creator_id": None,
                "parent_id": None, "priority": None, "sort_order": None, "project_milestone_id": None})
        if isinstance(rec, IssueEvent):
            return rec.model_copy(update={"actor_id": None})
        if isinstance(rec, PullRequest):
            if rec.repo in shared and not rec.linear_keys:
                return None  # in a shared repo only Linear-linked PRs are ours
            kept_prs.add(rec.id)
            head = next((p for p in hotfix_branch_prefixes if rec.head_ref.startswith(p)), "")
            wanted = {h.casefold(): h for h in hotfix_labels}
            labels = sorted({wanted[x.casefold()] for x in rec.labels if x.casefold() in wanted})
            return rec.model_copy(update={
                "author": opaque_login(rec.author), "title": "", "body": "", "head_ref": head, "labels": labels,
                "files": [], "linear_keys": [rekey(k) for k in rec.linear_keys]})
        if isinstance(rec, PrReview):
            if rec.pr_id.rsplit("#", 1)[0] in shared and rec.pr_id not in kept_prs:
                return None
            return rec.model_copy(update={"author": opaque_login(rec.author)})
        if isinstance(rec, (Cycle, State, TeamSettings, Deploy)):
            return rec
        return None  # comments, users (names), projects, milestones, label records

    return keep


def _repo_configs(team: TeamConfig, entry: CompareTeam) -> list[RepoConfig]:
    known = {r.name: r for r in team.repos}
    return [known.get(name) or RepoConfig(name=name, deploy_source="deployments") for name in entry.repos]


def _result(r: SyncResult) -> dict:
    return {"ok": r.ok, "records": dict(sorted(r.records.items())), "error": r.error}


def _sync_team(entry: CompareTeam, cfg: CompareConfig, data_dir: Path, now: datetime,
               linear: LinearClient | None, github: GitHubClient | None) -> dict:
    store = compare_store(data_dir, entry.key)
    if linear is None or github is None:
        return {s: {"ok": False, "records": {}, "error": "missing token"}
                for s, c in (("linear", linear), ("github", github)) if c is None}
    try:
        team = load_team(team_config_path(data_dir, entry.key))
        real = resolve_team_key(linear, entry.linear_team_id) if entry.linear_team_id else None
        if real is None:
            raise SourceError(f"{entry.key} has no Linear team id")
    except (OSError, ValueError, SourceError) as exc:
        msg = str(exc) if isinstance(exc, SourceError) else f"{entry.key} team config: {exc}"
        return {s: {"ok": False, "records": {}, "error": msg} for s in ("linear", "github")}
    bad = [r for r in _repo_configs(team, entry) if r.attribution in UNSUPPORTED_ATTRIBUTION]
    # Runtime copy only: the real key makes extract_linear_keys work and is never written (C4).
    runtime = team.model_copy(update={
        "linear_team_id": entry.linear_team_id, "linear_team_key": real, "repos": _repo_configs(team, entry),
        "backfill_months": cfg.window_weeks // 4 + 2})
    keep = compare_keep(entry, team.incidents.hotfix_branch_prefixes, team.incidents.hotfix_labels,
                        _config_labels(team))
    target = _KeptStore(store, keep)
    stored = dict(store.read_state(CURSORS_STATE))
    cursors = {(f"linear:{real}" if k == f"linear:{entry.key}" else k): v for k, v in stored.items()}

    def persist() -> None:  # cursor keys carry the neutral key, never the real one
        store.write_state(CURSORS_STATE, {(f"linear:{entry.key}" if k == f"linear:{real}" else k): v
                                          for k, v in cursors.items()})

    lres = sync_linear(linear, target, runtime, cursors, now)  # type: ignore[arg-type]
    if lres.ok and lres.cursor:
        cursors[f"linear:{real}"] = lres.cursor
    if bad:  # no people or file lists are stored, so these modes can't attribute anything
        names = ", ".join(f"{r.name} ({r.attribution})" for r in bad)
        gres = SyncResult("github", False, error=f"attribution mode unsupported for comparison teams: {names}")
    else:
        gres = sync_github(github, target, runtime, cursors, now)  # type: ignore[arg-type]
        if gres.ok:
            cursors.update(gres.cursors)
    persist()
    return {"linear": _result(lres), "github": _result(gres)}


def compare_sync(config_dir: Path, data_dir: Path, now: datetime, linear: LinearClient | None,
                 github: GitHubClient | None) -> dict[str, dict]:
    """Sync each comparison team into its own store. Per-team results by neutral key.
    Raises CompareDisabled when comparison is off, before anything is read or written."""
    cfg = load_compare(config_dir, data_dir)
    if not (cfg.enabled and cfg.approved_on and (cfg.approval_note or "").strip()):
        raise CompareDisabled(DISABLED_REASON)
    return {t.key: _sync_team(t, cfg, Path(data_dir), now, linear, github) for t in cfg.teams}
