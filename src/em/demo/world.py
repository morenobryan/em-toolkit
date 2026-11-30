"""The fake issue world of one team: event-sourced, so every issue field is derived from its events.

`build_team` writes each issue's history (assignee, state, cycle and estimate events) from the
team's story and a seed. `issue_as_of` replays that history to any moment, and `world_as_of` does
it for whole teams (used for the weekly snapshots). Projects and the stuck issue come from `em.demo.projects`; PRs, reviews
and deploys are added to the world by later steps."""

from __future__ import annotations

import math
import random
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from em.config import (
    Cycles, Estimates, Incidents, Person, RepoConfig, Review, TeamConfig, Workflow, WorkTypes,
)
from em.demo.stories import DEMO_TZ, LONG_LEAVE_DAYS, PersonStory, TeamStory
from em.model import (
    Cycle, Deploy, Issue, IssueComment, IssueEvent, Label, LinearUser, PrReview, Project,
    ProjectMilestone, PullRequest, Record, State, TeamSettings,
)

STATES = {  # suffix: (name, Linear type, category)
    "backlog": ("Backlog", "backlog", "backlog"),
    "todo": ("Todo", "unstarted", "todo"),
    "in-progress": ("In Progress", "started", "active"),
    "in-review": ("In Review", "started", "waiting"),
    "done": ("Done", "completed", "done"),
    "canceled": ("Canceled", "canceled", "canceled"),
}
LABELS = ("Feature", "Bug", "Tech Debt", "incident")
WORK_LABELS = (("Feature", .6), ("Bug", .25), ("Tech Debt", .15))
POINTS = {1: .2, 2: .3, 3: .3, 5: .15, 8: .05}
FIB = (1, 2, 3, 5, 8)
HISTORY_WEEKS = 52
ACTIVE_SHARE = 0.7  # of a done item's cycle time spent In Progress; the rest In Review
VERBS = ("Add", "Fix", "Refactor", "Speed up", "Document", "Remove", "Migrate", "Harden", "Simplify", "Retry")
NOUNS = ("export job", "login form", "search index", "billing page", "audit log", "webhook handler",
         "report query", "cache layer", "settings screen", "import wizard", "email template",
         "rate limiter", "health probe", "feature flag", "upload step")


def rng_for(seed: int, *parts: str) -> random.Random:
    return random.Random(f"{seed}:" + ":".join(parts))


def poisson(rng: random.Random, lam: float) -> int:
    """Knuth's method; 0 for lam <= 0."""
    if lam <= 0:
        return 0
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _local(d: date, tz: str, hour: int = 0, minute: int = 0) -> datetime:
    return datetime.combine(d, time(hour, minute), tzinfo=ZoneInfo(tz))


def history_start(now: datetime, tz: str, weeks: int = HISTORY_WEEKS) -> datetime:
    """Monday 00:00 local, `weeks` weeks before the week of `now`."""
    today = now.astimezone(ZoneInfo(tz)).date()
    monday = today - timedelta(days=today.weekday())
    return _local(monday - timedelta(weeks=weeks), tz)


def _state_id(story: TeamStory, suffix: str) -> str:
    return f"{story.key.lower()}-state-{suffix}"


def team_config(story: TeamStory, today: date) -> TeamConfig:
    def ok() -> Review:
        return Review(status="confirmed")

    states = {_state_id(story, s): v for s, v in STATES.items()}
    return TeamConfig(
        key=story.key, name=story.name, linear_team_id=story.team_id, linear_team_key=story.key,
        timezone=DEMO_TZ, backfill_months=12,
        estimates=Estimates(scale=story.estimates, review=ok()),
        cycles=Cycles(enabled=True, length_weeks=2, review=ok()),
        workflow=Workflow(states={k: v[2] for k, v in states.items()},
                          names={k: v[0] for k, v in states.items()}, review=ok()),
        work_types=WorkTypes(labels={"Feature": "feature", "Bug": "defect", "Tech Debt": "debt"},
                             default="feature", review=ok()),
        incidents=Incidents(review=ok()),
        repos=[RepoConfig(name=story.repo, deploy_source="deployments", environment="production",
                          attribution="linked_linear_team", review=ok())],
        people=[Person(id=p.id, name=p.name, github=f"{p.id}-demo", linear_id=f"lin-{p.id}",
                       email=f"{p.id}@demo.invalid", company_start=today - timedelta(days=p.joined_days_ago),
                       team_start=today - timedelta(days=p.joined_days_ago), level=p.level, review=ok())
                for p in story.people],
    )


