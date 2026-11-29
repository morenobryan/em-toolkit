"""Evidence finders: suggestions from synced Linear data and one narrow GitHub search.

Each finder returns new `EvidenceEntry` suggestions; `find_evidence` stores only ids not seen before,
so a re-run never duplicates, changes or resurrects an entry. Only current team members with the
needed identity mapping are considered.

Links use the record's Linear web URL. Data synced before the URL was fetched has none, so the link
is a reference (`linear:issue/EXA-12`, `linear:project/<id>`) until a later sync brings the URL;
`find_evidence` then updates the stored entry's link (and nothing else).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from em.config import Person
from em.metrics.rows import ComputeContext
from em.model import Issue, Project, ProjectMilestone
from em.people.config import PeopleConfig
from em.people.evidence import (
    SEARCHED_STATE,
    EvidenceEntry,
    entry_id,
    forgotten_on,
    new_entry,
    short_title,
    upsert_suggestions,
)
from em.sources import SourceError
from em.sources.github import GitHubClient
from em.store.jsonl import JsonlStore

REVIEW_GRACE_DAYS = 14
OTHER_REPOS = "other repos"


def _today(ctx: ComputeContext, now: datetime) -> date:
    return now.astimezone(ZoneInfo(ctx.team.timezone)).date()


def _local(ctx: ComputeContext, at: datetime) -> date:
    return at.astimezone(ZoneInfo(ctx.team.timezone)).date()


def _members(ctx: ComputeContext, now: datetime) -> list[Person]:
    today = _today(ctx, now)
    return [p for p in ctx.team.people if p.team_start <= today and (p.team_end is None or p.team_end >= today)]


def _by_linear(ctx: ComputeContext, now: datetime) -> dict[str, Person]:
    return {p.linear_id: p for p in _members(ctx, now) if p.linear_id}


def find_project_leads(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, now: datetime) -> list[EvidenceEntry]:
    leads = _by_linear(ctx, now)
    forgotten = forgotten_on(store)
    out = []
    for proj in sorted(store.load(Project), key=lambda p: p.id):
        person = leads.get(proj.lead_id) if proj.lead_id else None
        if person is None:
            continue
        if proj.start_date is None and person.id in forgotten:
            continue  # undated, so it may predate the forget: never re-found
        out.append(new_entry(person=person.id, day=proj.start_date or _today(ctx, now), theme="leadership",
                             kind="project_lead", title=short_title(f"Leads project {proj.name}"),
                             link=proj.url or f"linear:project/{proj.id}", source="linear_project_lead", source_ref=proj.id,
                             now=now))
    return out


def _shipped_on(ctx: ComputeContext, issues: list[Issue]) -> date | None:
    """Latest done date among the issues once none is open; None while any is open or none is done."""
    done = []
    for issue in issues:
        t = ctx.timelines.get(issue.id)
        if t is None or t.canceled:
            continue
        if t.done_at is None:
            return None
        done.append(t.done_at)
    return _local(ctx, max(done)) if done else None


def find_milestones(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, now: datetime) -> list[EvidenceEntry]:
    leads = _by_linear(ctx, now)
    projects = {p.id: p for p in store.load(Project) if p.lead_id in leads}
    out = []

    def shipped(person: Person, name: str, ref: str, link: str, target: date | None, issues: list[Issue]):
        day = _shipped_on(ctx, issues)
        if day is None:
            return
        title = short_title(f"Shipped {name} on {day.isoformat()} (target {target.isoformat() if target else 'none'})")
        out.append(new_entry(person=person.id, day=day, theme="delivery", kind="shipped", title=title, link=link,
                             source="milestones", source_ref=ref, now=now))

    for pid, proj in sorted(projects.items()):
        if proj.status == "completed":
            shipped(leads[proj.lead_id], proj.name, f"project:{pid}", proj.url or f"linear:project/{pid}", proj.target_date,
                    [i for i in ctx.issues if i.project_id == pid])
    for ms in sorted(store.load(ProjectMilestone), key=lambda m: m.id):
        proj = projects.get(ms.project_id)
        if proj is None:
            continue
        shipped(leads[proj.lead_id], ms.name, f"milestone:{ms.id}",
                proj.url or f"linear:project/{proj.id}#milestone/{ms.id}",
                ms.target_date, [i for i in ctx.issues if i.project_milestone_id == ms.id])
    return out


def find_incidents(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, now: datetime) -> list[EvidenceEntry]:
    """Done issues labelled `incident_label` (any case), for the assignee and whoever moved it to done."""
    label = cfg.evidence.incident_label.casefold()
    people = _by_linear(ctx, now)
    done_states = {sid for sid, cat in ctx.team.workflow.states.items() if cat == "done"}
    out = []
    for issue in sorted(ctx.issues, key=lambda i: i.id):
        if label not in {lb.casefold() for lb in issue.labels}:
            continue
        t = ctx.timelines.get(issue.id)
        if t is None or t.canceled or t.done_at is None:
            continue
        moves = sorted((e for e in ctx.events if e.issue_id == issue.id and e.kind == "state"
                        and e.to_value in done_states), key=lambda e: e.at)
        resolver = moves[-1].actor_id if moves else None
        owners = [people[x] for x in dict.fromkeys([issue.assignee_id, resolver]) if x in people]
        for person in owners:
            out.append(new_entry(person=person.id, day=_local(ctx, t.done_at), theme="leadership", kind="incident",
                                 title=short_title(f"Incident {issue.key}: {issue.title}"),
                                 link=issue.url or f"linear:issue/{issue.key}", source="incidents", source_ref=issue.id, now=now))
    return out


def last_quarter(day: date) -> tuple[str, date, date]:
    """(label, first day, last day) of the last complete calendar quarter before `day`."""
    q = (day.month - 1) // 3
    year, q = (day.year - 1, 4) if q == 0 else (day.year, q)
    start = date(year, 3 * q - 2, 1)
    end = date(year + 1, 1, 1) if q == 4 else date(year, 3 * q + 1, 1)
    return f"{year}-Q{q}", start, end - timedelta(days=1)


def searchable_quarter(day: date) -> tuple[str, date, date]:
    """The latest quarter that ended at least REVIEW_GRACE_DAYS before `day`, so late reviews of PRs
    created at the end of the quarter are counted."""
    label, start, end = last_quarter(day)
    if day < end + timedelta(days=REVIEW_GRACE_DAYS):
        return last_quarter(start)
    return label, start, end


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def find_cross_team_reviews(client: GitHubClient, ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig,
                            now: datetime, errors: dict[str, str] | None = None) -> list[EvidenceEntry]:
    """One search per person per quarter for PRs they reviewed outside the team's repos and did not author.

    Only the person's own count per repo and a search link are kept; no other login, PR or title. Repos
    whose owner is not an owner of the team's repos (a user-owned repo's owner is someone's login) are
    counted under OTHER_REPOS. Each person's entry is stored before the quarter is marked searched; a
    GitHub error for one person goes into `errors` and the others carry on. Returns the entries stored."""
    quarter, start, end = searchable_quarter(_today(ctx, now))
    team_repos = sorted(r.name for r in ctx.team.repos)
    own = {r.lower() for r in team_repos}
    orgs = {r.split("/", 1)[0].lower() for r in team_repos}
    forgotten = forgotten_on(store)
    have = {e.id for e in store.load(EvidenceEntry)}
    out = []
    for person in _members(ctx, now):
        login = person.github
        if not login:
            continue
        if person.id in forgotten and end <= forgotten[person.id]:
            continue
        searched = store.read_state(SEARCHED_STATE)
        if entry_id("cross_team_reviews", quarter, person.id) in have or quarter in searched.get(person.id, []):
            continue
        q = " ".join([f"is:pr reviewed-by:{login} -author:{login}", *(f"-repo:{r}" for r in team_repos),
                      f"created:{start.isoformat()}..{end.isoformat()}"])
        try:
            items, complete = client.search_issues(q)
        except SourceError as exc:
            if errors is not None:
                errors[person.id] = str(exc)
            continue
        if not complete:
            if errors is not None:
                errors[person.id] = "GitHub search returned incomplete results; will retry"
            continue  # store nothing and leave the quarter unmarked, so a later run searches again
        counts: Counter[str] = Counter()
        repos: set[str] = set()
        for item in items:
            repo = (item.get("repository_url") or "").split("/repos/", 1)[-1].lower()
            if not repo or repo in own:
                continue
            repos.add(repo)
            counts[repo if repo.split("/", 1)[0] in orgs else OTHER_REPOS] += 1
        total = sum(counts.values())
        if total:
            title = f"Reviewed {_plural(total, 'PR')} in {_plural(len(repos), 'repo')} outside the team in {quarter}"
            link = "https://github.com/search?" + urlencode({"q": q, "type": "pullrequests"})
            entry = new_entry(person=person.id, day=end, theme="collaboration", kind="cross_team_reviews",
                              title=short_title(title), link=link, source="cross_team_reviews", source_ref=quarter,
                              now=now, counts=dict(sorted(counts.items())))
            upsert_suggestions(store, [entry])
            out.append(entry)
        searched[person.id] = sorted({*searched.get(person.id, []), quarter})
        store.write_state(SEARCHED_STATE, searched)
    return out


def _relink(store: JsonlStore, found: list[EvidenceEntry]) -> int:
    """Where a stored entry still has a `linear:` reference and the record now has a web URL, update
    the link and nothing else (status, theme, note and review time stay)."""
    stored = {e.id: e for e in store.load(EvidenceEntry)}
    fixed = [stored[e.id].model_copy(update={"link": e.link}) for e in found
             if e.id in stored and stored[e.id].link.startswith("linear:") and not e.link.startswith("linear:")]
    if fixed:
        store.upsert(fixed)
    return len(fixed)


def _after_forget(entries: list[EvidenceEntry], forgotten: dict[str, date]) -> list[EvidenceEntry]:
    return [e for e in entries if e.person not in forgotten or e.date > forgotten[e.person]]


LINEAR_FINDERS: dict[str, Callable[..., list[EvidenceEntry]]] = {
    "linear_project_lead": find_project_leads,
    "milestones": find_milestones,
    "incidents": find_incidents,
}


def find_evidence(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, now: datetime,
                  client: GitHubClient | None = None) -> dict:
    """Run every enabled finder. Returns {"added": {source: new entries}, "skipped": {source: reason},
    "errors": {person: message}} (errors come from cross-team reviews only). Items dated on or before
    a person's forget date are never stored."""
    sources = cfg.evidence.sources
    forgotten = forgotten_on(store)
    added: dict[str, int] = {}
    skipped: dict[str, str] = {}
    errors: dict[str, str] = {}
    for name, finder in LINEAR_FINDERS.items():
        if sources.get(name) != "on":
            skipped[name] = "off"
            continue
        found = _after_forget(finder(ctx, store, cfg, now), forgotten)
        _relink(store, found)
        added[name] = upsert_suggestions(store, found)
    if sources.get("cross_team_reviews") != "on":
        skipped["cross_team_reviews"] = "off"
    elif client is None:
        skipped["cross_team_reviews"] = "GITHUB_TOKEN not set"
    else:
        added["cross_team_reviews"] = len(find_cross_team_reviews(client, ctx, store, cfg, now, errors=errors))
    return {"added": added, "skipped": dict(sorted(skipped.items())), "errors": dict(sorted(errors.items()))}
