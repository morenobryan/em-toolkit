"""Project scope history and the forecast sampling basis (spec §7.2, §7.4, §7.5).

Turns stored Linear issues and project-move events into each project's weekly `done` and
`added` series. Scope is dated by when an issue joined the project, not by when it was created.

`added` is scope growth (Ruling Q2): change after the baseline, which is the end of the week
holding `Project.start_date`, or else the end of the series' first week. Scope that joined
before the baseline is the initial scope, not growth.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time
from statistics import median
from typing import Literal
from zoneinfo import ZoneInfo

from em.compute import SNAPSHOT_DIR
from em.config import CatalogueParams
from em.metrics.forecast import Unit, closed_weeks, weekly_series
from em.metrics.rows import ComputeContext, MetricRow
from em.metrics.timeline import IssueTimeline
from em.model import Issue, IssueEvent, Project
from em.periods import Period, week_id, week_period, weeks_between
from em.store.jsonl import JsonlStore

MILESTONE_SEEN_STATE = "plan_milestone_seen"
OWN_ADDED_WEEKS = 12
CALIBRATION = "forecast.backtest_calibration"
CALIBRATION_GOAL = 0.85
CALIBRATION_MARGIN = 0.05


@dataclass(frozen=True)
class ProjectSeries:
    weeks: list[str]  # closed week ids, from the week of the project's first join
    done: list[float]
    added: list[float]
    # Index of the first week after the baseline (Ruling Q15): only weeks[growth_from:] are growth
    # history. len(weeks) when no closed week follows the baseline yet.
    growth_from: int = 0


@dataclass(frozen=True)
class Basis:
    done: Literal["own", "assumed"]
    growth: Literal["own", "borrowed", "unknown"]


# ------------------------------------------------------------------ sizes and joins


def size_of(t: IssueTimeline, unit: Unit, median_points: float) -> float:
    if unit == "items":
        return 1.0
    return t.points if t.points is not None else median_points


def median_points(ctx: ComputeContext) -> float:
    """The team's median points per estimated item; 1.0 when nothing is estimated."""
    pts = [t.points for t in ctx.timelines.values() if t.points is not None]
    return float(median(pts)) if pts else 1.0


def _project_events_by_issue(events: Iterable[IssueEvent]) -> dict[str, list[IssueEvent]]:
    """Project-move events grouped by issue, each list sorted by time (one pass)."""
    out: dict[str, list[IssueEvent]] = defaultdict(list)
    for e in events:
        if e.kind == "project":
            out[e.issue_id].append(e)
    for evs in out.values():
        evs.sort(key=lambda e: (e.at, e.id))
    return out


def joined_at(issue: Issue, project_events: Iterable[IssueEvent]) -> datetime:
    """When the issue joined its current project: the earliest move into it, else creation."""
    joins = [e.at for e in project_events
             if e.issue_id == issue.id and e.kind == "project" and e.to_value == issue.project_id]
    return min(joins) if joins else issue.created_at


def _moves(issue: Issue, evs: list[IssueEvent], project_id: str) -> list[tuple[datetime, int]]:
    """(time, +1 join | -1 leave) for one project. R-T5b: every join and leave counts."""
    initial = evs[0].from_value if evs else issue.project_id
    out = [(issue.created_at, 1)] if initial == project_id else []
    for e in evs:
        if e.to_value == project_id and e.from_value != project_id:
            out.append((e.at, 1))
        elif e.from_value == project_id and e.to_value != project_id:
            out.append((e.at, -1))
    return out


def _member_at(moves: list[tuple[datetime, int]], at: datetime) -> bool:
    return sum(sign for t, sign in moves if t <= at) > 0


def _canceled_at(issue: Issue, t: IssueTimeline) -> datetime | None:
    if not t.canceled:
        return None
    if issue.canceled_at is not None:
        return issue.canceled_at
    return t.categories[-1][0] if t.categories else None


def _seen_start(value: str | None, milestone_id: str, tz: str) -> datetime | None:
    """Local midnight of a `milestone_seen` entry ("milestone@YYYY-MM-DD" or a bare date)."""
    if not value:
        return None
    mid, _, day = value.rpartition("@")
    if mid and mid != milestone_id:
        return None
    return datetime.combine(date.fromisoformat(day), time.min, tzinfo=ZoneInfo(tz))


# ------------------------------------------------------------------ series


def _week_end(at: datetime, tz: str) -> datetime:
    return week_period(week_id(at, tz), tz).end


def _local_midnight(day: date, tz: str) -> datetime:
    return datetime.combine(day, time.min, tzinfo=ZoneInfo(tz))