@dataclass
class TeamWorld:
    story: TeamStory
    team: TeamConfig
    today: date
    start: datetime
    issues: list[Issue] = field(default_factory=list)
    events: list[IssueEvent] = field(default_factory=list)
    comments: list[IssueComment] = field(default_factory=list)
    cycles: list[Cycle] = field(default_factory=list)
    states: list[State] = field(default_factory=list)
    labels: list[Label] = field(default_factory=list)
    settings: TeamSettings | None = None
    users: list[LinearUser] = field(default_factory=list)
    projects: list[Project] = field(default_factory=list)
    milestones: list[ProjectMilestone] = field(default_factory=list)
    prs: list[PullRequest] = field(default_factory=list)
    reviews: list[PrReview] = field(default_factory=list)
    deploys: list[Deploy] = field(default_factory=list)
    stuck_issue_key: str | None = None
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    def records(self) -> list[Record]:
        lists = (self.issues, self.events, self.comments, self.cycles, self.states, self.labels,
                 [self.settings] if self.settings else [], self.users, self.projects, self.milestones,
                 self.prs, self.reviews, self.deploys)
        return [r for rows in lists for r in sorted(rows, key=lambda r: r.id)]


# ------------------------------------------------------------------ replay


def _category(team: TeamConfig, state_id) -> str | None:
    return team.workflow.states.get(str(state_id)) if state_id is not None else None


def issue_as_of(issue: Issue, events: list[IssueEvent], at: datetime, team: TeamConfig) -> Issue | None:
    """The issue as it stood at `at`, replayed from `events` (this issue's), or None before it existed."""
    if issue.created_at > at:
        return None
    by_kind: dict[str, list[IssueEvent]] = {}
    for e in sorted(events, key=lambda e: (e.at, e.id)):
        by_kind.setdefault(e.kind, []).append(e)

    def value(kind: str, stored):
        evs = by_kind.get(kind, [])
        if not evs:
            return stored
        seen = [e for e in evs if e.at <= at]
        return seen[-1].to_value if seen else evs[0].from_value

    state_id = value("state", issue.state_id)
    estimate = value("estimate", issue.estimate)
    started = completed = canceled = None
    run_cat, run_at = None, None
    for e in by_kind.get("state", []):
        if e.at > at:
            break
        cat = _category(team, e.to_value)
        if cat in ("active", "waiting") and started is None:
            started = e.at
        if cat != run_cat:
            run_cat, run_at = cat, e.at
    if run_cat == "done":
        completed = run_at
    elif run_cat == "canceled":
        canceled = run_at
    updated = max([issue.created_at] + [e.at for evs in by_kind.values() for e in evs if e.at <= at])
    return issue.model_copy(update={
        "state_id": str(state_id), "estimate": None if estimate is None else float(estimate),
        "cycle_id": value("cycle", issue.cycle_id), "assignee_id": value("assignee", issue.assignee_id),
        "project_id": value("project", issue.project_id),
        "started_at": started, "completed_at": completed, "canceled_at": canceled, "updated_at": updated,
    })


