"""Project forecasts with scope growth (spec §7.5) and the fixed-date view (§7.6).

"When will it be done?" runs `simulate_scope` over all remaining scope. "What fits by the date?"
runs `simulate_by_date` over the ranked remaining issues. A fixed-date project's tracked number is
the MVP milestone's chance, modelled with the milestone's own growth (Ruling Q5). Output carries
issue keys, titles and the project name only, never assignees or person names.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from em.metrics.forecast import Unit, _closed_weeks, weekly_series
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.model import Issue, Project, ProjectMilestone
from em.periods import Period, week_period
from em.plan.capacity import week_ratios
from em.plan.config import PlanningConfig, TrackedProject, resolve_milestone
from em.plan.history import (
    MILESTONE_SEEN_STATE,
    Basis,
    ProjectSeries,
    choose_unit,
    history_weeks,
    median_points,
    pooled_growth_ratio,
    project_series,
    sample_basis,
    size_of,
    team_weekly,
)
from em.plan.sim import (
    ByDateSim,
    band,
    chance_within,
    finish_percentiles,
    item_chances,
    simulate_by_date,
    simulate_scope,
)
from em.plan.sprint import RankedIssue, rank_issues
from em.plan.timeoff import TimeOff
from em.store.jsonl import JsonlStore
from em.team import local_dates

BACKTEST_METRIC = "plan.backtest_calibration"
INACTIVE = ("completed", "canceled")

NOTE_NOT_FOUND = "Project not found in Linear data"
NOTE_NO_REMAINING = "No remaining scope"
NOTE_TARGET_PASSED = "Target date has passed"
NOTE_NO_MVP = "No MVP milestone set"
NOTE_GROWTH_UNKNOWN = "scope growth unknown — the forecast assumes no new scope"
NOTE_GROWTH_BORROWED = "scope growth borrowed from team history"
NOTE_SHARE_ASSUMED = "work rate assumed: {share:.0%} of team throughput"


def weeks_until(today: date, d: date) -> int:
    return max(0, (d - today).days // 7)


@dataclass
class MvpForecast:
    milestone_id: str | None
    name: str | None
    found: bool
    remaining: float
    chance: float | None


@dataclass
class ProjectForecast:
    project_id: str
    name: str | None
    kind: str
    found: bool
    target: date | None
    today: date
    unit: str
    unit_reason: str
    remaining: float
    added_expected: float
    basis: Basis
    finish: tuple[date | None, date | None, date | None]  # P50/P85/P95; None: beyond the horizon
    chance: float | None
    mvp: MvpForecast | None
    ranked: list[tuple[RankedIssue, float, str]]
    notes: list[str]
    inputs: dict


# ------------------------------------------------------------------ helpers


def _is_open(ctx: ComputeContext, issue: Issue) -> bool:
    t = ctx.timelines.get(issue.id)
    return t is None or (t.done_at is None and not t.canceled)


def default_share(cfg: PlanningConfig, projects: Iterable[Project]) -> float:
    """1 / the number of tracked projects still active in Linear (Ruling Q6)."""
    status = {p.id: p.status for p in projects}
    active = [tp for tp in cfg.projects if status.get(tp.linear_project_id) not in INACTIVE]
    return 1.0 / max(1, len(active))


def _own_ratio(series: ProjectSeries, min_weeks: int) -> float | None:
    """The project's own growth / done ratio, when it has enough history."""
    if len(series.weeks) < min_weeks or sum(series.done) <= 0:
        return None
    return sum(series.added) / sum(series.done)


def _chance(sim, remaining: float, today: date, target: date | None) -> float | None:
    if remaining <= 0:
        return 1.0
    if target is None:
        return None
    if target < today:
        return 0.0
    return chance_within(sim, weeks_until(today, target))


def _ratios(ctx: ComputeContext, today: date, weeks: int, holidays: list[date],
            time_off: list[TimeOff], extra_out_days: float) -> list[float]:
    """Capacity ratio of each forecast week; extra days out spread evenly (Ruling Q1)."""
    if weeks <= 0:
        return []
    future = [(today + timedelta(weeks=i), today + timedelta(weeks=i + 1)) for i in range(weeks)]
    hist = [local_dates(w, ctx.team.timezone) for w in history_weeks(ctx)]
    return week_ratios(ctx.team, future, hist, holidays, time_off, [extra_out_days / weeks] * weeks)


def _empty(tp: TrackedProject, today: date, notes: list[str]) -> ProjectForecast:
    return ProjectForecast(
        project_id=tp.linear_project_id, name=None, kind=tp.kind, found=False, target=tp.target,
        today=today, unit="items", unit_reason="", remaining=0.0, added_expected=0.0,
        basis=Basis("assumed", "unknown"), finish=(None, None, None), chance=None, mvp=None,
        ranked=[], notes=notes, inputs={})


