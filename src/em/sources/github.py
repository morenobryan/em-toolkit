"""GitHub REST client, normalization and incremental sync.

Known limitation: the compare API truncates at 250 commits, so a deploy that
spans more than 250 commits has an incomplete `commit_shas`.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import httpx

from em.config import RepoConfig, TeamConfig
from em.model import Deploy, PrReview, PullRequest
from em.sources import SourceError, SyncResult, backfill_since, iso
from em.sources.linking import extract_linear_keys, parse_revert
from em.store.jsonl import JsonlStore

SERVER_BACKOFF = (1, 2, 4)
MAX_RATE_WAITS = 3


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
            raise SourceError(f"GitHub HTTP {code} for {resp.request.url.path}")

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


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _fetch_prs(client: GitHubClient, repo: str, team: TeamConfig, cursor: str | None, since: str):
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
        dates = [_ts(c["commit"]["author"]["date"]) for c in commits if (c.get("commit") or {}).get("author")]
        title, body = p["title"], p.get("body") or ""
        head_ref = p["head"]["ref"]
        shas, rpr = parse_revert(title, body)
        prs.append(PullRequest(
            id=pr_id, repo=repo, number=n, author=(p.get("user") or {}).get("login") or "unknown",
            title=title, body=body, head_ref=head_ref,
            labels=[l["name"] for l in p.get("labels") or []],
            created_at=_ts(p["created_at"]), merged_at=_ts(p.get("merged_at")),
            merge_commit_sha=p.get("merge_commit_sha") if p.get("merged_at") else None,
            first_commit_at=min(dates) if dates else None,
            additions=sum(f.get("additions", 0) for f in files),
            deletions=sum(f.get("deletions", 0) for f in files),
            linear_keys=extract_linear_keys(f"{head_ref}\n{title}\n{body}", [team.linear_team_key]),
            reverts_shas=shas, reverts_pr=rpr, updated_at=_ts(updated),
            files=[f["filename"] for f in files],
        ))
        for r in revs:
            if not r.get("submitted_at"):  # pending review
                continue
            reviews.append(PrReview(
                id=f"{pr_id}:rev-{r['id']}", pr_id=pr_id,
                author=(r.get("user") or {}).get("login") or "unknown",
                state=r["state"], submitted_at=_ts(r["submitted_at"]),
            ))
    return prs, reviews


def _raw_deploys(client: GitHubClient, rc: RepoConfig, since: str) -> list[tuple[str, str, str, str]]:
    """(id, sha, at_iso, source) of successful deploys, unordered."""
    repo = rc.name
    out: list[tuple[str, str, str, str]] = []
    if rc.deploy_source == "deployments":
        for d in client.paginate(f"/repos/{repo}/deployments",
                                 {"environment": rc.environment, "per_page": 100}):
            if d["created_at"] < since:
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
        for run in client.paginate(f"/repos/{repo}/actions/workflows/{rc.workflow_file}/runs",
                                   {"status": "success", "branch": branch, "per_page": 100}):
            at = run["updated_at"]
            if at >= since:
                out.append((f"{repo}:run-{run['id']}", run["head_sha"], at, "workflow"))
    else:
        for rel in client.paginate(f"/repos/{repo}/releases", {"per_page": 100}):
            if rel.get("draft") or rel.get("prerelease") or not rel.get("published_at"):
                continue
            if rel["published_at"] < since:
                continue
            sha = client.get(f"/repos/{repo}/commits/{rel['tag_name']}")["sha"]
            out.append((f"{repo}:rel-{rel['id']}", sha, rel["published_at"], "releases"))
    return out


def _fetch_deploys(client: GitHubClient, rc: RepoConfig, since: str) -> list[Deploy]:
    env = rc.environment or "production"
    raw = sorted(_raw_deploys(client, rc, since), key=lambda t: (t[2], t[0]))
    deploys: list[Deploy] = []
    prev_sha: str | None = None
    for id_, sha, at, source in raw:
        if prev_sha is None:
            shas, baseline = [], True
        else:
            cmp = client.get(f"/repos/{rc.name}/compare/{prev_sha}...{sha}")
            shas, baseline = [c["sha"] for c in cmp.get("commits", [])], False
        deploys.append(Deploy(id=id_, repo=rc.name, sha=sha, at=_ts(at), environment=env,
                              source=source, status="success", commit_shas=shas, baseline=baseline))
        prev_sha = sha
    return deploys


def sync_github(client: GitHubClient, store: JsonlStore, team: TeamConfig, cursors: dict, now: datetime) -> SyncResult:
    since = backfill_since(now, team.backfill_months)
    old = {f"github:{rc.name}": cursors[f"github:{rc.name}"] for rc in team.repos if f"github:{rc.name}" in cursors}
    prs: list[PullRequest] = []
    reviews: list[PrReview] = []
    deploys: list[Deploy] = []
    new: dict[str, str] = {}
    try:
        for rc in team.repos:
            key = f"github:{rc.name}"
            cur = cursors.get(key)
            r_prs, r_revs = _fetch_prs(client, rc.name, team, cur, since)
            prs += r_prs
            reviews += r_revs
            deploys += _fetch_deploys(client, rc, since)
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