def world_as_of(worlds: Iterable[TeamWorld], at: datetime) -> dict[type[Record], list[Record]]:
    out: dict[type[Record], list[Record]] = {
        c: [] for c in (Issue, IssueEvent, IssueComment, Cycle, State, Label, TeamSettings, LinearUser,
                        Project, ProjectMilestone, PullRequest, PrReview, Deploy)}
    for w in worlds:
        seen_prs = {f"https://github.com/{p.repo}/pull/{p.number}" for p in w.prs if p.created_at <= at}
        every_pr = {f"https://github.com/{p.repo}/pull/{p.number}" for p in w.prs}
        by_issue: dict[str, list[IssueEvent]] = {}
        for e in w.events:
            by_issue.setdefault(e.issue_id, []).append(e)
        for i in w.issues:
            view = issue_as_of(i, by_issue.get(i.id, []), at, w.team)
            if view is not None:
                gone = [u for u in view.pr_urls if u in every_pr and u not in seen_prs]
                out[Issue].append(view.model_copy(update={"pr_urls": [u for u in view.pr_urls if u not in gone]})
                                  if gone else view)
        out[IssueEvent] += [e for e in w.events if e.at <= at]
        out[IssueComment] += [c for c in w.comments if c.created_at <= at]
        out[Cycle] += [c for c in w.cycles if c.starts_at <= at + timedelta(days=14)]
        local_day = at.astimezone(ZoneInfo(w.team.timezone)).date()
        projects = [p for p in w.projects if p.start_date is None or p.start_date <= local_day]
        out[Project] += projects
        ids = {p.id for p in projects}
        out[ProjectMilestone] += [m for m in w.milestones if m.project_id in ids]
        for p in w.prs:
            if p.created_at > at:
                continue
            if p.merged_at is not None and p.merged_at > at:  # still open at `at`: last seen activity is a review
                seen = [r.submitted_at for r in w.reviews if r.pr_id == p.id and r.submitted_at <= at]
                p = p.model_copy(update={"merged_at": None, "merge_commit_sha": None,
                                         "updated_at": max([p.created_at, *seen])})
            out[PullRequest].append(p)
        out[PrReview] += [r for r in w.reviews if r.submitted_at <= at]
        out[Deploy] += [d for d in w.deploys if d.at <= at]
        out[State] += w.states
        out[Label] += w.labels
        out[TeamSettings] += [w.settings] if w.settings else []
        out[LinearUser] += w.users
    return out


# ------------------------------------------------------------------ building


@dataclass
class Draft:
    created: datetime
    creator: str  # person id
    assignee: str | None
    state: str  # initial stored state suffix
    estimate: float | None
    cycle: str | None  # stored cycle id (when no cycle event rewrites it)
    labels: list[str]
    changes: list[tuple[datetime, str, object, object, str | None]]  # at, kind, from, to, actor person id
    comment: datetime | None = None
    project_id: str | None = None
    milestone_id: str | None = None
    sort_order: float | None = None