def project_series(
    ctx: ComputeContext,
    project_id: str,
    unit: Unit,
    milestone_id: str | None = None,
    milestone_seen: dict[str, str] | None = None,
    start_date: date | None = None,
) -> ProjectSeries:
    """Weekly done and growth (team timezone, closed weeks only), from the first join.

    Baseline (Ruling Q2): the end of the week holding `start_date` (the project's
    `Project.start_date`), else the end of the first join's week. `added` counts only changes
    at or after the baseline: joins add, leaves and cancels subtract. `done` is size whose
    done_at falls in the week while the issue was in the project.

    With `milestone_id` (Ruling Q3), members are the issues currently in that milestone. The
    baseline is the later of the project baseline and the end of the week of the milestone's
    first-seen date (earliest `milestone_seen` date across its issues). An issue joins the
    milestone on its seen date, else when it joined the project; done is counted for every
    member, whatever its seen date."""
    tz = ctx.team.timezone
    med = median_points(ctx) if unit == "points" else 1.0
    by_issue = _project_events_by_issue(ctx.events)
    project_moves = {i.id: _moves(i, by_issue.get(i.id, []), project_id) for i in ctx.issues}
    project_first = min((at for mv in project_moves.values() for at, sign in mv if sign > 0), default=None)
    if project_first is None and milestone_id is None:
        return ProjectSeries(weeks=[], done=[], added=[])
    baseline = (_week_end(_local_midnight(start_date, tz), tz) if start_date is not None
                else _week_end(project_first, tz) if project_first is not None else None)

    # (issue, timeline, moves) per member; moves are (time, +1 join | -1 leave | 0 history start:
    # a milestone member's series reaches back to its project join, so its done history counts).
    members: list[tuple[Issue, IssueTimeline, list[tuple[datetime, int]]]] = []
    if milestone_id is None:
        for issue in ctx.issues:
            t = ctx.timelines.get(issue.id)
            if t is not None and project_moves[issue.id]:
                members.append((issue, t, project_moves[issue.id]))
    else:
        seen = milestone_seen or {}
        first_seen: datetime | None = None
        for issue in ctx.issues:
            t = ctx.timelines.get(issue.id)
            if t is None or issue.project_milestone_id != milestone_id:
                continue
            in_project = _moves(issue, by_issue.get(issue.id, []), issue.project_id) if issue.project_id else []
            joined = min((at for at, sign in in_project if sign > 0), default=issue.created_at)
            seen_at = _seen_start(seen.get(issue.id), milestone_id, tz)
            if seen_at is not None:
                first_seen = seen_at if first_seen is None else min(first_seen, seen_at)
            members.append((issue, t, [(min(joined, seen_at or joined), 0), (seen_at or joined, 1)]))
        if not members:
            return ProjectSeries(weeks=[], done=[], added=[])
        if first_seen is not None:
            seen_end = _week_end(first_seen, tz)
            baseline = seen_end if baseline is None else max(baseline, seen_end)

    added: dict[str, float] = defaultdict(float)
    done: dict[str, float] = defaultdict(float)
    first: datetime | None = None
    for issue, t, moves in members:
        size = size_of(t, unit, med)
        for at, sign in moves:
            first = at if first is None else min(first, at)
            if baseline is not None and at >= baseline:
                added[week_id(at, tz)] += sign * size
        cancel = _canceled_at(issue, t)
        if cancel is not None and baseline is not None and cancel >= baseline and _member_at(moves, cancel):
            added[week_id(cancel, tz)] -= size
        if t.done_at is not None and not t.canceled and (milestone_id is not None or _member_at(moves, t.done_at)):
            done[week_id(t.done_at, tz)] += size
    if first is None:
        return ProjectSeries(weeks=[], done=[], added=[])
    closed = [w for w in weeks_between(first, ctx.now, tz) if w.end <= ctx.now]
    weeks = [w.id for w in closed]
    growth_from = (len(closed) if baseline is None
                   else next((i for i, w in enumerate(closed) if w.start >= baseline), len(closed)))
    return ProjectSeries(weeks=weeks, done=[done[w] for w in weeks], added=[added[w] for w in weeks],
                         growth_from=growth_from)


def update_milestone_seen(store: JsonlStore, issues: Iterable[Issue], today: date) -> dict[str, str]:
    """Record the first day each issue was seen in its milestone, as
    {issue_id: "milestone_id@YYYY-MM-DD"}. A changed milestone restarts the date; an issue
    seen with no milestone loses its entry. Linear's history is not relied on for this."""
    state = store.read_state(MILESTONE_SEEN_STATE)
    out = dict(state)
    for issue in issues:
        mid = issue.project_milestone_id
        if mid is None:
            out.pop(issue.id, None)
        elif out.get(issue.id, "").rpartition("@")[0] != mid:
            out[issue.id] = f"{mid}@{today.isoformat()}"
    if out != state:
        store.write_state(MILESTONE_SEEN_STATE, out)
    return out