# ------------------------------------------------------------------ forecast


def forecast_project(
    ctx: ComputeContext,
    store: JsonlStore,
    cfg: PlanningConfig,
    tp: TrackedProject,
    holidays: Iterable[date],
    time_off: Iterable[TimeOff],
    growth_mult: float = 1.0,
    extra_out_days: float = 0.0,
    target_override: date | None = None,
) -> ProjectForecast:
    params = ctx.catalogue.params
    today = ctx.now.astimezone(ZoneInfo(ctx.team.timezone)).date()
    projects = store.load(Project)
    proj = next((p for p in projects if p.id == tp.linear_project_id), None)
    if proj is None:
        return _empty(tp, today, [NOTE_NOT_FOUND])
    notes: list[str] = []

    unit, unit_reason = choose_unit(store, ctx.team.key, tp.unit,
                                    ctx.team.section_status("estimates") != "needs_review")
    med = median_points(ctx)
    open_issues = rank_issues(i for i in ctx.issues if i.project_id == proj.id and _is_open(ctx, i))

    # MVP milestone (fixed date only): the stored id, else the one named "MVP".
    milestone: ProjectMilestone | None = None
    if tp.kind == "fixed_date":
        milestones = store.load(ProjectMilestone)
        if tp.mvp_milestone is not None:
            milestone = next((m for m in milestones if m.id == tp.mvp_milestone and m.project_id == proj.id), None)
        else:
            milestone = resolve_milestone(milestones, proj.id, None)

    def size(i: Issue) -> float:
        t = ctx.timelines.get(i.id)
        return size_of(t, unit, med) if t is not None else (1.0 if unit == "items" else med)

    ranked_issues = [RankedIssue(id=i.id, key=i.key, title=i.title, size=size(i),
                                 mvp=milestone is not None and i.project_milestone_id == milestone.id)
                     for i in open_issues]
    sizes = [r.size for r in ranked_issues]
    mvp_flags = [r.mvp for r in ranked_issues]
    remaining = sum(sizes)

    # Sampling basis (§7.5).
    series = project_series(ctx, proj.id, unit, start_date=proj.start_date)
    team_samples = team_weekly(ctx, unit)
    share = tp.share if tp.share is not None else default_share(cfg, projects)
    pooled = pooled_growth_ratio(ctx, store, unit)
    done_samples, add_samples, basis = sample_basis(series, team_samples, share, pooled, params)
    if not done_samples:
        done_samples = [0.0]
    if basis.done == "assumed":
        notes.append(NOTE_SHARE_ASSUMED.format(share=share))
    if basis.growth == "borrowed":
        notes.append(NOTE_GROWTH_BORROWED)
    elif basis.growth == "unknown":
        notes.append(NOTE_GROWTH_UNKNOWN)

    target = (target_override or tp.target
              or (milestone.target_date if milestone is not None else None)
              or proj.target_date)
    weeks_to_target = weeks_until(today, target) if target is not None else None
    horizon = params.plan_horizon_weeks
    ratios = _ratios(ctx, today, weeks_to_target if target is not None else horizon,
                     list(holidays), list(time_off), extra_out_days)
    trials, seed = params.mc_trials, params.seed

    sim = simulate_scope(remaining, done_samples, add_samples, ratios, trials, seed, horizon, growth_mult)
    finish = tuple(today + timedelta(weeks=w) if w is not None else None for w in finish_percentiles(sim))
    chance = _chance(sim, remaining, today, target)
    if remaining <= 0:
        notes.append(NOTE_NO_REMAINING)
    elif target is not None and target < today:
        notes.append(NOTE_TARGET_PASSED)

    mvp: MvpForecast | None = None
    if tp.kind == "fixed_date":
        if milestone is None:
            mvp = MvpForecast(milestone_id=None, name=None, found=False, remaining=0.0, chance=None)
            notes.append(NOTE_NO_MVP)
        else:
            mvp = _mvp_forecast(ctx, store, proj, milestone, unit, series, team_samples, share, pooled,
                                done_samples, sizes, mvp_flags, ratios, today, target, growth_mult)

    ranked: list[tuple[RankedIssue, float, str]] = []
    if weeks_to_target is not None:
        by_date = simulate_by_date(remaining, done_samples, add_samples, ratios, weeks_to_target,
                                   trials, seed, growth_mult)
        ranked = [(r, c, band(c, params.plan_band_high, params.plan_band_low))
                  for r, c in zip(ranked_issues, item_chances(by_date, sizes))]

    return ProjectForecast(
        project_id=proj.id, name=proj.name, kind=tp.kind, found=True, target=target, today=today,
        unit=unit, unit_reason=unit_reason, remaining=remaining, added_expected=sim.added_mean,
        basis=basis, finish=finish, chance=chance, mvp=mvp, ranked=ranked, notes=notes,
        inputs={"remaining": remaining, "done_samples": done_samples, "add_samples": add_samples,
                "ratios": ratios, "weeks_to_target": weeks_to_target, "sizes": sizes,
                "mvp_flags": mvp_flags, "seed": seed, "trials": trials, "horizon": horizon})


