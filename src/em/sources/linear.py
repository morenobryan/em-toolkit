"""Linear GraphQL client, normalization and incremental sync."""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone

import httpx

from em.config import TeamConfig
from em.model import (
    Cycle, Issue, IssueComment, IssueEvent, Label, LinearUser, Project, ProjectMilestone, Relation, State, TeamSettings,
)
from em.sources import SourceError, SyncResult, backfill_since
from em.store.jsonl import JsonlStore

BACKOFF = (1, 2, 4, 8, 16)

# Linear refuses a query over 10,000 complexity points: a connection multiplies its nodes' cost by
# its size, and an unsized one counts as 50 (I5). So every connection is sized and a page holds
# ISSUE_PAGE issues: about 25 x 335 points. Relations and attachments beyond RELATION_PAGE are not
# read; history beyond its inline page is fetched issue by issue (HISTORY_QUERY). Comments use
# last: 50 so a long thread keeps its newest comments; otherwise the assignee would look quiet.
ISSUE_PAGE = 25
INLINE_HISTORY = 25
RELATION_PAGE = 25
# Archived issues are included and flagged (I3): an issue archived or trashed in Linear is dropped
# by compute instead of counting as work in progress forever.
ISSUE_NODE = """
    nodes {
      id identifier title url estimate priority sortOrder projectMilestone { id } createdAt startedAt completedAt canceledAt updatedAt
      archivedAt trashed
      team { id } project { id } cycle { id } assignee { id } creator { id } parent { id } state { id }
      labels(first: 50) { nodes { name } }
      comments(last: 50) { nodes { id createdAt user { id } } }
      relations(first: %(relations)d) { nodes { type relatedIssue { id } } }
      attachments(first: %(relations)d) { nodes { url sourceType } }
      history(first: %(inline_history)d) { nodes { %(history)s } pageInfo { hasNextPage endCursor } }
    }
    pageInfo { hasNextPage endCursor }"""
ISSUES_QUERY = """
query Issues($teamId: ID!, $since: DateTimeOrDuration!, $cursor: String) {
  issues(filter: {team: {id: {eq: $teamId}}, updatedAt: {gt: $since}}, first: %(page)d, after: $cursor, orderBy: updatedAt,
         includeArchived: true) {%(node)s
  }
}
"""
# Stored open issues are rechecked by id each sync (I3): one moved to another team, or deleted,
# no longer matches the team query.
ISSUES_BY_ID_QUERY = """
query IssuesById($ids: [ID!], $cursor: String) {
  issues(filter: {id: {in: $ids}}, first: %(page)d, after: $cursor, includeArchived: true) {%(node)s
  }
}
"""

# The recheck first asks only what decides whether an open issue changed: its team, whether it is
# archived or trashed, and its updatedAt. Only a changed one is read in full (ISSUES_BY_ID_QUERY).
SLIM_PAGE = 100
ISSUES_BY_ID_SLIM_QUERY = """
query IssuesByIdSlim($ids: [ID!], $cursor: String) {
  issues(filter: {id: {in: $ids}}, first: %(page)d, after: $cursor, includeArchived: true) {
    nodes { id team { id } archivedAt trashed updatedAt }
    pageInfo { hasNextPage endCursor }
  }
}
""" % {"page": SLIM_PAGE}

HISTORY_FIELDS = ("id createdAt fromStateId toStateId fromEstimate toEstimate fromCycleId toCycleId "
                  "fromAssigneeId toAssigneeId fromProjectId toProjectId actor { id }")
ISSUE_NODE = ISSUE_NODE % {"history": HISTORY_FIELDS, "relations": RELATION_PAGE, "inline_history": INLINE_HISTORY}
ISSUES_QUERY = ISSUES_QUERY % {"page": ISSUE_PAGE, "node": ISSUE_NODE}
ISSUES_BY_ID_QUERY = ISSUES_BY_ID_QUERY % {"page": ISSUE_PAGE, "node": ISSUE_NODE}

HISTORY_QUERY = """
query History($id: String!, $cursor: String) {
  issue(id: $id) {
    history(first: 100, after: $cursor) { nodes { %s } pageInfo { hasNextPage endCursor } }
  }
}
""" % HISTORY_FIELDS

PAGE = 250
# Projects carry up to MILESTONE_PAGE milestones each, so they are paged smaller: the team query
# stays near 5,000 complexity points (Linear refuses over 10,000). Milestones beyond
# MILESTONE_PAGE on one project are not read.
PROJECT_PAGE = 50
MILESTONE_PAGE = 50
RESUME_STATE = "linear-resume"  # state file linear-resume_<team key>.json (no colon: Windows)
RESUME_MAX_AGE = timedelta(hours=24)  # an older resume point starts the walk over