class _Ctx:
    def __init__(self, story: TeamStory, seed: int, now: datetime):
        self.story, self.seed, self.now = story, seed, now
        self.tz = DEMO_TZ
        self.zone = ZoneInfo(self.tz)
        self.today = now.astimezone(self.zone).date()
        self.t0 = history_start(now, self.tz).astimezone(UTC)
        self.monday0 = history_start(now, self.tz).date()
        self.week_now = (self.today - timedelta(days=self.today.weekday()) - self.monday0).days // 7
        count = self.week_now // 2 + 2  # through the cycle after the one holding now
        self.cycles = [Cycle(id=f"cyc-{story.key.lower()}-{n}", team_id=story.team_id, number=n,
                             starts_at=self.at(self.monday0 + timedelta(weeks=2 * (n - 1))),
                             ends_at=self.at(self.monday0 + timedelta(weeks=2 * n)))
                       for n in range(1, count + 1)]

    def at(self, d: date, hour: int = 0, minute: int = 0) -> datetime:
        return _local(d, self.tz, hour, minute).astimezone(UTC)

    def cycle_index(self, t: datetime) -> int | None:
        if t < self.t0:
            return None
        days = (t.astimezone(self.zone).date() - self.monday0).days
        return min(days // 14, len(self.cycles) - 1)

    def recent(self, weeks_ago: int) -> bool:
        return weeks_ago <= self.story.recent_weeks

    def pick(self, base: float, recent: float, weeks_ago: int) -> float:
        return recent if self.recent(weeks_ago) else base

    def working_time(self, rng: random.Random, week: int) -> datetime:
        day = self.monday0 + timedelta(weeks=week, days=rng.randrange(5))
        return self.at(day, rng.randint(9, 17), rng.randrange(60))


def _weekly_done(ctx: _Ctx, p: PersonStory, week: int, rng: random.Random) -> int:
    ago = ctx.week_now - week  # 1 = the last closed week
    team_start = ctx.today - timedelta(days=p.joined_days_ago)
    wstart = ctx.monday0 + timedelta(weeks=week)
    if p.role == "slipping":
        return rng.choice([0, 1, 1, 1]) if ago <= 4 else rng.choice([2, 3, 3, 4])
    if p.role == "stuck":
        return 0 if ago <= 3 else poisson(rng, p.rate)
    if p.role == "joiner":
        if wstart + timedelta(days=7) <= team_start:
            return 0
        weeks_in = max(0, (wstart - team_start).days / 7)
        return poisson(rng, p.rate * min(1.0, 0.25 + 0.75 * weeks_in / 13))
    if p.role == "long_leave":
        lo, hi = ctx.today + timedelta(days=LONG_LEAVE_DAYS[0]), ctx.today + timedelta(days=LONG_LEAVE_DAYS[1])
        if wstart <= hi and wstart + timedelta(days=6) >= lo:
            return 0
    return poisson(rng, p.rate)


def _points(ctx: _Ctx, rng: random.Random, p: PersonStory, ago: int) -> float | None:
    if ctx.story.estimates == "none":
        return None
    if p.role == "slipping":
        return float(rng.choice([1, 2] if ago <= 4 else [2, 3]))
    return float(rng.choices(list(POINTS), weights=list(POINTS.values()))[0])


def _labels(rng: random.Random) -> list[str]:
    return [rng.choices([n for n, _ in WORK_LABELS], weights=[w for _, w in WORK_LABELS])[0]]


def _done_draft(ctx: _Ctx, rng: random.Random, p: PersonStory, week: int, creator_pool: list[str]) -> Draft:
    s = ctx.story
    ago = ctx.week_now - week
    done = ctx.working_time(rng, week)
    ct = min(15.0, max(0.25, rng.lognormvariate(math.log(ctx.pick(s.cycle_days, s.recent_cycle_days, ago)), 0.5)))
    start = max(done - timedelta(days=ct), ctx.t0 + timedelta(hours=1))
    home = ctx.cycle_index(start)
    cycle = ctx.cycles[home]
    estimate = _points(ctx, rng, p, ago)
    mid = ctx.pick(s.mid_cycle_adds, s.recent_mid_cycle_adds, ago)
    carry = ctx.pick(s.carryover, s.recent_carryover, ago)
    roll = rng.random()
    changes: list[tuple[datetime, str, object, object, str | None]] = []
    cycle_id: str | None = cycle.id
    if roll < mid:
        created = min(max(start - timedelta(hours=rng.uniform(2, 48)), cycle.starts_at + timedelta(minutes=10)),
                      start - timedelta(minutes=5))
        changes.append((created + timedelta(hours=1), "cycle", None, cycle.id, None))
        cycle_id = None
    elif roll < mid + carry and home > 0:
        prev = ctx.cycles[home - 1]
        if start >= cycle.starts_at:
            start = cycle.starts_at - timedelta(days=rng.uniform(0.5, 2))
        created = prev.starts_at - timedelta(days=3)
        changes.append((prev.ends_at + timedelta(hours=1), "cycle", prev.id, cycle.id, None))
        cycle_id = prev.id
    else:
        created = cycle.starts_at - timedelta(days=3)
    waiting_at = start + (done - start) * ACTIVE_SHARE
    changes += [(start, "state", "todo", "in-progress", p.id), (waiting_at, "state", "in-progress", "in-review", p.id),
                (done, "state", "in-review", "done", p.id)]
    if estimate is not None and rng.random() < 0.05:
        new = float(rng.choice([v for v in FIB if v != estimate]))
        changes.append((start + (done - start) * rng.uniform(0.1, 0.9), "estimate", estimate, new, p.id))
    comment = start + (done - start) * rng.random() if rng.random() < 0.30 else None
    creator = rng.choice(creator_pool)
    changes.append((created, "assignee", None, f"lin-{p.id}", creator))
    return Draft(created=created, creator=creator, assignee=p.id, state="todo", estimate=estimate,
                  cycle=cycle_id, labels=_labels(rng), changes=changes, comment=comment)


def _working_days_back(ctx: _Ctx, n: int) -> date:
    d = ctx.today
    while n > 0:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def _open_drafts(ctx: _Ctx, rng: random.Random, creator_pool: list[str]) -> list[Draft]:
    s, now = ctx.story, ctx.now
    drafts: list[Draft] = []
    current = ctx.cycles[ctx.cycle_index(now)]
    lo, hi = ctx.today + timedelta(days=LONG_LEAVE_DAYS[0]), ctx.today + timedelta(days=LONG_LEAVE_DAYS[1])
    for p in s.people:
        if p.role == "long_leave" and lo <= ctx.today <= hi:
            continue
        for _n in range(rng.randint(1, 2)):  # the stuck person's long-running issue comes from add_stuck_issue
            day = _working_days_back(ctx, rng.randint(0, 3))
            start = ctx.at(day, rng.randint(9, 17), rng.randrange(60))
            if start > now - timedelta(hours=1):
                start = now - timedelta(hours=rng.uniform(1, 4))
            home = ctx.cycles[ctx.cycle_index(start)]
            created = min(home.starts_at - timedelta(days=3), start - timedelta(days=1))
            changes: list[tuple[datetime, str, object, object, str | None]] = [
                (start, "state", "todo", "in-progress", p.id), (created, "assignee", None, f"lin-{p.id}", rng.choice(creator_pool))]
            state = "in-progress"
            if now - start > timedelta(days=2) and rng.random() < 0.3:
                changes.append((start + (now - start) * ACTIVE_SHARE, "state", "in-progress", "in-review", p.id))
            est = None if s.estimates == "none" else float(rng.choices(list(POINTS), weights=list(POINTS.values()))[0])
            drafts.append(Draft(created=created, creator=changes[1][4], assignee=p.id, state=state, estimate=est,
                                 cycle=home.id, labels=_labels(rng), changes=changes))
    for _ in range(10):  # Todo in the current cycle
        who = rng.choice(creator_pool) if rng.random() < 0.7 else None
        created = current.starts_at - timedelta(days=3)
        est = None if s.estimates == "none" else float(rng.choices(list(POINTS), weights=list(POINTS.values()))[0])
        drafts.append(Draft(created=created, creator=rng.choice(creator_pool), assignee=who, state="todo",
                             estimate=est, cycle=current.id, labels=_labels(rng),
                             changes=[(created, "assignee", None, f"lin-{who}", rng.choice(creator_pool))] if who else []))
    stale = s.stale_tickets
    for n in range(8):  # Backlog
        age = rng.uniform(90, 250) if n < stale else rng.uniform(2, 60)
        drafts.append(Draft(created=now - timedelta(days=age, hours=rng.uniform(0, 8)), creator=rng.choice(creator_pool),
                             assignee=None, state="backlog", estimate=None, cycle=None, labels=_labels(rng), changes=[]))
    for _ in range(3):  # Canceled, spread over the year
        week = rng.randrange(0, ctx.week_now - 1)
        created = ctx.working_time(rng, week)
        who = rng.choice([p.id for p in s.people])
        closed = created + timedelta(days=rng.uniform(2, 20))
        drafts.append(Draft(created=created, creator=who, assignee=who, state="todo", estimate=None, cycle=None,
                             labels=_labels(rng),
                             changes=[(created, "assignee", None, f"lin-{who}", who), (closed, "state", "todo", "canceled", who)]))
    return drafts


def build_team(story: TeamStory, seed: int, now: datetime) -> TeamWorld:
    ctx = _Ctx(story, seed, now)
    team = team_config(story, ctx.today)
    key = story.key.lower()
    world = TeamWorld(story=story, team=team, today=ctx.today, start=history_start(now, ctx.tz), cycles=ctx.cycles, now=now)
    from em.demo.github import add_github  # github and projects build on this module's drafts
    from em.demo.projects import add_projects, add_stuck_issue

    ids = [p.id for p in story.people]
    drafts: list[Draft] = []
    for p in story.people:
        rng = rng_for(seed, story.key, p.id)
        for week in range(ctx.week_now):
            for _ in range(_weekly_done(ctx, p, week, rng)):
                drafts.append(_done_draft(ctx, rng, p, week, ids))
    drafts += _open_drafts(ctx, rng_for(seed, story.key, "open"), ids)

    drafts.sort(key=lambda d: (d.created, d.assignee or "", d.state))
    for d in drafts:
        add_draft(world, d, rng_for(seed, story.key, f"{key}-{len(world.issues) + 1}"))
    add_projects(world, rng_for(seed, story.key, "projects"), now)
    add_stuck_issue(world, rng_for(seed, story.key, "stuck"), now)
    add_github(world, rng_for(seed, story.key, "github"), now)
    world.states = [State(id=_state_id(story, s), team_id=story.team_id, name=v[0], type=v[1]) for s, v in STATES.items()]
    world.labels = [Label(id=f"{key}-label-{n.lower().replace(' ', '-')}", name=n, team_id=story.team_id) for n in LABELS]
    world.settings = TeamSettings(id=story.team_id, estimation_type="notUsed" if story.estimates == "none" else "fibonacci",
                                  cycles_enabled=True, cycle_duration_weeks=2)
    world.users = [LinearUser(id=f"lin-{p.id}", name=p.name, email=f"{p.id}@demo.invalid") for p in story.people]
    return world


def add_draft(world: TeamWorld, d: Draft, title_rng: random.Random) -> Issue:
    """Turn a draft into the next numbered issue, its events and comment. The issue's final fields
    come from `issue_as_of` at the world's `now`, the one path for every issue."""
    story, team = world.story, world.team
    n = len(world.issues) + 1
    iid, ikey = f"{story.key.lower()}-{n}", f"{story.key}-{n}"
    out_events = []
    for j, (when, kind, frm, to, actor) in enumerate(sorted(d.changes, key=lambda c: c[0])):
        if kind == "state":
            frm, to = _state_id(story, frm), _state_id(story, to)
        out_events.append(IssueEvent(id=f"{iid}:h{j:02d}:{kind}", issue_id=iid, at=when, kind=kind,
                                     from_value=frm, to_value=to,
                                     actor_id=None if actor is None else (f"lin-{actor}" if not str(actor).startswith("lin-") else actor)))
    base = Issue(id=iid, key=ikey, team_id=story.team_id, title=_title(title_rng),
                 url=f"https://linear.app/demo-org/issue/{ikey}", project_id=d.project_id,
                 project_milestone_id=d.milestone_id, sort_order=d.sort_order,
                 cycle_id=d.cycle, estimate=d.estimate, priority=None, labels=d.labels,
                 creator_id=f"lin-{d.creator}", state_id=_state_id(story, d.state), created_at=d.created,
                 updated_at=d.created)
    issue = issue_as_of(base, out_events, world.now, team)
    assert issue is not None
    world.issues.append(issue)
    world.events += out_events
    if d.comment is not None and d.assignee:
        world.comments.append(IssueComment(id=f"{iid}:c01", issue_id=iid, author_id=f"lin-{d.assignee}", created_at=d.comment))
    return issue


def _title(rng: random.Random) -> str:
    return f"{rng.choice(VERBS)} {rng.choice(NOUNS)}"