# ------------------------------------------------------------------ sampling basis


def history_weeks(ctx: ComputeContext) -> list[Period]:
    """The last `mc_window_weeks` closed weeks: the one window for throughput samples and capacity ratios."""
    return closed_weeks(ctx)[-ctx.catalogue.params.mc_window_weeks:]


def team_weekly(ctx: ComputeContext, unit: Unit) -> list[float]:
    """Team throughput over `history_weeks`."""
    return weekly_series(ctx, unit, history_weeks(ctx))


def pooled_growth_ratio(ctx: ComputeContext, store: JsonlStore, unit: Unit) -> float | None:
    """Sum of growth / sum of done over completed projects with enough history."""
    min_weeks = ctx.catalogue.params.plan_min_history_weeks
    total_added = total_done = 0.0
    for p in store.load(Project):
        if p.status != "completed":
            continue
        s = project_series(ctx, p.id, unit, start_date=p.start_date)
        if len(s.weeks) < min_weeks:
            continue
        total_added += sum(s.added)
        total_done += sum(s.done)
    return total_added / total_done if total_done > 0 else None


def sample_basis(
    series: ProjectSeries,
    team_samples: list[float],
    share: float,
    pooled_ratio: float | None,
    params: CatalogueParams,
) -> tuple[list[float], list[float], Basis]:
    """Done and added samples for one project, and where each came from (§7.5). Growth is the
    project's own only with `plan_min_history_weeks` weeks after the baseline, sampled from those
    weeks alone (Ruling Q15); the done basis counts every week."""
    enough = len(series.weeks) >= params.plan_min_history_weeks
    own = list(series.done[-params.plan_own_window_weeks:])
    if enough and any(d > 0 for d in own):  # the sampled weeks, not the whole series (sweep I3)
        done, done_basis = own, "own"
    else:
        done, done_basis = [x * share for x in team_samples], "assumed"
    post = series.added[series.growth_from:]
    if len(post) >= params.plan_min_history_weeks:
        add, growth = list(post[-OWN_ADDED_WEEKS:]), "own"
    elif pooled_ratio is not None:
        add, growth = [d * pooled_ratio for d in done], "borrowed"
    else:
        add, growth = [0.0], "unknown"
    return done, add, Basis(done_basis, growth)


# ------------------------------------------------------------------ unit choice


def _latest_calibration(store: JsonlStore, team: str) -> dict[str, float]:
    """Latest valued window calibration per segment ("items", "points") from snapshots."""
    rows: list[MetricRow] = []
    snap = store.root / SNAPSHOT_DIR
    for path in sorted(snap.glob("*.jsonl")) if snap.exists() else []:
        for obj in store.read_partition(f"{SNAPSHOT_DIR}/{path.name}").values():
            if (obj.get("metric_id") == CALIBRATION and obj.get("team") == team
                    and obj.get("scope") == "team" and obj.get("period_kind") == "window"
                    and obj.get("segment") in ("items", "points")):
                rows.append(MetricRow.model_validate({k: v for k, v in obj.items() if k != "id"}))
    if not rows:
        return {}
    newest = max(r.method_version for r in rows)
    out: dict[str, float] = {}
    for seg in ("items", "points"):
        seg_rows = [r for r in rows if r.segment == seg and r.method_version == newest]
        if seg_rows:
            latest = max(seg_rows, key=lambda r: (r.period_start, r.period))
            if latest.value is not None:
                out[seg] = latest.value
    return out


def choose_unit(store: JsonlStore, team: str, requested: str, estimates_ok: bool,
                unestimated: bool = False) -> tuple[Unit, str]:
    """Points only when asked for, or on "auto" when estimates are configured and points'
    backtest calibration is closer to 85% than items' by more than 5 percentage points.
    A team that does not estimate (`scale: none`) always plans in items (Ruling S9)."""
    if unestimated:
        return "items", "items: the team does not estimate"
    if requested == "points":
        return "points", "points: requested"
    if requested == "items":
        return "items", "items: requested"
    if not estimates_ok:
        return "items", "items: estimates not configured"
    cal = _latest_calibration(store, team)
    if "items" not in cal or "points" not in cal:
        return "items", "items: not enough backtests"
    items, pts = cal["items"], cal["points"]
    shown = f"({pts:.0%} vs {items:.0%})"
    if abs(pts - CALIBRATION_GOAL) < abs(items - CALIBRATION_GOAL) - CALIBRATION_MARGIN:
        return "points", f"points: better calibrated {shown}"
    return "items", f"items: points not better calibrated {shown}"