def _rejected(e: SourceError) -> bool:
    """Linear refused the request itself (e.g. a stale page cursor), as opposed to a transient failure."""
    return str(e).startswith(("Linear GraphQL error", "Linear HTTP 400"))
# Team sub-connections and their node fields; each is paginated (final finding 4).
TEAM_CONNECTIONS = {
    "states": "id name type",
    "labels": "id name",
    "members": "id name email",
    "cycles": "id number startsAt endsAt",
    "projects": "id name url state targetDate startDate lead { id } "
                f"projectMilestones(first: {MILESTONE_PAGE}) {{ nodes {{ id name targetDate sortOrder }} }}",
}


def connection_size(name: str) -> int:
    """Page size of a team sub-connection."""
    return PROJECT_PAGE if name == "projects" else PAGE

SETTINGS_QUERY = """
query Settings($teamId: String!) {
  team(id: $teamId) {
    id issueEstimationType cyclesEnabled cycleDuration
%s
  }
}
""" % "\n".join(f"    {name}(first: {connection_size(name)}) {{ nodes {{ {fields} }} pageInfo {{ hasNextPage endCursor }} }}"
                for name, fields in TEAM_CONNECTIONS.items())

TEAM_CONNECTION_QUERY = """
query TeamConnection($teamId: String!, $cursor: String) {
  team(id: $teamId) {
    %s(first: %d, after: $cursor) { nodes { %s } pageInfo { hasNextPage endCursor } }
  }
}
"""