def _mvp_forecast(ctx, store, proj, milestone, unit, project_series_, team_samples, share, pooled,
                  done_samples, sizes, mvp_flags, ratios, today, target, growth_mult) -> MvpForecast:
    """The MVP milestone's chance: project work rate, the milestone's own growth, or growth
    borrowed from the project (enough history) or else the team (Ruling Q5)."""
    params = ctx.catalogue.params
    m_series = project_series(ctx, proj.id, unit, milestone_id=milestone.id,
                              milestone_seen=store.read_state(MILESTONE_SEEN_STATE),
                              start_date=proj.start_date)
    own = _own_ratio(project_series_, params.plan_min_history_weeks)
    borrowed = own if own is not None else pooled
    _, m_add, m_basis = sample_basis(m_series, team_samples, share, borrowed, params)
    if m_basis.growth == "borrowed":
        # Scale the borrowed ratio by the work rate this forecast actually uses.
        m_add = [d * borrowed for d in done_samples]
    m_remaining = sum(s for s, f in zip(sizes, mvp_flags) if f)
    sim = simulate_scope(m_remaining, done_samples, m_add, ratios, params.mc_trials, params.seed,
                         params.plan_horizon_weeks, growth_mult)
    return MvpForecast(milestone_id=milestone.id, name=milestone.name, found=True,
                       remaining=m_remaining, chance=_chance(sim, m_remaining, today, target))


def by_date_sim(fc: ProjectForecast, growth_mult: float = 1.0) -> ByDateSim | None:
    """Re-run the by-date simulation from a forecast's inputs (deterministic: same seed)."""
    i = fc.inputs
    if not i or i["weeks_to_target"] is None:
        return None
    return simulate_by_date(i["remaining"], i["done_samples"], i["add_samples"], i["ratios"],
                            i["weeks_to_target"], i["trials"], i["seed"], growth_mult)


# ------------------------------------------------------------------ backtests


def _team_samples_before(ctx: ComputeContext, unit: Unit, closed: list[Period], week: str) -> list[float]:
    start = week_period(week, ctx.team.timezone).start
    prior = [w for w in closed if w.end <= start][-ctx.catalogue.params.mc_window_weeks:]
    return weekly_series(ctx, unit, prior) if prior else []


def backtest_rows(ctx: ComputeContext, store: JsonlStore, unit: Unit) -> list[MetricRow]:
    """How often a completed project's actual finish fell within the P85 forecast made at past
    weeks, with growth modelled (`growth`) and without (`no_growth`). n = windows."""
    closed = _closed_weeks(ctx)
    if not closed:
        return []
    params = ctx.catalogue.params
    min_weeks = params.plan_min_history_weeks
    hits = {"growth": 0, "no_growth": 0}
    n = 0
    projects = 0
    for p in store.load(Project):
        if p.status != "completed":
            continue
        s = project_series(ctx, p.id, unit, start_date=p.start_date)
        if len(s.weeks) < min_weeks:
            continue
        last_done = max((i for i, d in enumerate(s.done) if d > 0), default=None)
        if last_done is None:
            continue
        used = False
        for k in range(min_weeks, len(s.weeks) - 1):
            # Remaining at the start of week k: the project ends with nothing left.
            remaining = sum(s.done[k:]) - sum(s.added[k:])
            if remaining <= 0 or k > last_done:
                continue
            actual = last_done - k + 1
            past = ProjectSeries(weeks=s.weeks[:k], done=s.done[:k], added=s.added[:k])
            # k >= min_weeks, so growth is always the project's own: no pooled ratio needed.
            done, add, _ = sample_basis(past, _team_samples_before(ctx, unit, closed, s.weeks[k]),
                                        1.0, None, params)
            if not done:
                continue
            for seg, adds in (("growth", add), ("no_growth", [0.0])):
                sim = simulate_scope(remaining, done, adds, [], params.mc_trials, params.seed,
                                     params.plan_horizon_weeks)
                p85 = finish_percentiles(sim)[1]
                if p85 is not None and actual <= p85:
                    hits[seg] += 1
            n += 1
            used = True
        projects += used
    latest = closed[-1]
    period = Period(kind="window", id=latest.id, start=latest.start, end=latest.end)
    extras = {"unit": unit, "projects": projects}
    return [make_row(ctx, BACKTEST_METRIC, period, hits[seg] / n if n else None, n, 1.0 if n else None,
                     segment=seg, extras=extras)
            for seg in ("growth", "no_growth")]
