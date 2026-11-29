"""Slipping output, for Bryan's private 1:1 prep: a sustained drop against the person's own normal.

The series is the person's weekly done work (items, or points when estimates are configured and
`choose_unit` picks points) divided by their availability that week. Weeks under
`min_availability` are excluded. The baseline is the closed weeks from `baseline_start` (ramp end or
the latest role change) up to the window, and needs `min_baseline_weeks` included weeks.

It fires only when all of these hold:

- the window median is at least `drop_fraction` below the baseline median;
- at least 3 window weeks are below the baseline's lower quartile, or one of Project 1's XmR
  rules fires downwards on a window week, against limits from the baseline;
- at least `min_known_weeks` window weeks have known time off, and at least `min_known_weeks`
  window weeks are both included and known (Ruling P10; otherwise `not_enough_available_weeks`).
  The window median and the rules read only those weeks.

Only weeks that the last Linear/GitHub sync covers count as closed; when the latest closed week
isn't covered, the status is `stale_data` (Ruling P11).

A single bad week can't move the median, so it never fires. Nothing is recorded: signals are
computed on demand.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Literal

from em.metrics.attribution import same_login
from em.metrics.flow import done_between
from em.metrics.rows import ComputeContext
from em.metrics.timeline import IssueTimeline
from em.model import TimeOffCoverage
from em.people.availability import week_availability, week_known
from em.people.config import PeopleConfig
from em.people.questions import SLIPPING_QUESTIONS, pick
from em.people.roles import RoleChange, baseline_start
from em.people.stuck import FRESH_SOURCES, find_person, data_fresh_until, person_status, stuck_issues, synced_on, waiting_issues
from em.periods import Period
from em.plan.history import choose_unit
from em.plan.timeoff import TimeOff
from em.stats.summary import percentile
from em.stats.xmr import xmr
from em.store.jsonl import JsonlStore
from em.team import local_dates

Status = Literal["ok", "stale_data", "not_enough_history", "not_enough_time_off_data", "not_enough_available_weeks",
                 "not_configured", "not_member", "ramping"]

BELOW_Q1_RULE = "3_of_4_below_q1"
BELOW_Q1_MIN = 3  # window weeks below the baseline's lower quartile
BIG_POINTS = 8  # size-mix context: tickets this big or bigger
UNKNOWN = "availability unknown"
NOT_ENOUGH_AVAILABLE = "not enough available weeks in the window to judge"
_TOL = 1e-9


@dataclass(frozen=True)
class Slipping:
    person: str
    status: Status
    firing: bool
    unit: Literal["items", "points"]
    window: list[dict] = field(default_factory=list)  # {week, value, availability, known, excluded, reason}
    baseline_median: float | None = None
    baseline_q1: float | None = None
    baseline_n: int = 0
    window_median: float | None = None
    rule: str | None = None  # set only when firing: "xmr:<name>" or "3_of_4_below_q1"
    context: list[str] = field(default_factory=list)
    question: str | None = None
    reason: str | None = None  # why there is no judgement, when the status says so
    facts: str | None = None  # one plain line, built here, that em-prep quotes verbatim


@dataclass(frozen=True)
class _Week:
    period: Period
    days: tuple[date, date]
    done: list[IssueTimeline]
    availability: float
    known: bool
    excluded: bool
    value: float | None


def _entry(w: _Week, min_availability: float) -> dict:
    reason = (f"availability under {min_availability:g}" if w.excluded
              else UNKNOWN if not w.known else None)
    return {"week": w.period.id, "value": w.value, "availability": w.availability,
            "known": w.known, "excluded": w.excluded, "reason": reason}


def facts_line(unit: str, window_median: float | None, baseline_median: float | None, weeks: int,
               baseline_n: int) -> str:
    """"Items done per available week: 1.5 over the last 4 weeks vs about 3 usually (12-week baseline)."."""
    label = "Items" if unit == "items" else "Points"

    def num(v: float | None) -> str:
        return "n/a" if v is None else f"{v:g}"

    return (f"{label} done per available week: {num(window_median)} over the last {weeks} weeks "
            f"vs about {num(baseline_median)} usually ({baseline_n}-week baseline).")


def _amount(done: list[IssueTimeline], unit: str) -> float:
    if unit == "items":
        return float(len(done))
    return float(sum(t.points for t in done if t.points is not None))


def _below_centre_rule(baseline: list[float], window: list[float]) -> str | None:
    """The first XmR rule that fires on a window week below the baseline centre, as "xmr:<name>"."""
    res = xmr(baseline + window, baseline_max=len(baseline), min_points=len(baseline) + 1)
    if res is None:
        return None
    for i, v in enumerate(window, start=len(baseline)):
        if v < res.centre and res.signals.get(i):
            return f"xmr:{res.signals[i][0]}"
    return None


@dataclass(frozen=True)
class Series:
    """One person's weekly output series: the unit, whether estimates are in use, and a week builder."""

    unit: Literal["items", "points"]
    estimates_ok: bool
    who: object
    time_off: list[TimeOff]
    week: Callable[[Period], _Week]


