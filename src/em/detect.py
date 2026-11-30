"""Convention detection: draft a team config from Linear settings/history and GitHub.

Every inferred value is marked `detected` or `needs_review`; nothing is guessed silently.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import PurePosixPath

from em.config import (
    SECTIONS, Cycles, Estimates, Incidents, Person, RepoConfig, Review, TeamConfig, WorkTypes, Workflow,
)
from em.metrics.timeline import STATE_TYPE_CATEGORY
from em.model import Issue, LinearUser
from em.sources import SourceError, backfill_since
from em.sources.github import GitHubClient
from em.sources.linear import LinearClient, parse_settings, fetch_team, fetch_issues

TEAM_QUERY = """
query TeamByKey($key: String!) {
  teams(filter: {key: {eq: $key}}) { nodes { id name key timezone } }
}
"""

DEFAULT_TIMEZONE = "Europe/Berlin"
DEFAULT_TZ_NOTE = "set your team's timezone"
MIN_REPO_PRS = 5
MAX_PR_LOOKUPS = 200
CENSOR_DAYS = 28

ESTIMATE_SCALES = {"notUsed": "none", "exponential": "exponential", "fibonacci": "fibonacci",
                   "linear": "linear", "tShirt": "tshirt"}
# `started` is left for review (active or waiting)
STATE_CATEGORY = {k: v for k, v in STATE_TYPE_CATEGORY.items() if k != "started"}
WAITING_RE = re.compile(r"review|qa|test|block|wait|hold|deploy", re.IGNORECASE)
WORK_TYPE_RES = (
    ("defect", re.compile(r"bug|defect|fix", re.IGNORECASE)),
    ("debt", re.compile(r"debt|refactor|chore|tech", re.IGNORECASE)),
    ("risk", re.compile(r"security|risk|compliance|vuln", re.IGNORECASE)),
    ("feature", re.compile(r"feature|story|enhancement", re.IGNORECASE)),
)
INCIDENT_RE = re.compile(r"incident|outage|sev", re.IGNORECASE)
PR_URL_RE = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
LINEAR_KEY_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]{1,9})-\d+\b")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _find_team(linear: LinearClient, team_key: str) -> dict:
    nodes = (linear.query(TEAM_QUERY, {"key": team_key}).get("teams") or {}).get("nodes") or []
    if not nodes:
        raise SourceError(f"Linear team not found: {team_key}")
    return nodes[0]


def _estimates(settings, issues: list[Issue]) -> Estimates:
    scale = ESTIMATE_SCALES.get(settings.estimation_type)
    if scale is None:
        return Estimates(scale="none", review=Review(
            status="needs_review", note=f"unknown Linear estimation type {settings.estimation_type!r}"))
    if scale == "tshirt":
        seen = sorted({i.estimate for i in issues if i.estimate is not None})
        return Estimates(scale="tshirt", mapping={f"{v:g}": float(v) for v in seen},
                         review=Review(status="needs_review", note="check XS–XL weights"))
    return Estimates(scale=scale, review=Review(status="detected"))


def _workflow(states) -> Workflow:
    cats: dict[str, str] = {}
    started = False
    unknown = []
    for s in states:
        if s.type == "started":
            started = True
            cats[s.id] = "waiting" if WAITING_RE.search(s.name) else "active"
        else:
            if s.type not in STATE_CATEGORY:
                unknown.append(f"{s.name} ({s.type})")
            cats[s.id] = STATE_CATEGORY.get(s.type, "backlog")
    notes = []
    if started:
        notes.append("check which started states are active vs waiting")
    if unknown:
        notes.append("unknown state type, mapped to backlog: " + ", ".join(unknown))
    review = Review(status="needs_review", note="; ".join(notes)) if notes else Review(status="detected")
    return Workflow(states=cats, names={s.id: s.name for s in states}, review=review)


def _work_types(labels) -> WorkTypes:
    mapping = {}
    for l in labels:
        for wt, rx in WORK_TYPE_RES:
            if rx.search(l.name):
                mapping[l.name] = wt
                break
    review = (Review(status="detected") if mapping
              else Review(status="needs_review", note="no labels matched; map your labels to work types"))
    return WorkTypes(labels=mapping, review=review)


def _incidents(labels) -> Incidents:
    found = [l.name for l in labels if INCIDENT_RE.search(l.name)]
    if found:
        return Incidents(linear_labels=found, review=Review(status="detected"))
    return Incidents(linear_labels=[], review=Review(
        status="needs_review", note="no incident labels found; name the label(s) used for incidents"))


def _linked_prs(issues: list[Issue]) -> dict[str, dict[int, list[Issue]]]:
    out: dict[str, dict[int, list[Issue]]] = defaultdict(lambda: defaultdict(list))
    for i in issues:
        for url in i.pr_urls:
            m = PR_URL_RE.search(url)
            if m:
                out[m.group(1)][int(m.group(2))].append(i)
    return out


def _detect_repo(github: GitHubClient, repo: str, team_key: str) -> RepoConfig:
    notes = []
    if github.get(f"/repos/{repo}/deployments", {"environment": "production", "per_page": 1}):
        source, wf_file, status = "deployments", None, "detected"
    else:
        wf_file = None
        flows = github.get(f"/repos/{repo}/actions/workflows") or {}
        for w in flows.get("workflows", []) if isinstance(flows, dict) else flows:
            if "deploy" in (w.get("name") or "").lower() or "deploy" in (w.get("path") or "").lower():
                wf_file = PurePosixPath(w["path"]).name  # the runs endpoint takes the file name, not the path
                break
        source, status = ("workflow", "needs_review") if wf_file else ("releases", "needs_review")
        notes.append(f"no production deployments; using {source}" + (f" {wf_file}" if wf_file else ""))
    attribution = "whole_repo"
    for p in github.get(f"/repos/{repo}/pulls", {"state": "closed", "per_page": 100}):
        text = f"{p.get('title') or ''} {(p.get('head') or {}).get('ref') or ''}"
        if any(k.upper() != team_key.upper() for k in LINEAR_KEY_RE.findall(text)):
            attribution = "linked_linear_team"
            break
    if attribution == "linked_linear_team":
        status = "needs_review"
        notes.append("PRs link to other Linear teams; check attribution")
    return RepoConfig(name=repo, deploy_source=source, environment="production" if source == "deployments" else None,
                      workflow_file=wf_file, attribution=attribution,
                      review=Review(status=status, note="; ".join(notes)))


def _github_candidates(github: GitHubClient, linked: dict, repos: list[str]) -> dict[str, set[str]]:
    """Linear assignee id -> GitHub logins authoring PRs linked to issues they hold."""
    out: dict[str, set[str]] = defaultdict(set)
    lookups = 0
    for repo in repos:
        for n in sorted(linked[repo]):
            assignees = {i.assignee_id for i in linked[repo][n] if i.assignee_id}
            if not assignees:
                continue
            if lookups >= MAX_PR_LOOKUPS:
                return out
            lookups += 1
            login = ((github.get(f"/repos/{repo}/pulls/{n}") or {}).get("user") or {}).get("login")
            if login:
                for a in assignees:
                    out[a].add(login)
    return out


def _people(github: GitHubClient, users: list[LinearUser], issues: list[Issue], candidates: dict[str, set[str]],
            window_start: date):
    first: dict[str, date] = {}
    for i in issues:
        if i.assignee_id:
            ts = min(t for t in (i.started_at, i.completed_at, i.created_at) if t)
            d = ts.date()
            first[i.assignee_id] = min(first.get(i.assignee_id, d), d)
    cache: dict[str, dict] = {}

    def profile(login: str) -> dict:
        if login not in cache:
            cache[login] = github.get(f"/users/{login}") or {}
        return cache[login]

    people, used = [], set()
    for u in sorted((u for u in users if u.id in first), key=lambda u: u.name):
        logins = sorted(candidates.get(u.id, ()))
        match = None
        if u.email:
            match = next((l for l in logins if (profile(l).get("email") or "").lower() == u.email.lower()), None)
        if match is None:
            match = next((l for l in logins if profile(l).get("name") and _norm(profile(l)["name"]) == _norm(u.name)), None)
        pid = _slug(u.name) or u.id
        if pid in used:
            pid = f"{pid}-{_slug(u.id)}"
        used.add(pid)
        notes = []
        if not match:
            notes.append("no GitHub login matched; set github")
        if (first[u.id] - window_start).days < CENSOR_DAYS:
            notes.append("first activity is the window start; set team_start")
        review = Review(status="needs_review", note="; ".join(notes)) if notes else Review(status="detected")
        people.append(Person(id=pid, name=u.name, github=match, linear_id=u.id, email=u.email,
                             team_start=first[u.id], review=review))
    return people


def review_items(cfg: TeamConfig) -> list[str]:
    out = []
    if cfg.timezone_review.status == "needs_review":
        out.append(f"timezone: {cfg.timezone_review.note}")
    for section in SECTIONS:
        value = getattr(cfg, section)
        if isinstance(value, list):
            for e in value:
                if e.review.status == "needs_review":
                    out.append(f"{section}/{getattr(e, 'name')}: {e.review.note}")
        elif value.review.status == "needs_review":
            out.append(f"{section}: {value.review.note}")
    return sorted(out)


def detect_team(linear: LinearClient, github: GitHubClient, team_key: str, now: datetime) -> tuple[TeamConfig, list[str]]:
    team = _find_team(linear, team_key)
    settings, states, labels, users = parse_settings(fetch_team(linear, team["id"]))
    since = backfill_since(now, 12)
    issues, _, _ = fetch_issues(linear, team["id"], since)

    linked = _linked_prs(issues)
    repo_names = sorted(r for r, prs in linked.items() if len(prs) >= MIN_REPO_PRS)
    repos = [_detect_repo(github, r, team_key) for r in repo_names]
    people = _people(github, users, issues, _github_candidates(github, linked, repo_names),
                    date.fromisoformat(since[:10]))

    tz = team.get("timezone")
    cfg = TeamConfig(
        key=team_key.lower(), name=team.get("name") or team_key, linear_team_id=team["id"],
        linear_team_key=team_key, timezone=tz or DEFAULT_TIMEZONE,
        timezone_review=(Review(status="detected") if tz else Review(status="needs_review", note=DEFAULT_TZ_NOTE)),
        estimates=_estimates(settings, issues),
        cycles=Cycles(enabled=settings.cycles_enabled, length_weeks=settings.cycle_duration_weeks,
                      review=Review(status="detected")),
        workflow=_workflow(states), work_types=_work_types(labels), incidents=_incidents(labels),
        repos=repos, people=people,
    )
    return cfg, review_items(cfg)


def merge_team(existing: TeamConfig, detected: TeamConfig) -> TeamConfig:
    """Keep `confirmed` sections/entries from `existing`; take everything else from `detected`."""
    out = detected.model_copy(deep=True)
    out.name = existing.name
    if existing.timezone_review.status == "confirmed":
        out.timezone, out.timezone_review = existing.timezone, existing.timezone_review
    out.backfill_months, out.process_changes, out.ramp = existing.backfill_months, existing.process_changes, existing.ramp
    for section in ("estimates", "cycles", "workflow", "work_types", "incidents"):
        old = getattr(existing, section)
        if old.review.status == "confirmed":
            setattr(out, section, old)
    for section, key in (("repos", lambda e: e.name), ("people", lambda e: e.linear_id or e.id)):
        kept = {key(e): e for e in getattr(existing, section) if e.review.status == "confirmed"}
        merged = [e for e in getattr(detected, section) if key(e) not in kept] + list(kept.values())
        setattr(out, section, sorted(merged, key=lambda e: e.name))
    return out
