"""Plain per-person facts for 1:1 prep: the last N closed weeks vs the person's own
previous M weeks. No signals, colours or ranking (per-person signals are a later project)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from em.config import Person
from em.metrics.attribution import is_bot, same_login, team_prs
from em.metrics.rows import ComputeContext
from em.periods import Period
from em.stats.summary import median
from em.team import local_dates, members_on, ramp_weight

FactId = Literal["items_completed", "prs_merged", "reviews_given", "cycle_time_days"]


class Fact(BaseModel):
    id: FactId
    current: float | None
    previous_median: float | None
    n_current: int
    n_previous: int
    order: int = 0  # 1 = largest relative change against the person's own history


class PersonFacts(BaseModel):
    person_id: str
    status: Literal["ok", "not_configured", "not_member"]
    ramping: bool
    current_weeks: list[str]
    previous_weeks: list[str]
    facts: list[Fact]


def rank_facts(facts: list[Fact]) -> list[Fact]:
    """Set `order` (1-based): |current - previous_median| / previous_median descending; facts with
    no current value or a missing/zero previous median rank last; ties broken by fact id.
    The ratio is used for ordering only and is never exposed."""
    def key(f: Fact):
        if f.current is None or not f.previous_median:
            return (1, 0.0, f.id)
        return (0, -abs(f.current - f.previous_median) / f.previous_median, f.id)
    ranked = sorted(facts, key=key)
    return [f.model_copy(update={"order": i}) for f in facts for i, r in enumerate(ranked, 1) if r.id == f.id]


def _find(ctx: ComputeContext, person_id: str) -> Person:
    for p in ctx.team.people:
        if p.id == person_id:
            return p
    raise KeyError(f"unknown person: {person_id}")


def _in(t: datetime | None, w: Period) -> bool:
    return t is not None and w.start <= t < w.end


def _count_fact(fid: FactId, times: list[datetime], cur: list[Period], prev: list[Period]) -> Fact:
    """Per-week counts: mean over the current weeks, median of the previous weeks."""
    def counts(weeks: list[Period]) -> list[float]:
        return [float(sum(1 for t in times if _in(t, w))) for w in weeks]
    c, p = counts(cur), counts(prev)
    return Fact(id=fid, current=sum(c) / len(c) if c else None, previous_median=median(p),
                n_current=len(c), n_previous=len(p))


def _cycle_fact(items: list[tuple[datetime, float]], cur: list[Period], prev: list[Period]) -> Fact:
    def cts(weeks: list[Period]) -> list[float]:
        return [ct for done, ct in items if any(_in(done, w) for w in weeks)]
    c, p = cts(cur), cts(prev)
    return Fact(id="cycle_time_days", current=median(c), previous_median=median(p),
                n_current=len(c), n_previous=len(p))


def person_facts(ctx: ComputeContext, person_id: str, current_weeks: int = 4,
                 previous_weeks: int = 8) -> PersonFacts:
    """Facts for one person. Raises KeyError for a person not in the team config.
    `facts` is empty unless `status` is "ok".

    Weeks are `ctx.weeks` that have closed (end <= now). A week counts only when the
    person was on the team from its first local day (team_start <= week start), so
    partial joining weeks and weeks before team_start are left out of both windows."""
    team = ctx.team
    person = _find(ctx, person_id)
    tz = team.timezone
    closed = [w for w in ctx.weeks if w.end <= ctx.now]
    cur_all = closed[-current_weeks:] if current_weeks > 0 else []
    prev_all = closed[:len(closed) - len(cur_all)][-previous_weeks:] if previous_weeks > 0 else []

    def member_week(w: Period) -> bool:
        return local_dates(w, tz)[0] >= person.team_start

    cur = [w for w in cur_all if member_week(w)]
    prev = [w for w in prev_all if member_week(w)]
    last_day = (local_dates(cur_all[-1], tz)[1] - timedelta(days=1)) if cur_all else ctx.now.date()

    def result(status, facts: Iterable[Fact] = ()) -> PersonFacts:
        return PersonFacts(person_id=person.id, status=status,
                           ramping=ramp_weight(person, last_day, team.ramp) < 1.0,
                           current_weeks=[w.id for w in cur], previous_weeks=[w.id for w in prev],
                           facts=list(facts))

    if team.section_status("people") == "needs_review" or not person.linear_id or not person.github:
        return result("not_configured")
    if person not in members_on(team, last_day):
        return result("not_member")

    login = person.github
    done = [t for t in ctx.timelines.values()
            if t.done_at is not None and not t.canceled and t.assignee_id == person.linear_id]
    prs = team_prs(ctx)
    authors = {p.id: p.author for p in prs}
    merged = [p.merged_at for p in prs if p.merged_at is not None and same_login(p.author, login)]
    # One review per (PR, reviewer): several submissions on the same PR count once, at the
    # earliest submitted_at. All submissions here are by `login`, so keying by PR suffices.
    first_review: dict[str, datetime] = {}
    for r in ctx.reviews:
        if (r.pr_id in authors and same_login(r.author, login)
                and not is_bot(r.author) and not same_login(r.author, authors[r.pr_id])):
            prev_t = first_review.get(r.pr_id)
            if prev_t is None or r.submitted_at < prev_t:
                first_review[r.pr_id] = r.submitted_at
    reviewed = list(first_review.values())
    cycle = [(t.done_at, (t.done_at - t.first_active_at).total_seconds() / 86400)
             for t in done if t.first_active_at is not None]
    return result("ok", rank_facts([
        _count_fact("items_completed", [t.done_at for t in done], cur, prev),
        _count_fact("prs_merged", merged, cur, prev),
        _count_fact("reviews_given", reviewed, cur, prev),
        _cycle_fact(cycle, cur, prev),
    ]))
