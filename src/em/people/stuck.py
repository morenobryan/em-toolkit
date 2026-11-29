"""Stuck work, for Bryan's private 1:1 prep: open issues in progress much longer than usual for their size.

- `long`: in progress longer than the team's P85 cycle time for the issue's size. Both sides are
  calendar days, the unit of the cycle-time rows. Time in progress runs from the later of the start
  and the latest assignment to the person, less the person's full days off. A size with fewer than `min_size_samples`
  completed issues, or no estimate, uses the team's overall P85 ("all sizes").
- `long_and_quiet`: `long` and no movement by the assignee for `quiet_working_days` full working
  days. Only the assignee's own activity counts. Cycle rollovers, bots and other people's edits
  never do, and days the assignee was off never count as quiet. Quiet days count only up to the
  last Linear/GitHub sync, and data more than one working day old keeps the level at `long`.
  A quiet day without known time-off data (a coverage range or a manual record in its week)
  also keeps the level at `long`.

Fairness comes first: when the issue's history predates actor tracking, movement is unknown and
the level stays `long`. People who are unmapped, off the team or ramping up get no signal.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from em.calendar import is_working_day
from em.compute import SNAPSHOT_DIR
from em.config import Person
from em.metrics.attribution import same_login
from em.metrics.flow import cycle_days
from em.metrics.rows import ComputeContext
from em.model import Issue, IssueComment, PrReview, PullRequest, TimeOffCoverage
from em.people.availability import week_known
from em.people.config import PeopleConfig
from em.people.questions import STUCK_QUESTIONS, pick
from em.people.roles import ramp_end
from em.plan.timeoff import TimeOff
from em.stats.summary import percentile
from em.store.jsonl import JsonlStore
from em.team import members_on

SIZE_METRIC = "estimation.cycle_time_by_size"
ROW_PERCENTILE = 85  # the size rows carry extras.p85 only
DAY = 86400.0
UNKNOWN = "last attributable movement unknown"
TIME_OFF_UNKNOWN = "time off not known for this period"
FRESH_SOURCES = ("linear", "github")
STALE_WORKING_DAYS = 1  # older data than this downgrades long_and_quiet to long (Ruling P11)

Status = Literal["ok", "not_configured", "not_member", "ramping"]


@dataclass(frozen=True)
class StuckIssue:
    issue_id: str
    key: str
    title: str
    person: str  # team-config person id
    level: Literal["long", "long_and_quiet"]
    days_in_progress: int  # working days from the start (see below) up to today (today excluded)
    # Calendar days since the later of the first active day and the latest assignment to this person,
    # less the person's full days off (Rulings P13, P14); this is what is compared with usual_days.
    calendar_days_in_progress: float
    usual_days: float  # the P85 cycle time in calendar days
    usual_basis: Literal["size", "all_sizes"]
    last_movement: date | None  # latest day of attributable movement by the assignee
    quiet_days: int | None  # full working days since, minus time off; None when movement is unknown or data is stale
    movement_known: bool
    context: list[str]
    question: str
    comment_data: bool = True  # False when the store has no comment record at all for the issue (Ruling P17)


@dataclass(frozen=True)
class WaitingIssue:
    """An open issue in a configured waiting state: context only, never a signal."""

    issue_id: str
    key: str
    title: str
    person: str
    state: str  # the workflow state name
    days_in_progress: int


def find_person(ctx: ComputeContext, person_id: str) -> Person:
    for p in ctx.team.people:
        if p.id == person_id:
            return p
    raise KeyError(f"unknown person: {person_id!r}")


def _local(t: datetime, tz: str) -> date:
    return t.astimezone(ZoneInfo(tz)).date()


def data_fresh_until(ctx: ComputeContext) -> datetime:
    """The time up to which both Linear and GitHub data are synced (Ruling P11), at most `ctx.now`."""
    synced = [ctx.data_as_of[s] for s in FRESH_SOURCES if s in ctx.data_as_of]
    return min([*synced, ctx.now])


def synced_on(ctx: ComputeContext) -> str:
    """The team-local date of `data_fresh_until`, for context lines ("never" before any sync)."""
    fresh = data_fresh_until(ctx)
    return "never" if fresh.year <= 1970 else _local(fresh, ctx.team.timezone).isoformat()


def person_status(ctx: ComputeContext, person_id: str) -> Status:
    """Whether a person can get a signal today. Raises KeyError for a person not in the team config."""
    team = ctx.team
    person = find_person(ctx, person_id)
    if team.section_status("people") == "needs_review" or not person.linear_id or not person.github:
        return "not_configured"
    today = _local(ctx.now, team.timezone)
    if person not in members_on(team, today):
        return "not_member"
    if today < ramp_end(person, team):
        return "ramping"
    return "ok"


# ------------------------------------------------------------------ movement


def _linked_prs(issue: Issue, prs: Iterable[PullRequest]) -> list[PullRequest]:
    key = issue.key.upper()
    urls = {u.rstrip("/").lower() for u in issue.pr_urls}
    return [p for p in prs
            if key in {k.upper() for k in p.linear_keys}
            or f"https://github.com/{p.repo}/pull/{p.number}".lower() in urls]


def last_movement(issue: Issue, person: Person, ctx: ComputeContext, comments: Iterable[IssueComment],
                  prs: Iterable[PullRequest], reviews: Iterable[PrReview]) -> date | None:
    """Latest day (team timezone) the person moved the issue, or None when nothing is attributable.

    Counts history entries whose actor is the person, their comments, and linked PRs they
    authored: opened, a commit (first commit or last update, from the PR's creation on) and
    their own reviews or replies on a linked PR. Review requests are not stored, so they don't
    count. Times after `ctx.now` are ignored."""
    stamps: list[datetime] = []
    if person.linear_id:
        stamps += [e.at for e in ctx.events if e.issue_id == issue.id and e.actor_id == person.linear_id]
        stamps += [c.created_at for c in comments if c.issue_id == issue.id and c.author_id == person.linear_id]
    if person.github:
        linked = _linked_prs(issue, prs)
        for p in linked:
            if same_login(p.author, person.github):
                stamps.append(p.created_at)
                stamps += [t for t in (p.first_commit_at, p.updated_at) if t is not None and t >= p.created_at]
        ids = {p.id for p in linked}
        # Ruling P6: review requests would count, but the store has no requester, so they can't.
        # A PR's updated_at is also bumped by other people's activity on it, so quiet can be understated.
        stamps += [r.submitted_at for r in reviews if r.pr_id in ids and same_login(r.author, person.github)]
    stamps = [t for t in stamps if t <= ctx.now]
    return _local(max(stamps), ctx.team.timezone) if stamps else None


def _movement_known(issue: Issue, ctx: ComputeContext, comments: list[IssueComment], anchor: datetime) -> bool:
    """False when the history can't tell whether the assignee moved the issue (Ruling P4):

    - history synced before actors existed: no actor anywhere and no comment records;
    - any non-cycle history entry with no actor after the quiet anchor (cycle rollovers have
      no actor by design, so they are left out)."""
    evs = [e for e in ctx.events if e.issue_id == issue.id]
    if not any(e.actor_id is not None for e in evs) and not any(c.issue_id == issue.id for c in comments):
        return False
    return not any(e.actor_id is None and e.kind != "cycle" and anchor < e.at <= ctx.now for e in evs)


# --------------------------------------------------------------- usual time


def _size_rows(store: JsonlStore, team_key: str) -> list[dict]:
    """The latest stored `estimation.cycle_time_by_size` window rows for the team (newest method)."""
    snap = store.root / SNAPSHOT_DIR
    rows = [obj for path in (sorted(snap.glob("*.jsonl")) if snap.exists() else [])
            for obj in store.read_partition(f"{SNAPSHOT_DIR}/{path.name}").values()
            if obj.get("metric_id") == SIZE_METRIC and obj.get("team") == team_key
            and obj.get("scope") == "team" and obj.get("status") != "not_configured"]
    if not rows:
        return []
    newest = max(r["method_version"] for r in rows)
    rows = [r for r in rows if r["method_version"] == newest]
    latest = max(r["period"] for r in rows)
    return [r for r in rows if r["period"] == latest]


@dataclass(frozen=True)
class _Usual:
    by_size: dict[str, tuple[float, int]]  # segment -> (percentile days, completed n)
    overall: float | None


def _usual(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig) -> _Usual:
    """Per-size values from the stored size rows; the overall value from the timelines over the
    same trailing window (`estimation_window_weeks`), so both read the same completed issues.
    A percentile other than 85 is not in the rows, so then sizes come from the timelines too."""
    q, min_n = cfg.stuck.size_percentile, cfg.stuck.min_size_samples
    rows = _size_rows(store, ctx.team.key)
    start = (min(datetime.fromisoformat(r["period_start"]) for r in rows) if rows
             else ctx.now - timedelta(weeks=ctx.catalogue.params.estimation_window_weeks))
    pairs = [(t.points, cycle_days(t)) for t in ctx.timelines.values()
             if t.done_at is not None and start <= t.done_at <= ctx.now and cycle_days(t) is not None]
    overall = percentile([c for _, c in pairs], q) if len(pairs) >= min_n else None
    if q == ROW_PERCENTILE:
        by_size = {r["segment"]: (float(r["extras"]["p85"]), int(r["n"])) for r in rows
                   if r.get("segment") is not None and r.get("extras", {}).get("p85") is not None}
    else:
        groups: dict[str, list[float]] = {}
        for p, c in pairs:
            if p is not None:
                groups.setdefault(f"{p:g}", []).append(c)
        by_size = {s: (percentile(cs, q), len(cs)) for s, cs in groups.items()}
    return _Usual(by_size=by_size, overall=overall)


def _usual_for(points: float | None, usual: _Usual, min_n: int) -> tuple[float, str] | None:
    size = usual.by_size.get(f"{points:g}") if points is not None else None
    if size is not None and size[1] >= min_n:
        return size[0], "size"
    if usual.overall is not None:
        return usual.overall, "all_sizes"
    return None


# ------------------------------------------------------------------ signal


def _days(lo: date, hi: date) -> Iterable[date]:
    """Days lo <= d < hi."""
    d = lo
    while d < hi:
        yield d
        d += timedelta(days=1)


def _off(day: date, mine: list[TimeOff]) -> float:
    covering = [r for r in mine if r.start <= day <= r.end]
    if not covering:
        return 0.0
    return 0.5 if all(r.half_day for r in covering) else 1.0


def _off_known(person_id: str, day: date, coverage: list[TimeOffCoverage], mine: list[TimeOff]) -> bool:
    """Whether the person's time off is known on `day`: a coverage range covers it, or a manual
    record touches its week (as for slipping's `week_known`)."""
    if any(c.person == person_id and c.start <= day <= c.end for c in coverage):
        return True
    monday = day - timedelta(days=day.weekday())
    return week_known(person_id, (monday, monday + timedelta(days=7)), [], mine)


def _natural(key: str) -> tuple:
    prefix, _, num = key.rpartition("-")
    return (prefix, 0, int(num), "") if num.isdigit() else (prefix, 1, 0, num)


def _anchor(issue: Issue, person: Person, ctx: ComputeContext, first_active: datetime) -> datetime:
    """Quiet time starts no earlier than the start or the latest assignment to the person."""
    assigned = [e.at for e in ctx.events if e.issue_id == issue.id and e.kind == "assignee"
                and e.to_value == person.linear_id and e.at <= ctx.now]
    return max([first_active, *assigned])


def _candidates(ctx: ComputeContext, cfg: PeopleConfig, person: str | None):
    """(issue, timeline, owner, waiting) for started open issues of signal-eligible people."""
    team = ctx.team
    waiting = {s.strip().lower() for s in cfg.stuck.waiting_states}
    by_linear = {p.linear_id: p for p in team.people if p.linear_id}
    for issue in ctx.issues:
        timeline = ctx.timelines[issue.id]
        if team.workflow.states.get(issue.state_id) not in ("active", "waiting") or timeline.first_active_at is None:
            continue
        if issue.gone_at is not None:  # archived, trashed or missing: no stuck or waiting signal (S5)
            continue
        owner = by_linear.get(issue.assignee_id)
        if owner is None or (person is not None and owner.id != person) or person_status(ctx, owner.id) != "ok":
            continue
        # Ruling P12: waiting when the workflow maps the state to `waiting`, or it is named in waiting_states.
        is_waiting = (team.workflow.states.get(issue.state_id) == "waiting"
                      or bool({team.workflow.names.get(issue.state_id, "").lower(), issue.state_id.lower()} & waiting))
        yield issue, timeline, owner, is_waiting


def _working_days(lo: date, hi: date, holidays: set[date]) -> int:
    return sum(1 for d in _days(lo, hi) if is_working_day(d, holidays))


def waiting_issues(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, holidays: Iterable[date],
                   time_off: Iterable[TimeOff], person: str | None = None) -> list[WaitingIssue]:
    """Open issues of eligible people in a waiting state (workflow category `waiting` or named in
    `waiting_states`), by issue key (Rulings P5, P12).
    `store` and `time_off` are accepted for symmetry with `stuck_issues`."""
    holidays = set(holidays)
    tz = ctx.team.timezone
    today = _local(ctx.now, tz)
    out = [WaitingIssue(issue_id=i.id, key=i.key, title=i.title, person=o.id,
                        state=ctx.team.workflow.names.get(i.state_id, i.state_id),
                        days_in_progress=_working_days(_local(_anchor(i, o, ctx, t.first_active_at), tz), today,
                                                       holidays))
           for i, t, o, waiting in _candidates(ctx, cfg, person) if waiting]
    return sorted(out, key=lambda w: _natural(w.key))


def stuck_issues(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, holidays: Iterable[date],
                 time_off: Iterable[TimeOff], person: str | None = None,
                 coverage: Iterable[TimeOffCoverage] = ()) -> list[StuckIssue]:
    """Long-running open issues of the team's signal-eligible people (or one person), by issue key.

    Issues in a waiting state (workflow category or `waiting_states`) get no signal."""
    team, tz = ctx.team, ctx.team.timezone
    holidays = set(holidays)
    time_off = [r for r in time_off if not r.removed]
    coverage = list(coverage)
    today = _local(ctx.now, tz)
    usual = _usual(ctx, store, cfg)
    ids = {i.id for i in ctx.issues}
    comments = [c for c in store.load(IssueComment) if c.issue_id in ids]
    open_ids = {i.id for i in ctx.issues if team.workflow.states.get(i.state_id) not in ("done", "canceled")
                and i.gone_at is None}
    # Ruling P11: quiet days count only up to the last sync, and stale data never says quiet.
    fresh_day = min(_local(data_fresh_until(ctx), tz), today)
    stale = _working_days(fresh_day, today, holidays) > STALE_WORKING_DAYS
    out: list[StuckIssue] = []
    for issue, timeline, owner, is_waiting in _candidates(ctx, cfg, person):
        if is_waiting:
            continue
        found = _usual_for(timeline.points, usual, cfg.stuck.min_size_samples)
        if found is None:
            continue
        usual_days, basis = found
        # Ruling P14: measured from the later of the start and the latest assignment to this person.
        anchor = _anchor(issue, owner, ctx, timeline.first_active_at)
        start, began = _local(anchor, tz), _local(timeline.first_active_at, tz)
        mine = [r for r in time_off if r.person == owner.id]
        # Ruling P13: the assignee's full days off (calendar days) are not time in progress.
        days_off = sum(1 for d in _days(start, today + timedelta(days=1)) if _off(d, mine) == 1.0)
        elapsed = max(0.0, (ctx.now - anchor).total_seconds() / DAY - days_off)
        if elapsed <= usual_days:
            continue

        days_in_progress = _working_days(start, today, holidays)
        moved = last_movement(issue, owner, ctx, comments, ctx.prs, ctx.reviews)
        known = _movement_known(issue, ctx, comments, anchor)
        quiet = None
        quiet_days: list[date] = []
        if known:
            since = max(d for d in (moved, start) if d is not None)
            quiet_days = [d for d in _days(since + timedelta(days=1), fresh_day)
                          if is_working_day(d, holidays) and _off(d, mine) < 1.0]
            quiet = len(quiet_days)
        level = "long_and_quiet" if quiet is not None and quiet >= cfg.stuck.quiet_working_days else "long"
        # Ruling P15: a quiet day with no time-off data could be unrecorded leave.
        unknown_off = level == "long_and_quiet" and not all(_off_known(owner.id, d, coverage, mine) for d in quiet_days)
        if stale or unknown_off:
            level = "long"
        if stale:
            quiet = None  # the quiet days up to an old sync say nothing about today: unknown, never a count

        context: list[str] = []
        if start != began:
            context.append(f"assigned to them on {start.isoformat()}; in progress since {began.isoformat()}")
        off = sum(_off(d, mine) for d in _days(start, today + timedelta(days=1)) if is_working_day(d, holidays))
        if off:
            context.append(f"{off:g} day{'' if off == 1 else 's'} of time off in this period")
        if unknown_off:
            context.append(TIME_OFF_UNKNOWN)
        blockers = sorted((o.key for o in ctx.issues if o.id in open_ids and o.id != issue.id
                           and any(r.type == "blocks" and r.issue_id == issue.id for r in o.relations)),
                          key=_natural)
        context += [f"blocked by {k}" for k in blockers]
        if timeline.reestimated:
            context.append("estimate changed after start")
        if not known:
            context.append(UNKNOWN)
        if stale:
            context.append(f"data last synced {synced_on(ctx)}")

        out.append(StuckIssue(
            issue_id=issue.id, key=issue.key, title=issue.title, person=owner.id, level=level,
            days_in_progress=days_in_progress, calendar_days_in_progress=round(elapsed, 1), usual_days=usual_days, usual_basis=basis,
            last_movement=moved, quiet_days=quiet, movement_known=known, context=context,
            question=pick(STUCK_QUESTIONS, issue.key), comment_data=any(c.issue_id == issue.id for c in comments),
        ))
    return sorted(out, key=lambda s: _natural(s.key))
