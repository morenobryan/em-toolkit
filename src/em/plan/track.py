"""Project tracking (spec §7.7, §7.9): daily snapshots, early-warning flags, status and the
weekly report facts.

`em plan snapshot` stores one `PlanSnapshot` per tracked project per day. Flags and status are
judged from those snapshots. For a fixed-date project "the chance" is the MVP's chance. The report
carries issue keys, titles and project names only: never assignees, person names or per-person
time off.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import ClassVar, Literal
from zoneinfo import ZoneInfo

from pydantic import field_serializer, model_serializer

from em.calendar import is_working_day, next_working_day, previous_working_day
from em.compute import write_snapshots
from em.config import TeamConfig
from em.metrics.rows import ComputeContext, MetricRow, point_in_time_row
from em.model import Project, Record
from em.periods import week_period
from em.plan.config import PlanFlags, PlanningConfig, TrackedProject
from em.plan.context import plan_context
from em.plan.forecasts import ProjectForecast, backtest_rows, forecast_project
from em.plan.history import ProjectSeries, project_series, update_milestone_seen
from em.plan.sprint import plan_sprint, sprint_json
from em.plan.timeoff import TimeOff, active_time_off
from em.public import Number, PublicModel
from em.store.jsonl import JsonlStore

AT_RISK_METRIC = "plan.projects_at_risk"
NO_TRACKED = "No tracked projects"
NO_LAST_WEEK = "no snapshot from last week"
WARNINGS = frozenset({"low_chance", "sharp_drop", "scope_outrunning"})  # flags 1-3: count as at risk
ON_TRACK_FROM = 0.70  # Global Constraints: on track = chance >= 0.70 with no warning flag
OFF_TRACK_BELOW = 0.40
LAST_WEEK_DAYS = 7
LAST_WEEK_SLACK = 3  # Ruling Q10: the snapshot closest to 7 days back, within ±3 days
BANDS = ("will", "coin", "wont")

FlagKind = Literal["low_chance", "sharp_drop", "scope_outrunning", "no_target", "thin_data", "stale",
                   "no_mvp", "target_passed"]
Status = Literal["on_track", "at_risk", "off_track", "mvp_undefined", "unknown"]


class PlanSnapshot(Record):
    SOURCE: ClassVar[str] = "em"
    ENTITY: ClassVar[str] = "plan_snapshots"
    PARTITION_FIELD: ClassVar[str | None] = "day"

    id: str  # {team}:{project_id}:{day}; a rerun the same day replaces the record
    team: str
    project_id: str
    name: str | None
    kind: str
    day: date
    found: bool = True
    target: date | None
    unit: str
    chance: float | None
    mvp_chance: float | None
    p50: date | None
    p85: date | None
    p95: date | None
    remaining: float
    mvp_remaining: float | None  # None: not fixed date, or no MVP milestone
    added_4w: float
    done_4w: float
    basis_done: str
    basis_growth: str
    mvp_basis_growth: str | None = None
    bands: dict[str, int]
    # MVP issues by band in the MVP model (Ruling Q16), as {key, title}; None: no MVP, or a
    # snapshot from before these were stored.
    mvp_will: list[dict[str, str]] | None = None
    mvp_at_risk: list[dict[str, str]] | None = None


@dataclass(frozen=True)
class Flag:
    project_id: str
    kind: FlagKind
    text: str


def _pct(x: float) -> str:
    return f"{x:.0%}"


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _today(ctx: ComputeContext) -> date:
    return ctx.now.astimezone(ZoneInfo(ctx.team.timezone)).date()


# ------------------------------------------------------------------ snapshots


def snapshot_of(fc: ProjectForecast, series: ProjectSeries, team: str) -> PlanSnapshot:
    mvp = fc.mvp if fc.mvp is not None and fc.mvp.found else None
    bands = dict.fromkeys(BANDS, 0)
    for _, _, b in fc.ranked:
        bands[b] += 1
    p50, p85, p95 = fc.finish
    will, at_risk = mvp_lists(fc)
    return PlanSnapshot(
        id=f"{team}:{fc.project_id}:{fc.today.isoformat()}", team=team, project_id=fc.project_id,
        name=fc.name, kind=fc.kind, day=fc.today, found=fc.found, target=fc.target, unit=fc.unit,
        chance=fc.chance, mvp_chance=mvp.chance if mvp else None, p50=p50, p85=p85, p95=p95,
        remaining=fc.remaining, mvp_remaining=mvp.remaining if mvp else None,
        added_4w=float(sum(series.added[-4:])), done_4w=float(sum(series.done[-4:])),
        basis_done=fc.basis.done, basis_growth=fc.basis.growth,
        mvp_basis_growth=mvp.basis.growth if mvp and mvp.basis else None, bands=bands,
        mvp_will=will, mvp_at_risk=at_risk)


def mvp_lists(fc: ProjectForecast) -> tuple[list[dict[str, str]] | None, list[dict[str, str]] | None]:
    """(will make it, at risk: coin flip or won't) among the MVP issues, banded in the MVP model."""
    if fc.mvp is None or not fc.mvp.found:
        return None, None
    will = [{"key": r.key, "title": r.title} for r, _, b in fc.mvp.ranked if b == "will"]
    at_risk = [{"key": r.key, "title": r.title} for r, _, b in fc.mvp.ranked if b != "will"]
    return will, at_risk


def tracked_chance(s: PlanSnapshot) -> float | None:
    """The chance flags and status judge: the MVP's for a fixed-date project."""
    return s.mvp_chance if s.kind == "fixed_date" else s.chance


def history_of(snapshots: Iterable[PlanSnapshot], team: str, project_id: str, today: date) -> list[PlanSnapshot]:
    """One project's snapshots up to `today`, oldest first."""
    return sorted((s for s in snapshots if s.team == team and s.project_id == project_id and s.day <= today),
                  key=lambda s: s.day)


def judged_history(stored: Iterable[PlanSnapshot], fc: ProjectForecast, series: ProjectSeries, team: str,
                   today: date) -> list[PlanSnapshot]:
    """The snapshots flags and status are judged on: the stored ones up to `today` (the previous
    evening's sync), or today's forecast before the first sync."""
    return history_of(stored, team, fc.project_id, today) or [snapshot_of(fc, series, team)]


def last_week_snapshot(history: Iterable[PlanSnapshot], today: date) -> PlanSnapshot | None:
    """The snapshot closest to 7 days before `today`, within ±3 days; ties go to the earlier one."""
    mark = today - timedelta(days=LAST_WEEK_DAYS)
    near = [s for s in history if abs((s.day - mark).days) <= LAST_WEEK_SLACK]
    return min(near, key=lambda s: (abs((s.day - mark).days), s.day), default=None)


# ------------------------------------------------------------------ flags and status


def _sharp_drop(hist: list[PlanSnapshot], cur: PlanSnapshot, chance: float, cfg: PlanFlags,
                today: date) -> Flag | None:
    since = today - timedelta(days=cfg.drop_days)
    window = [(s.day, c) for s in hist if since <= s.day <= cur.day and (c := tracked_chance(s)) is not None]
    peak = max(c for _, c in window)
    if round((peak - chance) * 100, 6) < cfg.drop_points:  # rounding: 0.80 - 0.60 is 20 points
        return None
    peak_day = max(d for d, c in window if c == peak)
    return Flag(cur.project_id, "sharp_drop",
                f"Chance fell from {_pct(peak)} to {_pct(chance)} in {(cur.day - peak_day).days} days")


def flags_for(history: list[PlanSnapshot], series: ProjectSeries, cfg: PlanFlags, today: date,
              holidays: Iterable[date]) -> list[Flag]:
    """Early-warning flags for one project, judged on its latest snapshot (§7.7)."""
    if not history:
        return []
    hist = sorted(history, key=lambda s: s.day)
    cur = hist[-1]
    pid = cur.project_id
    chance = tracked_chance(cur)
    out: list[Flag] = []
    if chance is not None and chance < cfg.min_chance:
        out.append(Flag(pid, "low_chance", f"Chance {_pct(chance)} is below {_pct(cfg.min_chance)}"))
    if chance is not None and (drop := _sharp_drop(hist, cur, chance, cfg, today)) is not None:
        out.append(drop)
    n = cfg.growth_weeks
    if n > 0 and len(series.weeks) >= n and all(a > d for a, d in zip(series.added[-n:], series.done[-n:])):
        out.append(Flag(pid, "scope_outrunning", f"Scope added exceeded work done in each of the last {n} weeks"))
    if cur.target is None:
        out.append(Flag(pid, "no_target", "No target date set"))
    thin = []
    if cur.basis_done == "assumed":
        thin.append("work rate assumed from team throughput")
    if cur.basis_growth == "unknown":
        thin.append("scope growth unknown")
    if cur.kind == "fixed_date" and cur.mvp_basis_growth == "unknown":
        thin.append("MVP scope growth unknown")
    if thin:
        out.append(Flag(pid, "thin_data", "Thin data: " + "; ".join(thin)))
    if cur.day < previous_working_day(today, holidays):
        out.append(Flag(pid, "stale", f"Latest snapshot is from {cur.day.isoformat()}"))
    if cur.found and cur.kind == "fixed_date" and cur.mvp_remaining is None:
        out.append(Flag(pid, "no_mvp", "No MVP milestone set"))
    if cur.target is not None and cur.target < today and cur.remaining > 0:
        out.append(Flag(pid, "target_passed", f"Target date {cur.target.isoformat()} has passed"))
    return out


def status(chance: float | None, flags: Iterable[Flag]) -> Status:
    """On track: chance >= 0.70 and no warning flag. At risk: 0.40 <= chance < 0.70, or a warning
    flag. Off track: chance < 0.40. A fixed-date project without an MVP is `mvp_undefined`."""
    kinds = {f.kind for f in flags}
    if "no_mvp" in kinds:
        return "mvp_undefined"
    if chance is None:
        return "unknown"
    if chance < OFF_TRACK_BELOW:
        return "off_track"
    if chance < ON_TRACK_FROM or kinds & WARNINGS:
        return "at_risk"
    return "on_track"


def projects_at_risk_row(team: TeamConfig, today: date, flags_by_project: dict[str, list[Flag]],
                         n_tracked: int, now: datetime) -> MetricRow:
    """The dashboard count of tracked projects with a low-chance, sharp-drop or scope flag."""
    at_risk = sum(1 for flags in flags_by_project.values() if any(f.kind in WARNINGS for f in flags))
    row = point_in_time_row(AT_RISK_METRIC, team, today, at_risk, n_tracked, now)
    if n_tracked == 0:
        row = row.model_copy(update={"status": "not_configured", "value": None, "extras": {"reason": NO_TRACKED}})
    return row


# ------------------------------------------------------------------ sync and report


def tracked_series(ctx: ComputeContext, projects: dict[str, Project], project_id: str, unit: str) -> ProjectSeries:
    proj = projects.get(project_id)
    if proj is None:
        return ProjectSeries(weeks=[], done=[], added=[])
    return project_series(ctx, project_id, unit, start_date=proj.start_date)  # type: ignore[arg-type]


def record_snapshots(store: JsonlStore, ctx: ComputeContext, cfg: PlanningConfig, holidays: Iterable[date],
                     time_off: Iterable[TimeOff]) -> int:
    """Record milestone membership, forecast and snapshot every tracked project, then write the
    at-risk count and the planning backtests (once per unit in use). Returns rows changed.
    Membership comes first so the first run of a day forecasts as a rerun would (Ruling Q15: a
    milestone's first-seen date sets its growth baseline)."""
    holidays, time_off = list(holidays), list(time_off)
    today = _today(ctx)
    update_milestone_seen(store, ctx.issues, today)
    projects = {p.id: p for p in store.load(Project)}
    snaps: list[PlanSnapshot] = []
    series: dict[str, ProjectSeries] = {}
    units: set[str] = set()
    for tp in cfg.projects_for(ctx.team.key):
        fc = forecast_project(ctx, store, cfg, tp, holidays, time_off)
        series[tp.linear_project_id] = tracked_series(ctx, projects, tp.linear_project_id, fc.unit)
        snaps.append(snapshot_of(fc, series[tp.linear_project_id], ctx.team.key))
        units.add(fc.unit)
    changed = store.upsert(snaps)
    stored = store.load(PlanSnapshot)
    flags = {pid: flags_for(history_of(stored, ctx.team.key, pid, today), s, cfg.flags, today, holidays)
             for pid, s in series.items()}
    rows = [projects_at_risk_row(ctx.team, today, flags, len(cfg.projects_for(ctx.team.key)), ctx.now)]
    for unit in sorted(units):
        rows += backtest_rows(ctx, store, unit)  # type: ignore[arg-type]
    return changed + write_snapshots(store, rows)


# ------------------------------------------------------------------ report model (shareable)


class ReportFlag(PublicModel):
    kind: FlagKind
    text: str


class ReportIssue(PublicModel):
    key: str
    title: str


class ReportBands(PublicModel):
    will: int
    coin: int
    wont: int


class ReportFinish(PublicModel):
    p50: date | None
    p85: date | None
    p95: date | None


class ReportMvp(PublicModel):
    found: bool
    name: str | None
    chance: Number | None
    remaining: Number | None
    will: list[ReportIssue]
    at_risk: list[ReportIssue]


class ReportChanges(PublicModel):
    since: date
    chance_then: Number | None
    chance_now: Number | None
    remaining_then: Number
    remaining_now: Number
    scope_added: Number


class ReportChangesMvp(ReportChanges):
    """A fixed-date project's changes also carry the MVP's remaining work."""
    mvp_remaining_then: Number | None
    mvp_remaining_now: Number | None


class ReportProject(PublicModel):
    project_id: str
    name: str | None
    kind: str
    status: Status
    snapshot_day: date
    target: date | None
    unit: str
    chance: Number | None
    tracked_chance: Number | None
    project_bands: ReportBands
    finish: ReportFinish
    remaining: Number
    mvp: ReportMvp | None
    changes: ReportChangesMvp | ReportChanges | None
    changes_note: str | None
    flags: list[ReportFlag]
    notes: list[str]


class ReportCapacitySources(PublicModel):
    """People with time off in the sprint, per source: only the sources that have any are present."""
    calendar: int | None = None
    hr: int | None = None
    manual: int | None = None

    @model_serializer
    def _present_only(self) -> dict[str, int]:
        return {k: v for k, v in (("calendar", self.calendar), ("hr", self.hr), ("manual", self.manual))
                if v is not None}


class ReportCapacity(PublicModel):
    person_days: Number
    people_out: int
    sources: ReportCapacitySources
    no_data: bool


class ReportCandidate(PublicModel):
    id: str
    key: str
    title: str
    size: Number
    mvp: bool


class ReportSprint(PublicModel):
    start: date
    end: date
    weeks: int
    source: Literal["cycle", "weeks"]
    cycle_number: int | None
    days_left: int | None
    unit: str
    unit_reason: str
    low: Number | None
    high: Number | None
    pulled_in: Number
    status: Literal["comfortable", "stretch", "over", "no_candidates", "no_history"]
    note: Literal["no history yet"] | None = None  # present in the output only when set

    @model_serializer(mode="wrap")
    def _note_only_when_set(self, handler):
        out = handler(self)
        if out.get("note") is None:
            out.pop("note", None)
        return out
    capacity: ReportCapacity
    calendars_not_read: int
    ratio: Number
    adjusted_since: date | None
    candidates: list[ReportCandidate]


class PlanReport(PublicModel):
    today: date
    data_as_of: datetime | None
    projects: list[ReportProject]
    sprint: ReportSprint

    @field_serializer("data_as_of")
    def _iso_data_as_of(self, value: datetime | None) -> str | None:
        return value.isoformat() if value is not None else None  # "+00:00", as the report always printed it


def _flag_json(flags: list[Flag]) -> list[dict]:
    return [{"kind": f.kind, "text": f.text} for f in flags]


def project_flags(store: JsonlStore, ctx: ComputeContext, cfg: PlanningConfig,
                  holidays: Iterable[date]) -> list[dict]:
    """Each tracked project's status and flags from its stored snapshots (no new forecast)."""
    holidays = list(holidays)
    today = _today(ctx)
    projects = {p.id: p for p in store.load(Project)}
    stored = store.load(PlanSnapshot)
    out = []
    for tp in cfg.projects_for(ctx.team.key):
        pid = tp.linear_project_id
        hist = history_of(stored, ctx.team.key, pid, today)
        cur = hist[-1] if hist else None
        series = tracked_series(ctx, projects, pid, cur.unit if cur else "items")
        flags = flags_for(hist, series, cfg.flags, today, holidays)
        out.append({"project_id": pid, "name": cur.name if cur else None, "kind": tp.kind,
                    "snapshot_day": _iso(cur.day if cur else None),
                    "chance": tracked_chance(cur) if cur else None,
                    "status": status(tracked_chance(cur), flags) if cur else "unknown",
                    "flags": _flag_json(flags)})
    return out


def _scope_added(series: ProjectSeries, since: date, tz: str) -> float:
    """Growth in the closed weeks that ended after `since`."""
    return float(sum(a for w, a in zip(series.weeks, series.added)
                     if week_period(w, tz).end.astimezone(ZoneInfo(tz)).date() > since))


def _changes(then: PlanSnapshot | None, cur: PlanSnapshot, series: ProjectSeries,
             tz: str) -> ReportChanges | ReportChangesMvp | None:
    if then is None:
        return None
    out = {"since": then.day, "chance_then": tracked_chance(then), "chance_now": tracked_chance(cur),
           "remaining_then": then.remaining, "remaining_now": cur.remaining,
           "scope_added": _scope_added(series, then.day, tz)}
    if cur.kind == "fixed_date":
        return ReportChangesMvp(**out, mvp_remaining_then=then.mvp_remaining, mvp_remaining_now=cur.mvp_remaining)
    return ReportChanges(**out)


def _report_project(store: JsonlStore, ctx: ComputeContext, cfg: PlanningConfig, tp: TrackedProject,
                    today: date, holidays: list[date], time_off: list[TimeOff], projects: dict[str, Project],
                    stored: list[PlanSnapshot]) -> ReportProject:
    fc = forecast_project(ctx, store, cfg, tp, holidays, time_off)
    series = tracked_series(ctx, projects, tp.linear_project_id, fc.unit)
    # The numbers come from the latest stored snapshot (the previous evening's sync), so the
    # report matches the flags; before the first sync, from today's forecast.
    hist = judged_history(stored, fc, series, ctx.team.key, today)
    cur = hist[-1]
    flags = flags_for(hist, series, cfg.flags, today, holidays)
    then = last_week_snapshot(hist[:-1], today)
    mvp = None
    if tp.kind == "fixed_date":
        # The lists come with the chance, from the same snapshot; one stored before they were
        # recorded falls back to today's forecast.
        will, at_risk = (cur.mvp_will, cur.mvp_at_risk) if cur.mvp_will is not None else mvp_lists(fc)
        mvp = ReportMvp(found=cur.mvp_remaining is not None, name=fc.mvp.name if fc.mvp else None,
                        chance=cur.mvp_chance, remaining=cur.mvp_remaining,
                        will=[ReportIssue(**i) for i in will or []], at_risk=[ReportIssue(**i) for i in at_risk or []])
    return ReportProject(
        project_id=tp.linear_project_id, name=cur.name, kind=tp.kind,
        status=status(tracked_chance(cur), flags), snapshot_day=cur.day,
        target=cur.target, unit=cur.unit, chance=cur.chance,
        tracked_chance=tracked_chance(cur), project_bands=ReportBands(**cur.bands),
        finish=ReportFinish(p50=cur.p50, p85=cur.p85, p95=cur.p95),
        remaining=cur.remaining, mvp=mvp,
        changes=_changes(then, cur, series, ctx.team.timezone),
        changes_note=None if then is not None else NO_LAST_WEEK,
        flags=[ReportFlag(kind=f.kind, text=f.text) for f in flags], notes=list(fc.notes))


_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri")


def update_due(today: date, weekday: str, holidays: Iterable[date]) -> dict:
    """Is the stakeholder update due on `today` (team-local date)? It is due on `weekday` of today's ISO
    week, shifted to the next working day of the same week when that day is a holiday."""
    holidays = list(holidays)
    day = today - timedelta(days=today.weekday()) + timedelta(days=_WEEKDAYS.index(weekday))
    if not is_working_day(day, holidays):
        day = next_working_day(day, holidays)
    iso = today.isocalendar()
    due = day == today and day.isocalendar()[:2] == iso[:2]
    return {"due": due, "week": f"{iso[0]}-W{iso[1]:02d}", "weekday": weekday}


def plan_report(store: JsonlStore, ctx: ComputeContext, cfg: PlanningConfig, today: date,
                holidays: Iterable[date], time_off: Iterable[TimeOff]) -> PlanReport:
    """Facts for the weekly stakeholder update (§7.9): per project status, range or MVP contents,
    changes since last week and flags, plus the sprint summary. No person names."""
    holidays, time_off = list(holidays), list(time_off)
    projects = {p.id: p for p in store.load(Project)}
    stored = store.load(PlanSnapshot)
    linear = ctx.data_as_of.get("linear")
    # The sprint block is `sprint_json` (shared with `em plan sprint`), validated into its public model so
    # a key added there can't reach the report without being modelled here.
    return PlanReport(
        today=today, data_as_of=linear,
        projects=[_report_project(store, ctx, cfg, tp, today, holidays, time_off, projects, stored)
                  for tp in cfg.projects_for(ctx.team.key)],
        sprint=ReportSprint.model_validate(sprint_json(plan_sprint(ctx, store, holidays, time_off))))


def report_model(config: Path, data: Path, team: str | None,
                 now: datetime | Callable[[], datetime]) -> PlanReport:
    """The stakeholder-update facts for the one configured team, as `em plan report` builds them. Raises
    `ValueError`, `OSError` or `yaml.YAMLError`; the CLI turns them into its error message."""
    cfg, store, ctx, holidays = plan_context(config, data, team, now)
    today = ctx.now.astimezone(ZoneInfo(ctx.team.timezone)).date()
    return plan_report(store, ctx, cfg, today, holidays, active_time_off(store))
