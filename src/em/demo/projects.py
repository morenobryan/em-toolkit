"""Projects, MVP milestones, project issues and the stuck issue of a team world.

Each project's issues are created inside it and never move, so `project_id` is set at creation
and the as-of replay needs no project events. Every project issue still gets the events that
Task-3 issues get (assignee, state, cycle), so it rewinds correctly in the weekly snapshots."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from em.demo.stories import ProjectStory
from em.demo.world import (
    ACTIVE_SHARE, FIB, POINTS, Draft, TeamWorld, _labels, add_draft, rng_for,
)
from em.model import Project, ProjectMilestone
from em.plan.config import TrackedProject

ELIGIBLE_ROLES = ("steady", "strong", "after_hours")  # never the slipping, stuck, joiner or leave person
DONE_DAYS = (2, 3, 4)  # Wednesday to Friday: after the Tuesday additions
COMPLETED_NAMES = ("Beacon Rollout", "Cedar Cleanup", "Delta Rewrite", "Ember Import")
COMPLETED_ISSUES, COMPLETED_WEEKS, COMPLETED_GAP = 12, 8, 14  # done over 8 weeks, ending 14+ weeks ago
IN_PROGRESS_OPEN = 2


class _Plan:
    """One project's scope as a list of issue slots, filled by `_simulate`."""

    def __init__(self, world: TeamWorld, rng: random.Random):
        self.w, self.rng = world, rng
        self.zone = ZoneInfo(world.team.timezone)
        self.monday0 = world.start.date()
        self.week_now = (world.today - timedelta(days=world.today.weekday()) - self.monday0).days // 7
        self.ids = [p.id for p in world.story.people]
        self.eligible = [p.id for p in world.story.people if p.role in ELIGIBLE_ROLES]
        self.turn = 0

    def at(self, week: int, day: int, hour: int, minute: int = 0) -> datetime:
        d = self.monday0 + timedelta(weeks=week, days=day)
        return datetime.combine(d, datetime.min.time().replace(hour=hour, minute=minute), tzinfo=self.zone).astimezone(UTC)

    def cycle_id(self, t: datetime) -> str:
        days = (t.astimezone(self.zone).date() - self.monday0).days
        return self.w.cycles[min(days // 14, len(self.w.cycles) - 1)].id

    def next_person(self) -> str:
        who = self.eligible[self.turn % len(self.eligible)]
        self.turn += 1
        return who

    def estimate(self) -> float | None:
        if self.w.story.estimates == "none":
            return None
        return float(self.rng.choices(list(POINTS), weights=list(POINTS.values()))[0])

    def base(self, created: datetime, project_id: str, order: int) -> Draft:
        return Draft(created=created, creator=self.rng.choice(self.ids), assignee=None, state="todo",
                     estimate=self.estimate(), cycle=None, labels=_labels(self.rng), changes=[],
                     project_id=project_id, sort_order=float(order))

    def done_issue(self, d: Draft, week: int) -> None:
        """Complete the draft in `week`: assigned, started (not before creation), reviewed, done."""
        s, rng = self.w.story, self.rng
        who = self.next_person()
        done = self.at(week, rng.choice(DONE_DAYS), rng.randint(9, 17), rng.randrange(60))
        ago = self.week_now - week
        ct = min(15.0, max(0.25, rng.lognormvariate(
            math.log(s.recent_cycle_days if ago <= s.recent_weeks else s.cycle_days), 0.5)))
        start = max(done - timedelta(days=ct), d.created + timedelta(hours=1))
        waiting = start + (done - start) * ACTIVE_SHARE
        d.assignee = who
        d.changes += [(start - timedelta(minutes=5), "assignee", None, f"lin-{who}", d.creator),
                      (start, "state", "todo", "in-progress", who),
                      (start + timedelta(minutes=1), "cycle", None, self.cycle_id(start), None),
                      (waiting, "state", "in-progress", "in-review", who),
                      (done, "state", "in-review", "done", who)]
        if d.estimate is not None and rng.random() < 0.05:
            d.changes.append((start + (done - start) * rng.uniform(0.1, 0.9), "estimate", d.estimate,
                              float(rng.choice([v for v in FIB if v != d.estimate])), who))
        if rng.random() < 0.30:
            d.comment = start + (done - start) * rng.random()

    def open_issue(self, d: Draft, in_progress: bool, now: datetime) -> None:
        if not in_progress:
            return
        rng = self.rng
        who = self.next_person()
        day = self.w.today - timedelta(days=rng.randint(1, 3))
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        start = max(datetime.combine(day, datetime.min.time().replace(hour=rng.randint(9, 17), minute=rng.randrange(60)),
                                     tzinfo=self.zone).astimezone(UTC), d.created + timedelta(hours=1))
        start = min(start, now - timedelta(hours=1))
        d.assignee, d.state = who, "todo"
        d.changes += [(start - timedelta(minutes=5), "assignee", None, f"lin-{who}", d.creator),
                      (start, "state", "todo", "in-progress", who),
                      (start + timedelta(minutes=1), "cycle", None, self.cycle_id(start), None)]

    def simulate(self, project_id: str, start_week: int, initial: int, weeks: dict[int, tuple[int, int]],
                 keep_open: bool, now: datetime) -> tuple[list[Draft], list[Draft]]:
        """Create `initial` issues at the start, then per week its additions (Tuesday) and completions
        (the oldest open issues). Returns (done drafts, open drafts), each in creation order."""
        drafts: list[Draft] = []

        def create(created: datetime) -> Draft:
            d = self.base(created, project_id, len(drafts) + 1)
            drafts.append(d)
            return d

        for n in range(initial):
            create(self.at(start_week, 0, 10, n % 60))
        done: list[Draft] = []
        for week in sorted(weeks):
            added, finished = weeks[week]
            for n in range(added):
                create(self.at(week, 1, 11, n))
            open_now = [d for d in drafts if d not in done]
            for d in open_now[:finished]:
                self.done_issue(d, week)
                done.append(d)
        still_open = [d for d in drafts if d not in done]
        if keep_open:
            for n, d in enumerate(still_open):
                self.open_issue(d, n < IN_PROGRESS_OPEN, now)
        return done, still_open


def _story_weeks(plan: _Plan, ps: ProjectStory, start_week: int) -> dict[int, tuple[int, int]]:
    recent = plan.w.story.recent_weeks
    return {w: (ps.added_per_week if plan.week_now - w <= recent else ps.added_per_week_early, ps.done_per_week)
            for w in range(start_week + 1, plan.week_now)}


def add_projects(world: TeamWorld, rng: random.Random, now: datetime) -> None:
    plan = _Plan(world, rng)
    story = world.story
    for ps in story.projects:
        start_week = plan.week_now - ps.started_weeks_ago
        weeks = _story_weeks(plan, ps, start_week)
        initial = ps.open_at_now + sum(d for _, d in weeks.values()) - sum(a for a, _ in weeks.values())
        start_day = plan.monday0 + timedelta(weeks=start_week)
        target = world.today + timedelta(weeks=ps.target_weeks_ahead)
        done, open_ = plan.simulate(ps.id, start_week, initial, weeks, True, now)
        if ps.kind == "fixed_date":
            mid = f"ms-{ps.id}-mvp"
            world.milestones.append(ProjectMilestone(id=mid, project_id=ps.id, name="MVP", target_date=target, sort_order=1.0))
            for d in [*open_[:ps.mvp_open or 0], *done[::3]]:
                d.milestone_id = mid
        for d in sorted([*done, *open_], key=lambda d: d.sort_order or 0):
            add_draft(world, d, rng)
        world.projects.append(Project(id=ps.id, name=ps.name, status="started", target_date=target, start_date=start_day,
                                      lead_id=f"lin-{ps.lead}" if ps.lead else None,
                                      url=f"https://linear.app/demo-org/project/{ps.id}"))
    for k in range(story.completed_projects):
        pid = f"proj-{story.key.lower()}-done-{k + 1}"
        end_week = plan.week_now - COMPLETED_GAP - 10 * k
        start_week = end_week - COMPLETED_WEEKS
        weeks = {start_week + w: (1 if w in (2, 4) else 0, 2 if w % 2 else 1) for w in range(1, COMPLETED_WEEKS + 1)}
        done, _ = plan.simulate(pid, start_week, COMPLETED_ISSUES - 2, weeks, False, now)
        for d in done:
            add_draft(world, d, rng)
        world.projects.append(Project(
            id=pid, name=COMPLETED_NAMES[k % len(COMPLETED_NAMES)], status="completed",
            start_date=plan.monday0 + timedelta(weeks=start_week),
            target_date=plan.monday0 + timedelta(weeks=end_week, days=4),
            lead_id=f"lin-{rng.choice(plan.ids)}", url=f"https://linear.app/demo-org/project/{pid}"))


def add_stuck_issue(world: TeamWorld, rng: random.Random, now: datetime) -> None:
    """One issue In Progress for 16+ days with nothing since: no later event, comment or PR."""
    who = next((p for p in world.story.people if p.role == "stuck"), None)
    if who is None:
        return
    zone = ZoneInfo(world.team.timezone)
    day = world.today - timedelta(days=16)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    start = datetime.combine(day, datetime.min.time().replace(hour=10), tzinfo=zone).astimezone(UTC)
    days = (day - world.start.date()).days
    cycle = world.cycles[min(days // 14, len(world.cycles) - 1)]
    est = None if world.story.estimates == "none" else float(rng.choices(list(POINTS), weights=list(POINTS.values()))[0])
    d = Draft(created=start, creator=who.id, assignee=who.id, state="todo", estimate=est, cycle=cycle.id,
              labels=_labels(rng), changes=[(start, "assignee", None, f"lin-{who.id}", who.id),
                                             (start, "state", "todo", "in-progress", who.id)])
    world.stuck_issue_key = add_draft(world, d, rng).key


def tracked_projects(world: TeamWorld) -> list[TrackedProject]:
    return [TrackedProject(linear_project_id=ps.id, kind=ps.kind, target=world.today + timedelta(weeks=ps.target_weeks_ahead),
                           mvp_milestone=None, unit=ps.unit, team=world.team.key)
            for ps in world.story.projects]
