"""Project scope history and the forecast sampling basis (spec §7.2, §7.4, §7.5).

Turns stored Linear issues and project-move events into each project's weekly `done` and
`added` series. Scope is dated by when an issue joined the project, not by when it was created.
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
from em.metrics.forecast import Unit, weekly_series
from em.metrics.rows import ComputeContext, MetricRow
from em.metrics.timeline import IssueTimeline
from em.model import Issue, IssueEvent, Project
from em.periods import week_id, weeks_between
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


def _project_events(issue_id: str, events: Iterable[IssueEvent]) -> list[IssueEvent]:
    return sorted((e for e in events if e.issue_id == issue_id and e.kind == "project"),
                  key=lambda e: (e.at, e.id))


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


def project_series(
    ctx: ComputeContext,
    project_id: str,
    unit: Unit,
    milestone_id: str | None = None,
    milestone_seen: dict[str, str] | None = None,
) -> ProjectSeries:
    """Weekly done and added scope (team timezone, closed weeks only).

    added = size joining - size leaving - size canceled; done = size whose done_at falls in
    the week. With `milestone_id`, members are the issues currently in that milestone, joined
    on their `milestone_seen` date or else the date they joined the project."""
    tz = ctx.team.timezone
    med = median_points(ctx) if unit == "points" else 1.0
    seen = milestone_seen or {}
    added: dict[str, float] = defaultdict(float)
    done: dict[str, float] = defaultdict(float)
    first: datetime | None = None
    for issue in ctx.issues:
        t = ctx.timelines.get(issue.id)
        if t is None:
            continue
        evs = _project_events(issue.id, ctx.events)
        if milestone_id is None:
            moves = _moves(issue, evs, project_id)
        elif issue.project_milestone_id == milestone_id:
            project_moves = _moves(issue, evs, issue.project_id) if issue.project_id else []
            fallback = min((at for at, s in project_moves if s > 0), default=issue.created_at)
            moves = [(_seen_start(seen.get(issue.id), milestone_id, tz) or fallback, 1)]
        else:
            moves = []
        if not moves:
            continue
        size = size_of(t, unit, med)
        for at, sign in moves:
            added[week_id(at, tz)] += sign * size
            if sign > 0 and (first is None or at < first):
                first = at
        cancel = _canceled_at(issue, t)
        if cancel is not None and _member_at(moves, cancel):
            added[week_id(cancel, tz)] -= size
        if t.done_at is not None and not t.canceled and _member_at(moves, t.done_at):
            done[week_id(t.done_at, tz)] += size
    if first is None:
        return ProjectSeries(weeks=[], done=[], added=[])
    weeks = [w.id for w in weeks_between(first, ctx.now, tz) if w.end <= ctx.now]
    return ProjectSeries(weeks=weeks, done=[done[w] for w in weeks], added=[added[w] for w in weeks])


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


def team_weekly(ctx: ComputeContext, unit: Unit) -> list[float]:
    """The last `mc_window_weeks` closed weeks of team throughput."""
    return weekly_series(ctx, unit)[-ctx.catalogue.params.mc_window_weeks:]


def pooled_growth_ratio(ctx: ComputeContext, store: JsonlStore, unit: Unit) -> float | None:
    """Sum of added / sum of done over completed projects with enough history."""
    min_weeks = ctx.catalogue.params.plan_min_history_weeks
    total_added = total_done = 0.0
    for p in store.load(Project):
        if p.status != "completed":
            continue
        s = project_series(ctx, p.id, unit)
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
    """Done and added samples for one project, and where each came from (§7.5)."""
    enough = len(series.weeks) >= params.plan_min_history_weeks
    if enough and any(d > 0 for d in series.done):
        done, done_basis = list(series.done[-params.plan_own_window_weeks:]), "own"
    else:
        done, done_basis = [x * share for x in team_samples], "assumed"
    if enough:
        add, growth = list(series.added[-OWN_ADDED_WEEKS:]), "own"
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


def choose_unit(store: JsonlStore, team: str, requested: str, estimates_ok: bool) -> tuple[Unit, str]:
    """Points only when asked for, or on "auto" when estimates are configured and points'
    backtest calibration is closer to 85% than items' by more than 5 percentage points."""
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
