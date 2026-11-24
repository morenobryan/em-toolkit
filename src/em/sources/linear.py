"""Linear GraphQL client, normalization and incremental sync."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

import httpx

from em.config import TeamConfig
from em.model import (
    Cycle, Issue, IssueEvent, Label, LinearUser, Project, Relation, State, TeamSettings,
)
from em.sources import SourceError, SyncResult
from em.store.jsonl import JsonlStore

BACKOFF = (1, 2, 4, 8, 16)

ISSUES_QUERY = """
query Issues($teamId: ID!, $since: DateTimeOrDuration!, $cursor: String) {
  issues(filter: {team: {id: {eq: $teamId}}, updatedAt: {gt: $since}}, first: 100, after: $cursor, orderBy: updatedAt) {
    nodes {
      id identifier title estimate priority createdAt startedAt completedAt canceledAt updatedAt
      team { id } project { id } cycle { id } assignee { id } creator { id } parent { id } state { id }
      labels { nodes { name } }
      relations { nodes { type relatedIssue { id } } }
      attachments { nodes { url sourceType } }
      history(first: 100) { nodes { id createdAt fromStateId toStateId fromEstimate toEstimate fromCycleId toCycleId fromAssigneeId toAssigneeId } }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""

SETTINGS_QUERY = """
query Settings($teamId: String!) {
  team(id: $teamId) {
    id issueEstimationType cyclesEnabled cycleDuration
    states { nodes { id name type } }
    labels { nodes { id name } }
    members { nodes { id name email } }
    cycles { nodes { id number startsAt endsAt } }
    projects { nodes { id name state targetDate } }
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
        for attempt in range(len(BACKOFF) + 1):
            try:
                resp = self.http.post(
                    self.url,
                    json={"query": q, "variables": variables},
                    headers={"Authorization": self.api_key},
                )
            except httpx.HTTPError as e:
                raise SourceError(f"Linear request failed: {e}") from e
            limited = resp.status_code == 429
            if not limited:
                try:
                    body = resp.json()
                except ValueError:
                    body = None
                if not isinstance(body, dict):
                    if resp.status_code >= 400:
                        raise SourceError(f"Linear HTTP {resp.status_code}")
                    raise SourceError("Linear returned invalid JSON")
                errors = body.get("errors") or []
                # Linear may report throttling as HTTP 400 with a RATELIMITED code.
                limited = any((e.get("extensions") or {}).get("code") == "RATELIMITED" for e in errors)
                if not limited:
                    if resp.status_code >= 400:
                        raise SourceError(f"Linear HTTP {resp.status_code}")
                    if errors:
                        raise SourceError(f"Linear GraphQL error: {errors[0].get('message', errors[0])}")
                    return body.get("data") or {}
            if attempt == len(BACKOFF):
                break
            self.sleep(BACKOFF[attempt])
        raise SourceError("Linear rate limit: retries exhausted")


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _id(node: dict | None) -> str | None:
    return node["id"] if node else None


def _cycles_and_projects(team: dict) -> tuple[list[Cycle], list[Project]]:
    cycles = [
        Cycle(id=c["id"], team_id=team["id"], number=c["number"],
              starts_at=_ts(c["startsAt"]), ends_at=_ts(c["endsAt"]))
        for c in team["cycles"]["nodes"]
    ]
    projects = [
        Project(id=p["id"], name=p["name"], status=p["state"],
                target_date=date.fromisoformat(p["targetDate"]) if p.get("targetDate") else None)
        for p in team["projects"]["nodes"]
    ]
    return cycles, projects


def _parse_settings(team: dict):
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


def _fetch_team(client: LinearClient, team_id: str) -> dict:
    data = client.query(SETTINGS_QUERY, {"teamId": team_id})
    if not data.get("team"):
        raise SourceError(f"Linear team not found: {team_id}")
    return data["team"]


def fetch_settings(client: LinearClient, team_id: str):
    return _parse_settings(_fetch_team(client, team_id))


_EVENT_FIELDS = (
    ("state", "fromStateId", "toStateId"),
    ("estimate", "fromEstimate", "toEstimate"),
    ("cycle", "fromCycleId", "toCycleId"),
    ("assignee", "fromAssigneeId", "toAssigneeId"),
)


def _events(issue_id: str, history: list[dict]) -> list[IssueEvent]:
    out = []
    for h in history:
        for kind, f, t in _EVENT_FIELDS:
            if h.get(f) is None and h.get(t) is None:
                continue
            out.append(IssueEvent(id=f"{h['id']}:{kind}", issue_id=issue_id, at=_ts(h["createdAt"]),
                                  kind=kind, from_value=h.get(f), to_value=h.get(t)))
    return out


def _issue(n: dict) -> Issue:
    return Issue(
        id=n["id"], key=n["identifier"], team_id=n["team"]["id"], title=n["title"],
        project_id=_id(n.get("project")), cycle_id=_id(n.get("cycle")),
        estimate=n.get("estimate"), priority=n.get("priority"),
        labels=[l["name"] for l in n["labels"]["nodes"]],
        assignee_id=_id(n.get("assignee")), creator_id=_id(n.get("creator")), parent_id=_id(n.get("parent")),
        state_id=n["state"]["id"],
        created_at=_ts(n["createdAt"]), started_at=_ts(n.get("startedAt")),
        completed_at=_ts(n.get("completedAt")), canceled_at=_ts(n.get("canceledAt")),
        updated_at=_ts(n["updatedAt"]),
        relations=[Relation(type=r["type"], issue_id=r["relatedIssue"]["id"]) for r in n["relations"]["nodes"]],
        pr_urls=[a["url"] for a in n["attachments"]["nodes"]
                 if "github.com" in a["url"] and "/pull/" in a["url"]],
    )


def sync_linear(client: LinearClient, store: JsonlStore, team: TeamConfig, cursors: dict, now: datetime) -> SyncResult:
    cursor_key = f"linear:{team.linear_team_key}"
    old = cursors.get(cursor_key)
    if old:
        since = old
    else:
        m = now.year * 12 + (now.month - 1) - team.backfill_months
        y, mo = divmod(m, 12)
        # clamp day for shorter months
        first_next = date(y + (mo + 1) // 12, (mo + 1) % 12 + 1, 1)
        last_day = (first_next - timedelta(days=1)).day
        since = _iso(now.replace(year=y, month=mo + 1, day=min(now.day, last_day)))
    try:
        issues: list[Issue] = []
        events: list[IssueEvent] = []
        after = None
        while True:
            data = client.query(ISSUES_QUERY, {"teamId": team.linear_team_id, "since": since, "cursor": after})
            conn = data["issues"]
            for n in conn["nodes"]:
                issues.append(_issue(n))
                events.extend(_events(n["id"], n["history"]["nodes"]))
            if not conn["pageInfo"]["hasNextPage"]:
                break
            after = conn["pageInfo"]["endCursor"]
        team_node = _fetch_team(client, team.linear_team_id)
        settings, states, labels, users = _parse_settings(team_node)
        cycles, projects = _cycles_and_projects(team_node)
    except (SourceError, KeyError, TypeError, ValueError) as e:
        return SyncResult("linear", False, {}, old, str(e) if isinstance(e, SourceError) else f"Linear payload error: {e!r}")

    store.upsert([*issues, *events, *cycles, *projects, settings, *states, *labels, *users])
    new_cursor = _iso(max((i.updated_at for i in issues), default=None)) if issues else old
    if new_cursor is None:
        new_cursor = since if old else None
    return SyncResult(
        "linear", True,
        {"issues": len(issues), "issue_events": len(events), "cycles": len(cycles), "projects": len(projects),
         "states": len(states), "labels": len(labels), "users": len(users)},
        new_cursor, None,
    )
