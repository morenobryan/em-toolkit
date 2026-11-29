"""GitHub REST client, normalization and incremental sync.

Known limitations: the compare API truncates at 250 commits, so a deploy that
spans more than 250 commits has an incomplete `commit_shas`; a deploy whose compare
404s/422s is stored with `commits_unknown=True` and lowers DORA coverage.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

import httpx

from em.config import RepoConfig, TeamConfig
from em.model import Deploy, PrReview, PullRequest
from em.sources import SourceError, SyncResult, backfill_since, iso
from em.sources.linking import extract_linear_keys, parse_revert
from em.store.jsonl import JsonlStore

SERVER_BACKOFF = (1, 2, 4)
MAX_RATE_WAITS = 3


class GitHubHTTPError(SourceError):
    """A non-retryable GitHub HTTP error; `status` is the response code."""

    def __init__(self, msg: str, status: int):
        super().__init__(msg)
        self.status = status


class GitHubClient:
    def __init__(
        self,
        token: str,
        http: httpx.Client | None = None,
        base_url: str = "https://api.github.com",
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
    ):
        self.token = token
        self.http = http or httpx.Client(timeout=30)
        self.base_url = base_url.rstrip("/")
        self.sleep = sleep
        self.now = now

    def _request(self, url: str, params: dict | None) -> httpx.Response:
        rate_waits = 0
        server_tries = 0
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        while True:
            try:
                resp = self.http.get(url, params=params, headers=headers)
            except httpx.HTTPError as e:
                raise SourceError(f"GitHub request failed: {e}") from e
            code = resp.status_code
            if code < 400:
                return resp
            if code in (403, 429) and (
                resp.headers.get("X-RateLimit-Remaining") == "0" or "Retry-After" in resp.headers
            ):
                if rate_waits >= MAX_RATE_WAITS:
                    raise SourceError("GitHub rate limit: retries exhausted")
                rate_waits += 1
                if "Retry-After" in resp.headers:
                    wait = float(resp.headers["Retry-After"])
                else:
                    wait = float(resp.headers.get("X-RateLimit-Reset", 0)) - self.now() + 1
                self.sleep(max(wait, 0.0))
                continue
            if code >= 500:
                if server_tries >= len(SERVER_BACKOFF):
                    raise SourceError(f"GitHub HTTP {code}: retries exhausted")
                self.sleep(SERVER_BACKOFF[server_tries])
                server_tries += 1
                continue
            raise GitHubHTTPError(f"GitHub HTTP {code} for {resp.request.url.path}", code)

    def _json(self, resp: httpx.Response) -> Any:
        try:
            return resp.json()
        except ValueError as e:
            raise SourceError("GitHub returned invalid JSON") from e

    def get(self, path: str, params: dict | None = None) -> Any:
        return self._json(self._request(self.base_url + path, params))

    def paginate(self, path: str, params: dict | None = None) -> Iterator[dict]:
        url: str | None = self.base_url + path
        while url:
            resp = self._request(url, params)
            body = self._json(resp)
            if isinstance(body, dict):  # wrapped lists, e.g. {"workflow_runs": [...]}
                body = next((v for v in body.values() if isinstance(v, list)), [])
            yield from body
            url = resp.links.get("next", {}).get("url")
            params = None  # the next link already carries the query

    def search_issues(self, q: str) -> tuple[list[dict], bool]:
        """All pages of `GET /search/issues?q=...`; returns (items, complete). `complete` is False when
        any page reported `incomplete_results` (the search timed out and the items may be partial)."""
        url: str | None = self.base_url + "/search/issues"
        params: dict | None = {"q": q, "per_page": 100}
        items: list[dict] = []
        complete = True
        while url:
            resp = self._request(url, params)
            body = self._json(resp)
            if not isinstance(body, dict):
                raise SourceError("GitHub search returned an unexpected body")
            items += body.get("items") or []
            complete = complete and not body.get("incomplete_results", False)
            url = resp.links.get("next", {}).get("url")
            params = None
        return items, complete


def parse_ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _fetch_prs(client: GitHubClient, repo: str, keys: list[str], cursor: str | None, since: str):
    prs: list[PullRequest] = []
    reviews: list[PrReview] = []
    floor = cursor or since
    for p in client.paginate(
        f"/repos/{repo}/pulls",
        {"state": "all", "sort": "updated", "direction": "desc", "per_page": 100},
    ):
        updated = p["updated_at"]
        if (cursor and updated <= cursor) or updated < floor:
            break
        n = p["number"]
        pr_id = f"{repo}#{n}"
        files = list(client.paginate(f"/repos/{repo}/pulls/{n}/files", {"per_page": 100}))
        commits = list(client.paginate(f"/repos/{repo}/pulls/{n}/commits", {"per_page": 100}))
        revs = list(client.paginate(f"/repos/{repo}/pulls/{n}/reviews", {"per_page": 100}))
        dates = [parse_ts(c["commit"]["author"]["date"]) for c in commits if (c.get("commit") or {}).get("author")]
        title, body = p["title"], p.get("body") or ""
        head_ref = p["head"]["ref"]
        shas, rpr = parse_revert(title, body)
        prs.append(PullRequest(
            id=pr_id, repo=repo, number=n, author=(p.get("user") or {}).get("login") or "unknown",
            title=title, body=body, head_ref=head_ref,
            labels=[l["name"] for l in p.get("labels") or []],
            created_at=parse_ts(p["created_at"]), merged_at=parse_ts(p.get("merged_at")),
            merge_commit_sha=p.get("merge_commit_sha") if p.get("merged_at") else None,
            first_commit_at=min(dates) if dates else None,
            additions=sum(f.get("additions", 0) for f in files),
            deletions=sum(f.get("deletions", 0) for f in files),
            linear_keys=extract_linear_keys(f"{head_ref}\n{title}\n{body}", keys),
            reverts_shas=shas, reverts_pr=rpr, updated_at=parse_ts(updated),
            files=[f["filename"] for f in files],
        ))
        for r in revs:
            if not r.get("submitted_at"):  # pending review
                continue
            reviews.append(PrReview(
                id=f"{pr_id}:rev-{r['id']}", pr_id=pr_id,
                author=(r.get("user") or {}).get("login") or "unknown",
                state=r["state"], submitted_at=parse_ts(r["submitted_at"]),
            ))
    return prs, reviews


def _raw_deploys(client: GitHubClient, rc: RepoConfig, since: str,
                 known: frozenset[str] = frozenset()) -> list[tuple[str, str, str, str]]:
    """(id, sha, at_iso, source) of successful deploys, unordered. Ids in `known` (already
    stored) are skipped without any follow-up request."""
    repo = rc.name
    out: list[tuple[str, str, str, str]] = []
    if rc.deploy_source == "deployments":
        for d in client.paginate(f"/repos/{repo}/deployments",
                                 {"environment": rc.environment, "per_page": 100}):
            if d["created_at"] < since or f"{repo}:dep-{d['id']}" in known:
                continue
            statuses = client.get(f"/repos/{repo}/deployments/{d['id']}/statuses", {"per_page": 100})
            # A later deployment turns older ones "inactive", so a deploy counts
            # as successful if it ever reached "success"; use the earliest such time.
            ok = sorted(s["created_at"] for s in statuses if s["state"] == "success")
            if ok:
                out.append((f"{repo}:dep-{d['id']}", d["sha"], ok[0], "deployments"))
    elif rc.deploy_source == "workflow":
        if not rc.workflow_file:
            raise SourceError(f"{repo}: deploy_source workflow needs workflow_file")
        branch = client.get(f"/repos/{repo}")["default_branch"]
        workflow = PurePosixPath(rc.workflow_file).name  # a full path (older `em detect`) is a 404
        for run in client.paginate(f"/repos/{repo}/actions/workflows/{workflow}/runs",
                                   {"status": "success", "branch": branch, "per_page": 100}):
            # updated_at moves on re-runs; the start time is stable
            at = run.get("run_started_at") or run["created_at"]
            if at >= since and f"{repo}:run-{run['id']}" not in known:
                out.append((f"{repo}:run-{run['id']}", run["head_sha"], at, "workflow"))
    else:
        for rel in client.paginate(f"/repos/{repo}/releases", {"per_page": 100}):
            if rel.get("draft") or rel.get("prerelease") or not rel.get("published_at"):
                continue
            if rel["published_at"] < since or f"{repo}:rel-{rel['id']}" in known:
                continue
            sha = client.get(f"/repos/{repo}/commits/{rel['tag_name']}")["sha"]
            out.append((f"{repo}:rel-{rel['id']}", sha, rel["published_at"], "releases"))
    return out


COMPARE_UNKNOWN = (404, 422)  # sha gone (e.g. force-push) / no common ancestor


def _fetch_deploys(client: GitHubClient, rc: RepoConfig, since: str, stored: list[Deploy]) -> list[Deploy]:
    """Deploys newer than the repo's last stored deploy (the per-repo deploy cursor).

    Stored deploys are never refetched or rewritten, so a deploy keeps its commit list
    after it leaves the backfill window. Each new deploy is compared against the previous
    deploy (stored or new); only a repo's very first deploy is a baseline. A compare that
    404s/422s stores the deploy with `commits_unknown=True`; it is never retried."""
    env = rc.environment or "production"
    last = max(stored, key=lambda d: (d.at, d.id), default=None)
    raw = sorted(((id_, sha, parse_ts(at), src) for id_, sha, at, src
                  in _raw_deploys(client, rc, since, frozenset(d.id for d in stored))),
                 key=lambda t: (t[2], t[0]))
    if last is not None:  # an unseen deploy older than the cursor cannot join the stored chain
        raw = [t for t in raw if (t[2], t[0]) > (last.at, last.id)]
    deploys: list[Deploy] = []
    prev_sha: str | None = last.sha if last else None
    for id_, sha, at, source in raw:
        unknown = False
        if prev_sha is None:
            shas, baseline = [], True
        else:
            baseline = False
            try:
                cmp = client.get(f"/repos/{rc.name}/compare/{prev_sha}...{sha}")
                shas = [c["sha"] for c in cmp.get("commits", [])]
            except GitHubHTTPError as e:
                if e.status not in COMPARE_UNKNOWN:
                    raise
                shas, unknown = [], True
        deploys.append(Deploy(id=id_, repo=rc.name, sha=sha, at=at, environment=env,
                              source=source, status="success", commit_shas=shas, baseline=baseline,
                              commits_unknown=unknown))
        prev_sha = sha
    return deploys


def sync_github(client: GitHubClient, store: JsonlStore, team: TeamConfig, cursors: dict, now: datetime,
                linear_keys: list[str] | None = None) -> SyncResult:
    """Sync the team's repos. `linear_keys` are the Linear team keys extracted from each PR
    (default: the team's own). A repo's PR cursor is shared by every team that lists the repo,
    so the pipeline passes every configured team's key: the first team's pass is the only
    one that sees a PR."""
    keys = linear_keys if linear_keys is not None else [team.linear_team_key]
    since = backfill_since(now, team.backfill_months)
    old = {f"github:{rc.name}": cursors[f"github:{rc.name}"] for rc in team.repos if f"github:{rc.name}" in cursors}
    prs: list[PullRequest] = []
    reviews: list[PrReview] = []
    deploys: list[Deploy] = []
    new: dict[str, str] = {}
    stored = store.load(Deploy)
    try:
        for rc in team.repos:
            key = f"github:{rc.name}"
            cur = cursors.get(key)
            r_prs, r_revs = _fetch_prs(client, rc.name, keys, cur, since)
            prs += r_prs
            reviews += r_revs
            deploys += _fetch_deploys(client, rc, since, [d for d in stored if d.repo == rc.name])
            seen = max((p.updated_at for p in r_prs), default=None)
            if seen is not None:
                new[key] = iso(seen)
            elif cur:
                new[key] = cur
    except (SourceError, KeyError, TypeError, ValueError) as e:
        msg = str(e) if isinstance(e, SourceError) else f"GitHub payload error: {e!r}"
        return SyncResult("github", False, {}, None, msg, old)

    store.upsert([*prs, *reviews, *deploys])
    return SyncResult(
        "github", True,
        {"pull_requests": len(prs), "pr_reviews": len(reviews), "deploys": len(deploys)},
        max(new.values(), default=None), None, new,
    )