def output_series(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, person: str, holidays: Iterable[date],
                  time_off: Iterable[TimeOff], coverage: Iterable[TimeOffCoverage],
                  changes: list[RoleChange]) -> Series:
    """The weekly series (done per available week) shared by slipping and the calibration packet.

    Raises KeyError for an unknown person; `who` has no linear id when the person is not configured."""
    team, tz, sc = ctx.team, ctx.team.timezone, cfg.slipping
    holidays, coverage = list(holidays), list(coverage)
    time_off = [r for r in time_off if not r.removed]
    estimates_ok = team.section_status("estimates") != "needs_review" and team.estimates.scale != "none"
    unit, _ = choose_unit(store, team.key, "auto", estimates_ok)
    who = find_person(ctx, person)

    def week(p: Period) -> _Week:
        days = local_dates(p, tz)
        done = [t for t in done_between(ctx, p.start, p.end) if t.assignee_id == who.linear_id]
        avail = week_availability(team, person, days, holidays, time_off, changes)
        excluded = avail < sc.min_availability
        return _Week(period=p, days=days, done=done, availability=avail,
                     known=week_known(person, days, coverage, time_off), excluded=excluded,
                     value=None if excluded else _amount(done, unit) / avail)

    return Series(unit=unit, estimates_ok=estimates_ok, who=who, time_off=time_off, week=week)


def slipping(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, person: str, holidays: Iterable[date],
             time_off: Iterable[TimeOff], coverage: Iterable[TimeOffCoverage],
             changes: list[RoleChange]) -> Slipping:
    """The slipping signal for one team-config person. Raises KeyError for an unknown person."""
    team, tz, sc = ctx.team, ctx.team.timezone, cfg.slipping
    holidays, coverage = list(holidays), list(coverage)
    ser = output_series(ctx, store, cfg, person, holidays, time_off, coverage, changes)
    unit, estimates_ok, time_off, week = ser.unit, ser.estimates_ok, ser.time_off, ser.week
    status = person_status(ctx, person)
    if status != "ok":
        return Slipping(person=person, status=status, firing=False, unit=unit)
    who = ser.who

    # Ruling P11: a week counts as closed only when the synced data covers it.
    fresh = data_fresh_until(ctx)
    closed = [w for w in ctx.weeks if w.end <= fresh]
    latest = [w for w in ctx.weeks if w.end <= ctx.now][-1:]
    stale = bool(latest) and latest[0].end > fresh
    window = [week(p) for p in closed[-sc.window_weeks:]]
    start = baseline_start(who, team, changes)
    base_all = [week(p) for p in closed[:-sc.window_weeks] if local_dates(p, tz)[0] >= start]
    base = [w for w in base_all if not w.excluded]
    base_vals = [w.value for w in base]
    # Ruling P10: only weeks that are both included (availability at least min_availability) and
    # known are judged, and at least min_known_weeks of them are needed.
    usable = [w for w in window if not w.excluded and w.known]
    win_vals = [w.value for w in usable]
    common = dict(person=person, unit=unit, window=[_entry(w, sc.min_availability) for w in window], baseline_n=len(base),
                  baseline_median=percentile(base_vals, 50), baseline_q1=percentile(base_vals, 25),
                  window_median=percentile(win_vals, 50))
    common["facts"] = facts_line(unit, common["window_median"], common["baseline_median"], len(window), len(base))
    context = _context(ctx, store, cfg, who, holidays, time_off, window, base, estimates_ok, coverage, unit)

    if stale:
        context = [f"Linear/GitHub data last synced {synced_on(ctx)}", *context]
        return Slipping(status="stale_data", firing=False, context=context, **common)
    if len(window) < sc.window_weeks or len(base) < sc.min_baseline_weeks:
        return Slipping(status="not_enough_history", firing=False, context=context, **common)
    if sum(w.known for w in window) < sc.min_known_weeks:
        return Slipping(status="not_enough_time_off_data", firing=False, context=context, **common)
    if len(usable) < sc.min_known_weeks:
        return Slipping(status="not_enough_available_weeks", firing=False, context=context,
                        reason=NOT_ENOUGH_AVAILABLE, **common)

    bm, q1, wm = common["baseline_median"], common["baseline_q1"], common["window_median"]
    dropped = wm is not None and bm > 0 and wm <= bm * (1 - sc.drop_fraction) + _TOL
    rule = None
    if dropped:
        rule = (BELOW_Q1_RULE if sum(v < q1 - _TOL for v in win_vals) >= BELOW_Q1_MIN
                else _below_centre_rule(base_vals, win_vals))
    firing = rule is not None
    return Slipping(status="ok", firing=firing, rule=rule, context=context,
                    question=pick(SLIPPING_QUESTIONS, person) if firing else None, **common)


