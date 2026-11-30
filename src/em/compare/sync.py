"""Minimised sync of comparison teams into `<data>/compare/<key>/`, read-only.

Only what the compared metrics need is stored: no titles, bodies, comments, names or emails.
People are opaque ids, the real Linear key and branch slugs never reach disk."""

from __future__ import annotations

import hashlib
import hmac
import math
import os
import re
import secrets
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from em.approval import is_approved
from em.compare.config import CompareConfig, CompareTeam, compare_store, load_compare, team_config_path
from em.config import CatalogueParams, RepoConfig, TeamConfig, load_catalogue, load_team
from em.metrics.attribution import is_bot
from em.model import Cycle, Deploy, Issue, IssueEvent, PrReview, PullRequest, Record, State, TeamSettings
from em.pipeline import CURSORS_STATE, KeptStore
from em.sources import SourceError, SyncResult
from em.sources.github import GitHubClient, sync_github
from em.sources.linear import LinearClient, sync_linear

DISABLED_REASON = "Cross-team comparison is off until access and approval are confirmed"
LAST_SUCCESS_STATE = "compare_sync"  # per-source last successful sync of one comparison team (label-free)
TEAM_KEY_QUERY = "query TeamKey($id: String!) { team(id: $id) { key } }"


class CompareDisabled(Exception):
    """Cross-team comparison is off; nothing is synced."""


def resolve_team_key(linear, linear_team_id: str) -> str:
    """Linear team key for a team id (detect_team looks teams up by key)."""
    node = linear.query(TEAM_KEY_QUERY, {"id": linear_team_id}).get("team") or {}
    if not node.get("key"):
        raise SourceError(f"Linear team not found: {linear_team_id}")
    return node["key"]


SECRET_ENV = "EM_COMPARE_SECRET"
SECRET_BYTES = 32


def secret_path() -> Path:
    """The per-install secret lives outside both repos (Ruling C5, revised)."""
    return Path.home() / ".config" / "em" / "compare-secret"


def compare_secret() -> bytes:
    """$EM_COMPARE_SECRET if set, else ~/.config/em/compare-secret, created on first use with 32 random
    bytes and mode 0600. Never logged. Losing it changes every stored id (see docs/compare.md).
    The file is written to a private temp file and linked into place, so it never exists half-written;
    a secret shorter than 32 bytes is refused (an empty HMAC key is as reversible as a plain hash)."""
    env = os.environ.get(SECRET_ENV)
    if env:
        secret = env.encode()
    else:
        path = secret_path()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(secrets.token_bytes(SECRET_BYTES))
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    os.link(tmp, path)  # atomic; fails if another run created it meanwhile
                except FileExistsError:
                    pass
            finally:
                tmp.unlink(missing_ok=True)
        secret = path.read_bytes()
    if len(secret) < SECRET_BYTES:
        raise ValueError(f"comparison secret is shorter than {SECRET_BYTES} bytes; see docs/compare.md")
    return secret


def opaque_login(login: str, secret: bytes | None = None) -> str:
    """People are stored as opaque ids: "gh:" + HMAC-SHA256(secret, casefold(login))[:12] (Ruling C5,
    revised; an unsalted hash of a public member list is reversible). Bots are not people, so they
    stay readable."""
    if is_bot(login):
        return login
    key = compare_secret() if secret is None else secret
    return "gh:" + hmac.new(key, login.casefold().encode(), hashlib.sha256).hexdigest()[:12]


def opaque_linear_user(user_id: str, secret: bytes | None = None) -> str:
    """A Linear user id is stored as "ln:" + HMAC-SHA256(secret, id)[:12] (M4): the raw id could be
    looked up in Linear. The same id always gives the same value, so distinct people stay distinct."""
    key = compare_secret() if secret is None else secret
    return "ln:" + hmac.new(key, user_id.encode(), hashlib.sha256).hexdigest()[:12]


# Fixed error categories: sync output never carries raw error text, which can name a repo (I-7).
ERROR_CATEGORIES = ("auth", "not_found", "rate_limit", "unsupported_attribution", "config", "payload", "other")
_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("unsupported_attribution", ("attribution mode unsupported",)),
    ("config", ("missing token", "team config", "no linear team id", "needs workflow_file")),
    ("rate_limit", ("rate limit", "http 429")),
    ("auth", ("http 401", "http 403", "authentica", "unauthori", "forbidden", "bad credentials")),
    ("not_found", ("http 404", "not found")),
    ("payload", ("payload error", "invalid json", "unexpected body")),
)


