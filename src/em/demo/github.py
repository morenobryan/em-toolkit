"""Pull requests, reviews, deploys and incidents of a team world.

Everything here hangs off the issues `build_team` already wrote: a done issue usually has a merged
PR, a work-in-progress issue sometimes an open one. A PR's timestamps are placed in working hours,
or (with the author's after-hours probability) in the evening or on a Saturday. When a review lands
later than the issue's original done time, the PR merges after it and the issue's done event moves
to an hour after the merge, so the issue and its PR always agree."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha1
from zoneinfo import ZoneInfo

from em.demo.world import Draft, TeamWorld, _state_id, add_draft, issue_as_of
from em.model import Deploy, Issue, IssueEvent, PrReview, PullRequest, Relation

WORK_START, WORK_END = 9, 18  # inside the metrics' default 8-19 working day
UNREVIEWED = 0.05
COMMENTED_FIRST = 0.2
DONE_SHARE = 0.9
WIP_SHARE = 0.5
SATURDAY_SHARE = 0.2
DEPLOY_HOUR = 16
HOUR = timedelta(hours=1)


def merge_sha(repo: str, number: int) -> str:
    return sha1(f"{repo}#{number}:merge".encode()).hexdigest()


def _sha(text: str) -> str:
    return sha1(text.encode()).hexdigest()


@dataclass
class _Plan:
    issue: Issue
    author: str  # person id
    created: datetime
    reviews: list[datetime]
    merged: datetime | None
    done: datetime | None  # the issue's new done time when it moved
    reviewer_ids: list[str]
    states: list[str]


class _Clock:
    def __init__(self, world: TeamWorld):
        self.zone = ZoneInfo(world.team.timezone)
        self.now = world.now

    def at(self, d: date, hour: int = 0, minute: int = 0) -> datetime:
        return datetime.combine(d, datetime.min.time().replace(hour=hour, minute=minute), tzinfo=self.zone).astimezone(UTC)

    def next_working_day(self, d: date) -> date:
        d += timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        return d

    def snap(self, t: datetime) -> datetime:
        """The first moment at or after `t` inside working hours."""
        local = t.astimezone(self.zone)
        if local.weekday() >= 5:
            return self.at(self.next_working_day(local.date() - timedelta(days=local.weekday() - 4)), WORK_START, local.minute)
        if local.hour < WORK_START:
            return self.at(local.date(), WORK_START, local.minute)
        if local.hour >= WORK_END:
            return self.at(self.next_working_day(local.date()), WORK_START, local.minute)
        return t

    def evening(self, t: datetime, rng: random.Random) -> datetime:
        minute = rng.randrange(20 * 60, 23 * 60)
        return self.at(t.astimezone(self.zone).date(), minute // 60, minute % 60)

    def saturday(self, t: datetime) -> datetime:
        d = t.astimezone(self.zone).date()
        return self.at(d + timedelta(days=5 - d.weekday()) if d.weekday() < 5 else d, 11)


def _place(clock: _Clock, times: list[datetime], after_hours: bool, rng: random.Random) -> list[datetime]:
    """Move ascending `times` into working hours, or into the evening / a Saturday, keeping the order strict."""
    if after_hours:
        style = rng.random() < SATURDAY_SHARE
        out = [clock.saturday(t) if style else clock.evening(t, rng) for t in times]
    else:
        out = [clock.snap(t) for t in times]
    for i in range(1, len(out)):
        if out[i] <= out[i - 1]:
            bumped = out[i - 1] + timedelta(minutes=rng.randint(10, 50))
            out[i] = bumped if after_hours else clock.snap(bumped)
    return out


def _login(person_id: str) -> str:
    return f"{person_id}-demo"


def _body_fields(rng: random.Random) -> tuple[int, int]:
    additions = int(rng.lognormvariate(math.log(80), 0.9)) + 3
    return additions, int(additions * rng.uniform(0.1, 0.6))


def _plans(world: TeamWorld, rng: random.Random, clock: _Clock) -> list[_Plan]:
    story, now = world.story, world.now
    people = {f"lin-{p.id}": p for p in story.people}
    week_now = (world.today - timedelta(days=world.today.weekday()) - world.start.date()).days // 7
    plans: list[_Plan] = []
    for issue in world.issues:
        person = people.get(issue.assignee_id or "")
        if person is None or issue.key == world.stuck_issue_key or issue.started_at is None:
            continue
        category = world.team.workflow.states.get(issue.state_id)
        done = issue.completed_at
        if done is None and category not in ("active", "waiting"):
            continue
        if rng.random() >= (DONE_SHARE if done else WIP_SHARE):
            continue
        anchor = done or now
        ago = week_now - (anchor.astimezone(clock.zone).date() - world.start.date()).days // 7
        recent = ago <= story.recent_weeks
        review_h = rng.lognormvariate(math.log(story.recent_review_hours if recent else story.review_hours), 0.6)
        after = rng.random() < (person.after_hours if person.after_hours is not None
                                else story.recent_after_hours if recent else story.after_hours)
        unreviewed, commented = rng.random() < UNREVIEWED, rng.random() < COMMENTED_FIRST
        if done:
            created = issue.started_at + (done - issue.started_at) * 0.25
            merged0 = done - HOUR
        else:
            created = issue.started_at + timedelta(hours=rng.uniform(1, 6))
            merged0 = None
        r1 = created + timedelta(hours=review_h)
        reviews: list[datetime] = []
        if not unreviewed:
            reviews = [r1, r1 + 2 * HOUR] if commented else [r1]
        if merged0 is not None and reviews and merged0 < reviews[-1] + HOUR:
            merged0 = reviews[-1] + HOUR
        if merged0 is None:
            reviews = [t for t in reviews if t < now]
            reviews = reviews[:1]  # an open PR has at most a first comment
        times = _place(clock, [created, *reviews] + ([merged0] if merged0 is not None else []), after, rng)
        merged = times.pop() if merged0 is not None else None
        created, reviews = times[0], times[1:]
        new_done = None
        if merged is not None:
            new_done = max(done, merged + HOUR)
            if new_done > now:  # too close to now to move: plain times, issue untouched
                merged = done - HOUR
                span = merged - created
                reviews = ([created + span * 0.4, created + span * 0.6] if commented else [created + span * 0.5]) if reviews else []
                new_done = done
        elif created > now - timedelta(minutes=30):
            continue
        else:
            reviews = [t for t in reviews if t < now]
        others = [p.id for p in story.people if p.id != person.id]
        plans.append(_Plan(issue=issue, author=person.id, created=created, reviews=reviews, merged=merged,
                           done=new_done if new_done != done else None,
                           reviewer_ids=[rng.choice(others) for _ in reviews],
                           states=["COMMENTED", "APPROVED"] if commented and len(reviews) == 2 else
                           ["COMMENTED" if merged is None else "APPROVED"] * len(reviews)))
    return plans


def add_github(world: TeamWorld, rng: random.Random, now: datetime) -> None:
    clock = _Clock(world)
    repo = world.story.repo
    plans = sorted(_plans(world, rng, clock), key=lambda p: (p.created, p.issue.id))
    by_issue: dict[str, list[int]] = {}
    for number, plan in enumerate(plans, start=1):
        issue = plan.issue
        additions, deletions = _body_fields(rng)
        pr = PullRequest(
            id=f"{repo}#{number}", repo=repo, number=number, author=_login(plan.author),
            title=f"{issue.key} {issue.title}", body=f"Closes {issue.key}.",
            head_ref=f"{plan.author}/{issue.key.lower()}", created_at=plan.created,
            first_commit_at=plan.created - 2 * HOUR, merged_at=plan.merged,
            merge_commit_sha=merge_sha(repo, number) if plan.merged else None,
            additions=additions, deletions=deletions, linear_keys=[issue.key],
            files=[f"src/{issue.key.lower()}.py"], updated_at=plan.merged or plan.created)
        world.prs.append(pr)
        for k, (when, who, state) in enumerate(zip(plan.reviews, plan.reviewer_ids, plan.states), start=1):
            world.reviews.append(PrReview(id=f"{pr.id}:r{k}", pr_id=pr.id, author=_login(who), state=state, submitted_at=when))
        by_issue.setdefault(issue.id, []).append(number)
    _refresh_issues(world, plans, by_issue)
    _add_deploys(world, clock)
    _add_incidents(world, rng, clock)


def _refresh_issues(world: TeamWorld, plans: list[_Plan], numbers: dict[str, list[int]]) -> None:
    """Move done events that the review pushed, and link each issue to its PR."""
    done_id = _state_id(world.story, "done")
    moved = {p.issue.id: p.done for p in plans if p.done is not None}
    world.events = [e.model_copy(update={"at": moved[e.issue_id]})
                    if e.issue_id in moved and e.kind == "state" and e.to_value == done_id else e
                    for e in world.events]
    events: dict[str, list[IssueEvent]] = {}
    for e in world.events:
        events.setdefault(e.issue_id, []).append(e)
    repo = world.story.repo
    for idx, issue in enumerate(world.issues):
        if issue.id not in numbers:
            continue
        urls = [f"https://github.com/{repo}/pull/{n}" for n in numbers[issue.id]]
        view = issue_as_of(issue, events.get(issue.id, []), world.now, world.team)
        world.issues[idx] = view.model_copy(update={"pr_urls": urls})


def _add_deploys(world: TeamWorld, clock: _Clock) -> None:
    story, repo = world.story, world.story.repo
    week_now = (world.today - timedelta(days=world.today.weekday()) - world.start.date()).days // 7
    n_per = story.deploys_per_week
    slots = [(2 * k + 1) * 5 // (2 * n_per) for k in range(n_per)]
    merged = sorted((p for p in world.prs if p.merged_at), key=lambda p: p.merged_at)
    previous: datetime | None = None
    number = 0
    for week in range(week_now + 1):
        monday = world.start.date() + timedelta(weeks=week)
        seen: dict[int, int] = {}
        for day in slots:
            dup = seen[day] = seen.get(day, -1) + 1
            at = clock.at(monday + timedelta(days=day), DEPLOY_HOUR, 30 * dup)
            if at > world.now:
                continue
            number += 1
            baseline = previous is None
            shas = [] if baseline else [p.merge_commit_sha for p in merged if previous < p.merged_at <= at]
            world.deploys.append(Deploy(
                id=f"{repo}:dep-{number}", repo=repo, sha=_sha(f"{repo}:dep-{number}"), at=at, environment="production",
                source="deployments", status="success", baseline=baseline,
                commit_shas=[] if baseline else [*shas, _sha(f"{repo}:direct-{number}")]))
            previous = at


def _add_incidents(world: TeamWorld, rng: random.Random, clock: _Clock) -> None:
    story = world.story
    week_now = (world.today - timedelta(days=world.today.weekday()) - world.start.date()).days // 7
    steady = [p.id for p in story.people if p.role == "steady"]
    key_of = {p.merge_commit_sha: p.linear_keys[0] for p in world.prs if p.merge_commit_sha}
    issue_id = {i.key: i.id for i in world.issues}

    def pick(week: int) -> tuple[Deploy, str] | None:
        lo, hi = clock.at(world.start.date() + timedelta(weeks=week)), clock.at(world.start.date() + timedelta(weeks=week + 1))
        options = [(d, s) for d in world.deploys if lo <= d.at < hi and not d.baseline for s in d.commit_shas if s in key_of]
        return rng.choice(options) if options else None

    forced = [week_now - 1] if story.quiet_incident_weeks == 0 and story.incidents else []
    pool = list(range(1, week_now - max(story.quiet_incident_weeks, 1)))
    weeks = forced + sorted(rng.sample(pool, min(len(pool), story.incidents - len(forced))))
    for week in weeks:
        found = pick(week)
        if found is None:
            continue
        deploy, sha = found
        created = deploy.at + timedelta(hours=rng.uniform(2, 6))
        done = created + timedelta(hours=rng.uniform(3, 20))
        if done > world.now:
            continue
        who = rng.choice(steady)
        d = Draft(created=created, creator=who, assignee=who, state="todo", estimate=None, cycle=None,
                  labels=["incident", "Bug"],
                  changes=[(created, "assignee", None, f"lin-{who}", who),
                           (created + timedelta(hours=rng.uniform(0.2, 1)), "state", "todo", "in-progress", who),
                           (done, "state", "in-progress", "done", who)])
        issue = add_draft(world, d, rng)
        world.issues[-1] = issue.model_copy(update={
            "title": f"Incident: {issue.title}",
            "relations": [Relation(type="related", issue_id=issue_id[key_of[sha]])]})