class LinearClient:
    def __init__(
        self,
        api_key: str,
        http: httpx.Client | None = None,
        url: str = "https://api.linear.app/graphql",
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.api_key = api_key
        self.http = http or httpx.Client(timeout=30)
        self.url = url
        self.sleep = sleep

    def query(self, q: str, variables: dict) -> dict:
        """POST one query. A rate limit, a 5xx or a dropped connection is retried with BACKOFF (M6);
        anything else raises at once."""
        for attempt in range(len(BACKOFF) + 1):
            try:
                resp = self.http.post(
                    self.url,
                    json={"query": q, "variables": variables},
                    headers={"Authorization": self.api_key},
                )
            except httpx.TransportError as e:
                err = SourceError(f"Linear request failed: {e}")
            except httpx.HTTPError as e:
                raise SourceError(f"Linear request failed: {e}") from e
            else:
                err = self._error(resp)
                if err is None:
                    return resp.json().get("data") or {}
            if attempt == len(BACKOFF):
                raise err
            self.sleep(BACKOFF[attempt])
        raise AssertionError("unreachable")

    @staticmethod
    def _error(resp: httpx.Response) -> SourceError | None:
        """None for a usable response; the retryable error for a rate limit or a 5xx; otherwise
        raises the final error."""
        if resp.status_code == 429:
            return SourceError("Linear rate limit: retries exhausted")
        try:
            body = resp.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            if resp.status_code >= 500:
                return SourceError(f"Linear HTTP {resp.status_code}")
            if resp.status_code >= 400:
                raise SourceError(f"Linear HTTP {resp.status_code}")
            raise SourceError("Linear returned invalid JSON")
        errors = body.get("errors") or []
        # Linear may report throttling as HTTP 400 with a RATELIMITED code.
        if any((e.get("extensions") or {}).get("code") == "RATELIMITED" for e in errors):
            return SourceError("Linear rate limit: retries exhausted")
        if resp.status_code >= 500:
            return SourceError(f"Linear HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise SourceError(f"Linear HTTP {resp.status_code}")
        if errors:
            raise SourceError(f"Linear GraphQL error: {errors[0].get('message', errors[0])}")
        return None


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _id(node: dict | None) -> str | None:
    return node["id"] if node else None


def _cycles_and_projects(team: dict) -> tuple[list[Cycle], list[Project], list[ProjectMilestone]]:
    cycles = [
        Cycle(id=c["id"], team_id=team["id"], number=c["number"],
              starts_at=_ts(c["startsAt"]), ends_at=_ts(c["endsAt"]))
        for c in team["cycles"]["nodes"]
    ]
    projects = [
        Project(id=p["id"], name=p["name"], status=p["state"],
                target_date=date.fromisoformat(p["targetDate"]) if p.get("targetDate") else None,
                start_date=date.fromisoformat(p["startDate"]) if p.get("startDate") else None,
                lead_id=_id(p.get("lead")), url=p.get("url"))
        for p in team["projects"]["nodes"]
    ]
    milestones = [
        ProjectMilestone(id=ms["id"], project_id=p["id"], name=ms["name"],
                         target_date=date.fromisoformat(ms["targetDate"]) if ms.get("targetDate") else None,
                         sort_order=ms.get("sortOrder"))
        for p in team["projects"]["nodes"]
        for ms in ((p.get("projectMilestones") or {}).get("nodes") or [])
    ]
    return cycles, projects, milestones


def parse_settings(team: dict):
    ts = TeamSettings(
        id=team["id"],
        estimation_type=team["issueEstimationType"],
        cycles_enabled=bool(team["cyclesEnabled"]),
        cycle_duration_weeks=int(team["cycleDuration"]) if team.get("cycleDuration") else None,
    )
    states = [State(id=s["id"], team_id=team["id"], name=s["name"], type=s["type"]) for s in team["states"]["nodes"]]
    labels = [Label(id=l["id"], name=l["name"], team_id=team["id"]) for l in team["labels"]["nodes"]]
    users = [LinearUser(id=u["id"], name=u["name"], email=u.get("email")) for u in team["members"]["nodes"]]
    return ts, states, labels, users


def _next_cursor(conn: dict) -> str | None:
    info = conn.get("pageInfo") or {}
    return info.get("endCursor") if info.get("hasNextPage") else None


def fetch_team(client: LinearClient, team_id: str) -> dict:
    """The team with every sub-connection fully paginated (nodes merged into one list)."""
    data = client.query(SETTINGS_QUERY, {"teamId": team_id})
    if not data.get("team"):
        raise SourceError(f"Linear team not found: {team_id}")
    team = data["team"]
    for name, fields in TEAM_CONNECTIONS.items():
        conn = team[name]
        nodes = list(conn["nodes"])
        cursor = _next_cursor(conn)
        while cursor:
            page = client.query(TEAM_CONNECTION_QUERY % (name, connection_size(name), fields),
                                {"teamId": team_id, "cursor": cursor})
            if not page.get("team"):
                raise SourceError(f"Linear team not found: {team_id}")
            conn = page["team"][name]
            nodes += conn["nodes"]
            cursor = _next_cursor(conn)
        team[name] = {"nodes": nodes}
    return team


def fetch_settings(client: LinearClient, team_id: str):
    return parse_settings(fetch_team(client, team_id))


_EVENT_FIELDS = (
    ("state", "fromStateId", "toStateId"),
    ("estimate", "fromEstimate", "toEstimate"),
    ("cycle", "fromCycleId", "toCycleId"),
    ("assignee", "fromAssigneeId", "toAssigneeId"),
    ("project", "fromProjectId", "toProjectId"),
)


def _events(issue_id: str, history: list[dict]) -> list[IssueEvent]:
    out = []
    for h in history:
        for kind, f, t in _EVENT_FIELDS:
            if h.get(f) is None and h.get(t) is None:
                continue
            out.append(IssueEvent(id=f"{h['id']}:{kind}", issue_id=issue_id, at=_ts(h["createdAt"]),
                                  kind=kind, from_value=h.get(f), to_value=h.get(t),
                                  actor_id=_id(h.get("actor"))))
    return out


def _issue(n: dict) -> Issue:
    return Issue(
        id=n["id"], key=n["identifier"], team_id=n["team"]["id"], title=n["title"],
        project_id=_id(n.get("project")), cycle_id=_id(n.get("cycle")),
        estimate=n.get("estimate"), priority=n.get("priority"),
        labels=[l["name"] for l in n["labels"]["nodes"]],
        assignee_id=_id(n.get("assignee")), creator_id=_id(n.get("creator")), parent_id=_id(n.get("parent")),
        state_id=n["state"]["id"],
        sort_order=n.get("sortOrder"), project_milestone_id=_id(n.get("projectMilestone")), url=n.get("url"),
        created_at=_ts(n["createdAt"]), started_at=_ts(n.get("startedAt")),
        completed_at=_ts(n.get("completedAt")), canceled_at=_ts(n.get("canceledAt")),
        updated_at=_ts(n["updatedAt"]),
        archived_at=_ts(n.get("archivedAt")), trashed=bool(n.get("trashed")),
        gone_at=_ts(n.get("archivedAt")) or (_ts(n["updatedAt"]) if n.get("trashed") else None),
        relations=[Relation(type=r["type"], issue_id=r["relatedIssue"]["id"]) for r in n["relations"]["nodes"]],
        pr_urls=[a["url"] for a in n["attachments"]["nodes"]
                 if "github.com" in a["url"] and "/pull/" in a["url"]],
    )


def _comments(issue_id: str, conn: dict | None) -> list[IssueComment]:
    return [IssueComment(id=c["id"], issue_id=issue_id, author_id=_id(c.get("user")), created_at=_ts(c["createdAt"]))
            for c in ((conn or {}).get("nodes") or [])]


def _history(client: LinearClient, issue_id: str, conn: dict) -> list[dict]:
    """An issue's full history: the inline first page plus follow-up pages (final finding 9)."""
    nodes = list(conn["nodes"])
    cursor = _next_cursor(conn)
    while cursor:
        data = client.query(HISTORY_QUERY, {"id": issue_id, "cursor": cursor})
        if not data.get("issue"):
            raise SourceError(f"Linear issue not found: {issue_id}")
        conn = data["issue"]["history"]
        nodes += conn["nodes"]
        cursor = _next_cursor(conn)
    return nodes


def issue_pages(client: LinearClient, team_id: str, since: str, after: str | None = None
                ) -> Iterator[tuple[list[Issue], list[IssueEvent], list[IssueComment]]]:
    """Each page of issues updated after `since` (from the page after `after`), every issue with
    its full history; errors propagate."""
    for issues, events, comments, _ in _pages(client, ISSUES_QUERY, {"teamId": team_id, "since": since}, after):
        yield issues, events, comments


def _pages(client: LinearClient, query: str, variables: dict, after: str | None = None
           ) -> Iterator[tuple[list[Issue], list[IssueEvent], list[IssueComment], str | None]]:
    """Each page with the cursor of the next one (None on the last page)."""
    while True:
        data = client.query(query, {**variables, "cursor": after})
        conn = data["issues"]
        issues: list[Issue] = []
        events: list[IssueEvent] = []
        comments: list[IssueComment] = []
        for n in conn["nodes"]:
            issues.append(_issue(n))
            events.extend(_events(n["id"], _history(client, n["id"], n["history"])))
            comments.extend(_comments(n["id"], n.get("comments")))
        after = conn["pageInfo"]["endCursor"] if conn["pageInfo"]["hasNextPage"] else None
        yield issues, events, comments, after
        if after is None:
            break


def fetch_issues(client: LinearClient, team_id: str, since: str
                 ) -> tuple[list[Issue], list[IssueEvent], list[IssueComment]]:
    """All issues updated after `since` (with their history events); errors propagate."""
    issues: list[Issue] = []
    events: list[IssueEvent] = []
    comments: list[IssueComment] = []
    for i, e, c in issue_pages(client, team_id, since):
        issues += i
        events += e
        comments += c
    return issues, events, comments


def recheck_open_issues(client: LinearClient, store: JsonlStore, team_id: str, skip: set[str],
                        now: datetime) -> int:
    """Re-read the team's stored open issues by id (I3), except `skip` (just read). One still in
    the team is stored as read. One moved to another team keeps the stored record with only its
    new team id: nothing of the foreign team's (key, title, comments, history) is stored. One
    Linear no longer returns (deleted, or no longer readable) is marked trashed, gone at `now`.
    Each batch is stored as it is read. Returns how many were rechecked."""
    open_ = {i.id: i for i in store.load(Issue)
             if i.team_id == team_id and i.id not in skip and i.gone_at is None
             and i.completed_at is None and i.canceled_at is None}
    ids = sorted(open_)
    for start in range(0, len(ids), SLIM_PAGE):
        batch = ids[start:start + SLIM_PAGE]
        slim = _slim_by_id(client, batch)
        moved = [open_[i].model_copy(update={"team_id": n["team"]["id"]}) for i, n in slim.items()
                 if n["team"]["id"] != team_id]
        missing = [open_[i].model_copy(update={"trashed": True, "gone_at": now}) for i in batch if i not in slim]
        if moved or missing:
            store.upsert([*moved, *missing])
        changed = [i for i, n in slim.items() if n["team"]["id"] == team_id and _changed(open_[i], n)]
        for at in range(0, len(changed), ISSUE_PAGE):
            for issues, events, comments, _ in _pages(client, ISSUES_BY_ID_QUERY, {"ids": changed[at:at + ISSUE_PAGE]}):
                ours = {i.id for i in issues if i.team_id == team_id}
                store.upsert([*(i for i in issues if i.id in ours), *(e for e in events if e.issue_id in ours),
                              *(c for c in comments if c.issue_id in ours)])
    return len(ids)


def _slim_by_id(client: LinearClient, ids: list[str]) -> dict[str, dict]:
    """The slim node of each of `ids` Linear still returns, by id."""
    out: dict[str, dict] = {}
    after = None
    while True:
        conn = client.query(ISSUES_BY_ID_SLIM_QUERY, {"ids": ids, "cursor": after})["issues"]
        out.update({n["id"]: n for n in conn["nodes"]})
        after = _next_cursor(conn)
        if not after:
            return out


def _changed(stored: Issue, n: dict) -> bool:
    return (_ts(n["updatedAt"]) != stored.updated_at or _ts(n.get("archivedAt")) != stored.archived_at
            or bool(n.get("trashed")) != stored.trashed)


def sync_linear(client: LinearClient, store: JsonlStore, team: TeamConfig, cursors: dict, now: datetime,
                full_history: bool = False) -> SyncResult:
    """Sync one Linear team. The team settings are read and stored first, then each page of issues
    as it is read (I2), so a failure keeps every fully read page. The cursor moves only once every
    page is stored: the issue order is not known to be oldest first, so a later page may hold
    older updates."""
    cursor_key = f"linear:{team.linear_team_key}"
    old = cursors.get(cursor_key)
    if old and not full_history:
        since = old
    else:
        since = backfill_since(now, team.backfill_months)
    # A walk that failed part way resumes after its last stored page. The resume state names the
    # cursor the walk started from; a backfill's `since` moves with `now`, so the stored one is reused.
    resume_name = f"{RESUME_STATE}_{team.key}"  # team.key: the neutral key in a comparison store
    start = {"from": None if full_history else old, "full_history": full_history}
    resume = store.read_state(resume_name)
    after: str | None = None
    newest: datetime | None = None
    written = _ts(resume.get("written_at"))
    fresh = written is not None and now - written <= RESUME_MAX_AGE
    if fresh and resume.get("end_cursor") and {k: resume.get(k) for k in start} == start:
        since, after, newest = resume["since"], resume["end_cursor"], _ts(resume.get("newest_so_far"))
    n_issues = n_events = n_comments = 0
    settings_counts: dict[str, int] = {}
    try:
        team_node = fetch_team(client, team.linear_team_id)
        settings, states, labels, users = parse_settings(team_node)
        cycles, projects, milestones = _cycles_and_projects(team_node)
        store.upsert([*cycles, *projects, *milestones, settings, *states, *labels, *users])
        settings_counts = {"cycles": len(cycles), "projects": len(projects), "project_milestones": len(milestones),
                           "states": len(states), "labels": len(labels), "users": len(users)}
        fetched: set[str] = set()
        pages = _pages(client, ISSUES_QUERY, {"teamId": team.linear_team_id, "since": since}, after)
        try:
            first = next(pages)
        except SourceError as e:
            if after is None or not _rejected(e):
                raise
            after, newest = None, None  # Linear rejected the stored cursor: start over
            pages = _pages(client, ISSUES_QUERY, {"teamId": team.linear_team_id, "since": since})
            first = next(pages)
        for issues, events, comments, next_page in itertools.chain([first], pages):
            store.upsert([*issues, *events, *comments])
            fetched.update(i.id for i in issues)
            n_issues, n_events, n_comments = n_issues + len(issues), n_events + len(events), n_comments + len(comments)
            newest = max([i.updated_at for i in issues] + ([newest] if newest else []), default=None)
            if next_page is not None:
                store.write_state(resume_name, {**start, "since": since, "end_cursor": next_page,
                                                "newest_so_far": _iso(newest) if newest else None,
                                                "written_at": _iso(now)})
        recheck_open_issues(client, store, team.linear_team_id, fetched, now)
    except (SourceError, KeyError, TypeError, ValueError) as e:
        # What was stored before the failure is counted, as GitHub does.
        stored = {"issues": n_issues, "issue_events": n_events, "issue_comments": n_comments, **settings_counts}
        return SyncResult("linear", False, {k: v for k, v in stored.items() if v}, old,
                          str(e) if isinstance(e, SourceError) else f"Linear payload error: {e!r}")
    store.clear_state(resume_name)

    new_cursor = _iso(newest) if newest is not None else old
    if new_cursor is None:
        new_cursor = since if old else None
    return SyncResult(
        "linear", True,
        {"issues": n_issues, "issue_events": n_events, "issue_comments": n_comments, **settings_counts},
        new_cursor, None,
    )