def error_category(message: str | None) -> str | None:
    """One of ERROR_CATEGORIES for a raw sync error (None when there is no error)."""
    if message is None:
        return None
    low = message.casefold()
    for category, needles in _CATEGORY_RULES:
        if any(n in low for n in needles):
            return category
    return "other"


WEEKS_PER_MONTH = 4.3


def comparison_backfill_months(window_weeks: int, params: CatalogueParams, cycle_weeks: int | None) -> int:
    """Months of history a comparison team needs: the window plus the longest trailing window a
    compared metric reads before its first week (estimation weeks, or velocity cycles x cycle length)."""
    trailing = max(params.estimation_window_weeks, params.velocity_window * (cycle_weeks or 0))
    return math.ceil((window_weeks + trailing) / WEEKS_PER_MONTH) + 1


def _params(config_dir: Path) -> CatalogueParams:
    path = Path(config_dir) / "metrics.yaml"
    return load_catalogue(path).params if path.exists() else CatalogueParams()


PREFIX_RE = re.compile(r"^[A-Za-z0-9_]+-")
UNSUPPORTED_ATTRIBUTION = ("author", "paths")


def _rewrite_key(key: str, neutral: str) -> str:
    """Any team prefix (the real one, or a foreign one from an issue moved in) becomes the neutral key."""
    return PREFIX_RE.sub(f"{neutral}-", key, count=1)


def _config_labels(team: TeamConfig) -> list[str]:
    """Label names the team config refers to: work types and incidents."""
    return [*team.work_types.labels, *team.incidents.linear_labels, *team.incidents.hotfix_labels]


def compare_keep(team: CompareTeam, hotfix_branch_prefixes: list[str] = (), hotfix_labels: list[str] = (),
                 issue_labels: list[str] = (), secret: bytes | None = None) -> Callable[[Record], Record | None]:
    """What of a comparison record is stored (None drops it).

    Linear key prefixes are rewritten to the neutral key (C4); issue labels are limited to `issue_labels`.
    Hotfix detection keeps working without branch slugs or free-form PR labels: head_ref is reduced
    to the configured hotfix prefix it starts with (C6), labels to the configured hotfix labels.
    `secret` replaces the per-install secret (the demo sandbox uses its own)."""
    shared = set(team.shared_repos)
    kept_prs: set[str] = set()
    allowed = {x.casefold() for x in issue_labels}
    secret = compare_secret() if secret is None else secret
    if len(secret) < SECRET_BYTES:
        raise ValueError(f"comparison secret is shorter than {SECRET_BYTES} bytes; see docs/compare.md")

    def rekey(key: str) -> str:
        return _rewrite_key(key, team.key)

    def person(user_id):
        return opaque_linear_user(user_id, secret) if isinstance(user_id, str) and not user_id.startswith("ln:") else user_id

    def keep(rec: Record) -> Record | None:
        if isinstance(rec, Issue):
            return rec.model_copy(update={
                "key": rekey(rec.key), "title": "", "labels": [x for x in rec.labels if x.casefold() in allowed],
                "pr_urls": [], "project_id": None, "creator_id": None, "assignee_id": person(rec.assignee_id),
                "parent_id": None, "priority": None, "sort_order": None, "project_milestone_id": None, "url": None})
        if isinstance(rec, IssueEvent):
            update: dict = {"actor_id": None}
            if rec.kind == "assignee":
                update |= {"from_value": person(rec.from_value), "to_value": person(rec.to_value)}
            return rec.model_copy(update=update)
        if isinstance(rec, PullRequest):
            if rec.repo in shared and not rec.linear_keys:
                return None  # in a shared repo only Linear-linked PRs are ours
            kept_prs.add(rec.id)
            head = next((p for p in hotfix_branch_prefixes if rec.head_ref.startswith(p)), "")
            wanted = {h.casefold(): h for h in hotfix_labels}
            labels = sorted({wanted[x.casefold()] for x in rec.labels if x.casefold() in wanted})
            return rec.model_copy(update={
                "author": opaque_login(rec.author, secret), "title": "", "body": "", "head_ref": head, "labels": labels,
                "files": [], "linear_keys": [rekey(k) for k in rec.linear_keys]})
        if isinstance(rec, PrReview):
            if rec.pr_id.rsplit("#", 1)[0] in shared and rec.pr_id not in kept_prs:
                return None
            return rec.model_copy(update={"author": opaque_login(rec.author, secret)})
        if isinstance(rec, (Cycle, State, TeamSettings, Deploy)):
            return rec
        return None  # comments, users (names), projects, milestones, label records

    return keep


def _repo_configs(team: TeamConfig, entry: CompareTeam) -> list[RepoConfig]:
    known = {r.name: r for r in team.repos}
    return [known.get(name) or RepoConfig(name=name, deploy_source="deployments") for name in entry.repos]


