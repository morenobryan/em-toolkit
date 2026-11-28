"""Evidence finders: suggestions from synced Linear data and one narrow GitHub search.

Each finder returns new `EvidenceEntry` suggestions; `find_evidence` stores only ids not seen before,
so a re-run never duplicates, changes or resurrects an entry. Only current team members with the
needed identity mapping are considered.

Linear records carry no web URL, so Linear links are references (`linear:issue/EXA-12`,
`linear:project/<id>`) rather than URLs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from em.config import Person
from em.metrics.rows import ComputeContext
from em.model import Issue, Project, ProjectMilestone
from em.people.config import PeopleConfig
from em.people.evidence import SEARCHED_STATE, EvidenceEntry, entry_id, new_entry, short_title, upsert_suggestions
from em.sources import SourceError
from em.sources.github import GitHubClient
from em.store.jsonl import JsonlStore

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
    out = []
    for proj in sorted(store.load(Project), key=lambda p: p.id):
        person = leads.get(proj.lead_id) if proj.lead_id else None
        if person is None:
            continue
        out.append(new_entry(person=person.id, day=proj.start_date or _today(ctx, now), theme="leadership",
                             kind="project_lead", title=short_title(f"Leads project {proj.name}"),
                             link=f"linear:project/{proj.id}", source="linear_project_lead", source_ref=proj.id,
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
            shipped(leads[proj.lead_id], proj.name, f"project:{pid}", f"linear:project/{pid}", proj.target_date,
                    [i for i in ctx.issues if i.project_id == pid])
    for ms in sorted(store.load(ProjectMilestone), key=lambda m: m.id):
        proj = projects.get(ms.project_id)
        if proj is None:
            continue
        shipped(leads[proj.lead_id], ms.name, f"milestone:{ms.id}", f"linear:project/{proj.id}#milestone/{ms.id}",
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
                                 link=f"linear:issue/{issue.key}", source="incidents", source_ref=issue.id, now=now))
    return out


def last_quarter(day: date) -> tuple[str, date, date]:
    """(label, first day, last day) of the last complete calendar quarter before `day`."""
    q = (day.month - 1) // 3
    year, q = (day.year - 1, 4) if q == 0 else (day.year, q)
    start = date(year, 3 * q - 2, 1)
    end = date(year + 1, 1, 1) if q == 4 else date(year, 3 * q + 1, 1)
    return f"{year}-Q{q}", start, date.fromordinal(end.toordinal() - 1)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def find_cross_team_reviews(client: GitHubClient, ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig,
                            now: datetime) -> list[EvidenceEntry]:
    """One search per person per quarter for PRs they reviewed outside the team's repos and did not author.

    Only the person's own count per repo and a search link are kept; no other login, PR or title."""
    quarter, start, end = last_quarter(_today(ctx, now))
    team_repos = sorted(r.name for r in ctx.team.repos)
    own = {r.lower() for r in team_repos}
    have = {e.id for e in store.load(EvidenceEntry)}
    searched = store.read_state(SEARCHED_STATE)
    out = []
    for person in _members(ctx, now):
        login = person.github
        if not login:
            continue
        if entry_id("cross_team_reviews", quarter, person.id) in have or quarter in searched.get(person.id, []):
            continue
        q = " ".join([f"is:pr reviewed-by:{login} -author:{login}", *(f"-repo:{r}" for r in team_repos),
                      f"created:{start.isoformat()}..{end.isoformat()}"])
        counts: Counter[str] = Counter()
        for item in client.paginate("/search/issues", {"q": q, "per_page": 100}):
            repo = (item.get("repository_url") or "").split("/repos/", 1)[-1].lower()
            if repo and repo not in own:
                counts[repo] += 1
        searched[person.id] = sorted({*searched.get(person.id, []), quarter})
        store.write_state(SEARCHED_STATE, searched)
        total = sum(counts.values())
        if total == 0:
            continue
        title = f"Reviewed {_plural(total, 'PR')} in {_plural(len(counts), 'repo')} outside the team in {quarter}"
        link = "https://github.com/search?" + urlencode({"q": q, "type": "pullrequests"})
        out.append(new_entry(person=person.id, day=end, theme="collaboration", kind="cross_team_reviews",
                             title=short_title(title), link=link, source="cross_team_reviews", source_ref=quarter,
                             now=now, counts=dict(sorted(counts.items()))))
    return out


LINEAR_FINDERS: dict[str, Callable[..., list[EvidenceEntry]]] = {
    "linear_project_lead": find_project_leads,
    "milestones": find_milestones,
    "incidents": find_incidents,
}


def find_evidence(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, now: datetime,
                  client: GitHubClient | None = None) -> dict:
    """Run every enabled finder. Returns {"added": {source: new entries}, "skipped": {source: reason}}."""
    sources = cfg.evidence.sources
    added: dict[str, int] = {}
    skipped: dict[str, str] = {}
    for name, finder in LINEAR_FINDERS.items():
        if sources.get(name) != "on":
            skipped[name] = "off"
            continue
        added[name] = upsert_suggestions(store, finder(ctx, store, cfg, now))
    if sources.get("cross_team_reviews") != "on":
        skipped["cross_team_reviews"] = "off"
    elif client is None:
        skipped["cross_team_reviews"] = "GITHUB_TOKEN not set"
    else:
        try:
            added["cross_team_reviews"] = upsert_suggestions(store, find_cross_team_reviews(client, ctx, store, cfg, now))
        except SourceError as exc:
            skipped["cross_team_reviews"] = f"GitHub error: {exc}"
    return {"added": added, "skipped": dict(sorted(skipped.items()))}