def _context(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, who, holidays: list[date],
             time_off: list[TimeOff], window: list[_Week], base: list[_Week], estimates_ok: bool,
             coverage: list[TimeOffCoverage], unit: str) -> list[str]:
    out: list[str] = []
    n = len(window)
    mine = [r for r in time_off if r.person == who.id]
    off = sum(1 for w in window if any(r.start < w.days[1] and r.end >= w.days[0] for r in mine))
    if off:
        out.append(f"{off} of the {n} weeks had time off")
    excluded = [w.period.id for w in window if w.excluded]
    if excluded:
        out.append(f"excluded for low availability: {', '.join(excluded)}")
    unknown = [w.period.id for w in window if not w.known]
    if unknown:
        out.append(f"{UNKNOWN}: {', '.join(unknown)}")

    done = [t for w in window for t in w.done]
    if unit == "points" and done:
        missing = sum(1 for t in done if t.points is None)
        out.append(f"{missing} of {len(done)} completed items unestimated")
    if estimates_ok and done:
        big = sum(1 for t in done if t.points is not None and t.points >= BIG_POINTS)
        out.append(f"{big} of {len(done)} ticket{'' if len(done) == 1 else 's'} in the window "
                   f"{'was' if len(done) == 1 else 'were'} {BIG_POINTS}+ points")

    if who.github and window and base:
        own = {p.id for p in ctx.prs if same_login(p.author, who.github)}
        given = [r for r in ctx.reviews if same_login(r.author, who.github) and r.pr_id not in own]

        def rate(weeks: list[_Week]) -> float:
            return sum(1 for r in given for w in weeks
                       if w.period.start <= r.submitted_at < w.period.end) / len(weeks)

        out.append(f"reviews given: {rate(window):.1f} per week in the window vs "
                   f"{rate(base):.1f} per week in the baseline")

    for s in stuck_issues(ctx, store, cfg, holidays, time_off, who.id, coverage=coverage):
        out.append(f"assignee on {s.key}, in progress longer than usual for its size")
    return out


def _plain(obj) -> object:
    """JSON-ready copy of a dataclass (dates as ISO strings)."""
    return json.loads(json.dumps(asdict(obj), default=lambda v: v.isoformat()))


def slipping_dict(s: Slipping) -> dict:
    return _plain(s)


def signals(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, person: str, holidays: Iterable[date],
            time_off: Iterable[TimeOff], coverage: Iterable[TimeOffCoverage], changes: list[RoleChange]) -> dict:
    """Stuck work, waiting work and slipping output for one person, for the 1:1 prep (sorted keys)."""
    holidays, time_off, coverage = list(holidays), list(time_off), list(coverage)
    out = {
        "person": person,
        "data_as_of": {s: ctx.data_as_of[s].isoformat() for s in sorted(FRESH_SOURCES) if s in ctx.data_as_of},
        "stuck": [_plain(s) for s in stuck_issues(ctx, store, cfg, holidays, time_off, person, coverage=coverage)],
        "waiting": [_plain(w) for w in waiting_issues(ctx, store, cfg, holidays, time_off, person)],
        "slipping": slipping_dict(slipping(ctx, store, cfg, person, holidays, time_off, coverage, changes)),
    }
    return dict(sorted(out.items()))