def _failed(detail: str) -> dict:
    return {"ok": False, "records": {}, "error": error_category(detail), "detail": detail}


def _result(r: SyncResult) -> dict:
    """`error` is a fixed category; `detail` is the raw text, shown only by `compare sync --detail`."""
    return {"ok": r.ok, "records": dict(sorted(r.records.items())), "error": error_category(r.error),
            "detail": r.error}


def _sync_team(entry: CompareTeam, cfg: CompareConfig, data_dir: Path, now: datetime,
               linear: LinearClient | None, github: GitHubClient | None, params: CatalogueParams,
               full_history: bool = False) -> dict:
    store = compare_store(data_dir, entry.key)
    if linear is None or github is None:
        return {s: _failed("missing token") for s, c in (("linear", linear), ("github", github)) if c is None}
    try:
        team = load_team(team_config_path(data_dir, entry.key))
        real = resolve_team_key(linear, entry.linear_team_id) if entry.linear_team_id else None
        if real is None:
            raise SourceError(f"{entry.key} has no Linear team id")
    except (OSError, ValueError, SourceError) as exc:
        msg = str(exc) if isinstance(exc, SourceError) else f"{entry.key} team config: {exc}"
        return {s: _failed(msg) for s in ("linear", "github")}
    bad = [r for r in _repo_configs(team, entry) if r.attribution in UNSUPPORTED_ATTRIBUTION]
    # Runtime copy only: the real key makes extract_linear_keys work and is never written (C4).
    runtime = team.model_copy(update={
        "linear_team_id": entry.linear_team_id, "linear_team_key": real, "repos": _repo_configs(team, entry),
        "backfill_months": comparison_backfill_months(cfg.window_weeks, params, team.cycles.length_weeks)})
    keep = compare_keep(entry, team.incidents.hotfix_branch_prefixes, team.incidents.hotfix_labels,
                        _config_labels(team))
    target = KeptStore(store, keep)
    stored = {} if full_history else dict(store.read_state(CURSORS_STATE))  # full history: refetch all
    cursors = {(f"linear:{real}" if k == f"linear:{entry.key}" else k): v for k, v in stored.items()}

    def persist() -> None:  # cursor keys carry the neutral key, never the real one
        store.write_state(CURSORS_STATE, {(f"linear:{entry.key}" if k == f"linear:{real}" else k): v
                                          for k, v in cursors.items()})

    lres = sync_linear(linear, target, runtime, cursors, now, full_history=full_history)  # type: ignore[arg-type]
    if lres.ok and lres.cursor:
        cursors[f"linear:{real}"] = lres.cursor
    if bad:  # no people or file lists are stored, so these modes can't attribute anything
        names = ", ".join(f"{r.name} ({r.attribution})" for r in bad)
        gres = SyncResult("github", False, error=f"attribution mode unsupported for comparison teams: {names}")
    else:
        # Only this team's real key: the store and cursors are its own, and any other key would be
        # rewritten to the neutral prefix by compare_keep and read as a link to this team.
        def save(fresh: dict[str, str]) -> None:  # a repo's cursor, once its PRs are fully stored
            cursors.update(fresh)
            persist()

        gres = sync_github(github, target, runtime, cursors, now, linear_keys=[real], save=save,  # type: ignore[arg-type]
                           full_history=full_history)
        cursors.update(gres.cursors)  # only cursors of fully stored data, even when it failed
    persist()
    last = dict(store.read_state(LAST_SUCCESS_STATE))
    last.update({r.source: now.isoformat() for r in (lres, gres) if r.ok})
    store.write_state(LAST_SUCCESS_STATE, last)
    return {"linear": _result(lres), "github": _result(gres)}


def compare_sync(config_dir: Path, data_dir: Path, now: datetime, linear: LinearClient | None,
                 github: GitHubClient | None, full_history: bool = False) -> dict[str, dict]:
    """Sync each comparison team into its own store. Per-team results by neutral key: `error` is a
    fixed category, `detail` the raw text (it can name a repo). `full_history` ignores the stored
    cursors and refetches the whole backfill window, rewriting every record (after a label change or
    a lost secret). Raises CompareDisabled when comparison is off, before anything is read or written."""
    cfg = load_compare(config_dir, data_dir)
    if not is_approved(cfg):
        raise CompareDisabled(DISABLED_REASON)
    params = _params(Path(config_dir))
    return {t.key: _sync_team(t, cfg, Path(data_dir), now, linear, github, params, full_history)
            for t in cfg.teams}
