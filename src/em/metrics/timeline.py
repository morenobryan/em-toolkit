"""Per-issue timelines replayed from Linear history events.

A timeline answers "what was true about this issue at time t" (workflow category, cycle,
points) and carries the derived facts flow metrics need: first activation, final
completion, and time spent active vs. waiting.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from em.config import Category, Estimates, TeamConfig, WorkType
from em.model import Issue, IssueEvent, State

_WORKING: frozenset[str] = frozenset({"active", "waiting"})
# Category of a Linear state type: how a state of another team is read (Ruling S7) and how
# `em detect` drafts a workflow (it leaves `started` for review between active and waiting).
STATE_TYPE_CATEGORY: dict[str, Category] = {"triage": "backlog", "backlog": "backlog", "unstarted": "todo",
                                            "started": "active", "completed": "done", "canceled": "canceled"}


def points(raw: float | None, estimates: Estimates) -> float | None:
    """Map a raw Linear estimate to points via the team's scale (None when not estimated)."""
    if raw is None or estimates.scale == "none":
        return None
    # Keys are matched by number: detect writes "4", a hand edit may say "4.0" (sweep M1).
    mapping: dict[str, float] = {}
    for k, v in estimates.mapping.items():
        try:
            mapping[f"{float(k):g}"] = v
        except ValueError:
            pass
    return mapping.get(f"{float(raw):g}", float(raw))


def _value_at(series: list[tuple[datetime, object]], t: datetime):
    """Value of a step series [(since, value), ...] (sorted by time) at time t."""
    i = bisect_right([s for s, _ in series], t) - 1
    return series[max(i, 0)][1]


@dataclass
class IssueTimeline:
    issue_id: str
    created_at: datetime
    first_active_at: datetime | None
    done_at: datetime | None
    canceled: bool
    active_seconds: float
    waiting_seconds: float
    reestimated: bool
    points: float | None
    work_type: WorkType | None
    assignee_id: str | None
    # Step series [(since, value)], first entry at created_at, sorted by time.
    categories: list[tuple[datetime, Category]] = field(default_factory=list, repr=False)
    cycles: list[tuple[datetime, str | None]] = field(default_factory=list, repr=False)
    point_values: list[tuple[datetime, float | None]] = field(default_factory=list, repr=False)

    def category_at(self, t: datetime) -> Category:
        """Workflow category at t (the initial category for times before creation)."""
        return _value_at(self.categories, t)

    def cycle_at(self, t: datetime) -> str | None:
        """Cycle id the issue belonged to at t; None before the issue existed."""
        if t < self.created_at:
            return None
        return _value_at(self.cycles, t)

    def points_at(self, t: datetime) -> float | None:
        if t < self.created_at:
            return None
        return _value_at(self.point_values, t)


def _category(team: TeamConfig, state_id: str, issue: Issue | None = None,
              states: dict[str, State] | None = None) -> Category | None:
    """The workflow category of a state. A state of another team (a moved issue's history, Ruling
    S7) is read by its Linear type; one with no stored State record is unknown (None: the event
    is ignored). A state of our own team missing from the workflow config raises."""
    if state_id in team.workflow.states:
        return team.workflow.states[state_id]
    if issue is not None and states is not None:
        rec = states.get(state_id)
        if rec is None:
            return None
        if rec.team_id != issue.team_id:
            return STATE_TYPE_CATEGORY.get(rec.type)
    raise KeyError(f"state {state_id!r} is not in the team workflow config")


def _num(v) -> float | None:
    return None if v is None else float(v)


def _series(created: datetime, initial, changes: list[tuple[datetime, object]]) -> list:
    out = [(created, initial)]
    for at, value in changes:
        if at <= created:
            out[0] = (created, value)  # history stamped at/before creation sets the start value
        else:
            out.append((at, value))
    return out


def _merge_runs(series: list[tuple[datetime, Category]]) -> list[tuple[datetime, Category]]:
    """Collapse consecutive entries of the same category, keeping the first timestamp
    (e.g. Done -> Released, both done, stays done since the first entry)."""
    out: list[tuple[datetime, Category]] = []
    for at, cat in series:
        if not out or out[-1][1] != cat:
            out.append((at, cat))
    return out


def _category_series(issue: Issue, evs: list[IssueEvent], team: TeamConfig,
                     states: dict[str, State] | None = None) -> list[tuple[datetime, Category]]:
    return _merge_runs(_end_at_gone(issue, _raw_category_series(issue, evs, team, states)))


def _end_at_gone(issue: Issue, series: list[tuple[datetime, Category]]) -> list[tuple[datetime, Category]]:
    """An issue that went (archived, trashed or missing) while still open is canceled at gone_at
    (Ruling S5); one done or canceled before it went keeps its history as it is."""
    gone = issue.gone_at
    if gone is None or _value_at(series, gone) in ("done", "canceled"):
        return series
    kept = [(at, cat) for at, cat in series if at < gone]
    return kept + [(gone, "canceled")] if kept else [(series[0][0], "canceled")]


def _raw_category_series(issue: Issue, evs: list[IssueEvent], team: TeamConfig,
                         states: dict[str, State] | None = None) -> list[tuple[datetime, Category]]:
    def cat(state_id) -> Category | None:
        return _category(team, str(state_id), issue, states)

    # A current state with no stored record (moved away to a team we don't sync) reads as todo.
    current = cat(issue.state_id) or "todo"
    # An event into an unknown foreign state is ignored; one out of it is kept, the unknown
    # origin reading as todo (the issue arrived from a team we don't sync).
    evs = [e for e in evs if e.to_value is None or cat(e.to_value) is not None]
    if evs:
        initial = (cat(evs[0].from_value) or "todo") if evs[0].from_value is not None else current
        changes = [(e.at, cat(e.to_value)) for e in evs if e.to_value is not None]
        return _series(issue.created_at, initial, changes)
    # No history: reconstruct from the current state and Linear's started/completed stamps.
    if current in ("backlog", "todo"):
        return [(issue.created_at, current)]
    changes: list[tuple[datetime, Category]] = []
    ended = issue.completed_at if current == "done" else issue.canceled_at if current == "canceled" else None
    if issue.started_at is not None:
        changes.append((issue.started_at, "active" if current not in _WORKING else current))
    if ended is not None:
        changes.append((ended, current))
    if not changes:
        return [(issue.created_at, current)]
    return _series(issue.created_at, "todo", changes)


def _working_seconds(cats: list[tuple[datetime, Category]], start: datetime, end: datetime) -> tuple[float, float]:
    active = waiting = 0.0
    for i, (since, cat) in enumerate(cats):
        until = cats[i + 1][0] if i + 1 < len(cats) else end
        lo, hi = max(since, start), min(until, end)
        if hi <= lo:
            continue
        if cat == "active":
            active += (hi - lo).total_seconds()
        elif cat == "waiting":
            waiting += (hi - lo).total_seconds()
    return active, waiting


def _work_type(issue: Issue, team: TeamConfig) -> WorkType | None:
    for label in issue.labels:
        if label in team.work_types.labels:
            return team.work_types.labels[label]
    return team.work_types.default


def build_timeline(issue: Issue, events: list[IssueEvent], team: TeamConfig, now: datetime,
                   states: dict[str, State] | None = None) -> IssueTimeline:
    evs = sorted(events, key=lambda e: (e.at, e.id))
    by_kind: dict[str, list[IssueEvent]] = defaultdict(list)
    for e in evs:
        by_kind[e.kind].append(e)

    cats = _category_series(issue, by_kind["state"], team, states)
    first_active = next((at for at, c in cats if c in _WORKING), None)
    final = cats[-1][1]
    done_at = cats[-1][0] if final == "done" else None  # last entry into done

    end = done_at if done_at is not None else now
    active, waiting = _working_seconds(cats, first_active, end) if first_active else (0.0, 0.0)

    est = by_kind["estimate"]
    est_initial = _num(est[0].from_value) if est else _num(issue.estimate)
    raw_series = _series(issue.created_at, est_initial, [(e.at, _num(e.to_value)) for e in est])
    point_values = [(at, points(v, team.estimates)) for at, v in raw_series]
    reestimated = first_active is not None and any(e.at > first_active for e in est)

    cyc = by_kind["cycle"]
    cyc_initial = (None if cyc[0].from_value is None else str(cyc[0].from_value)) if cyc else issue.cycle_id
    cycles = _series(issue.created_at, cyc_initial,
                     [(e.at, None if e.to_value is None else str(e.to_value)) for e in cyc])

    return IssueTimeline(
        issue_id=issue.id,
        created_at=issue.created_at,
        first_active_at=first_active,
        done_at=done_at,
        canceled=final == "canceled",
        active_seconds=active,
        waiting_seconds=waiting,
        reestimated=reestimated,
        points=points(issue.estimate, team.estimates),
        work_type=_work_type(issue, team),
        assignee_id=issue.assignee_id,
        categories=cats,
        cycles=cycles,
        point_values=point_values,
    )


def build_timelines(
    issues: Iterable[Issue], events: Iterable[IssueEvent], team: TeamConfig, now: datetime | None = None,
    states: Iterable[State] | None = None,
) -> dict[str, IssueTimeline]:
    """Timelines keyed by issue id. `now` bounds open items' active/waiting time
    (defaults to the current time; metric code passes the compute context's `now`). `states`, every
    stored State of any team, reads the other team's states in a moved issue's history (S7);
    without it any state missing from the workflow config raises."""
    known = {s.id: s for s in states} if states is not None else None
    now = now or datetime.now(UTC)
    by_issue: dict[str, list[IssueEvent]] = defaultdict(list)
    for e in events:
        by_issue[e.issue_id].append(e)
    return {i.id: build_timeline(i, by_issue.get(i.id, []), team, now, known) for i in issues}
