"""Project forecasts with scope growth (spec §7.5) and the fixed-date view (§7.6).

"When will it be done?" runs `simulate_scope` over all remaining scope. "What fits by the date?"
runs `simulate_by_date` over the ranked remaining issues. A fixed-date project's tracked number is
the MVP milestone's chance, modelled with the milestone's own growth (Ruling Q5). Output carries
issue keys, titles and the project name only, never assignees or person names.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from em.ceremonies.workdays import is_working_day
from em.metrics.forecast import Unit, _closed_weeks
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.model import Issue, Project, ProjectMilestone
from em.periods import Period
from em.plan.capacity import person_days, typical_week, week_ratios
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
BACKTEST_CACHE_STATE = "plan_backtest_cache"
INACTIVE = ("completed", "canceled")

NOTE_NOT_FOUND = "Project not found in Linear data"
NOTE_NO_REMAINING = "No remaining scope"
NOTE_TARGET_PASSED = "Target date has passed"
NOTE_NO_MVP = "No MVP milestone set"
NOTE_GROWTH_UNKNOWN = "scope growth unknown — the forecast assumes no new scope"
NOTE_GROWTH_BORROWED = "scope growth borrowed from team history"
NOTE_SHARE_ASSUMED = "work rate assumed: {share:.0%} of team throughput"
NOTE_COVERAGE = "estimate coverage {coverage:.0%}"


def weeks_until(today: date, d: date) -> int:
    """Forecast weeks to `d`, counted from today: ceil(days / 7), so a target 1-6 days out has a
    (partial) final week (Ruling Q14). 0 for today or a past date."""
    return max(0, -(-(d - today).days // 7))


def final_week_fraction(today: date, target: date, holidays: Iterable[date]) -> float:
    """The share of the final forecast week before `target` (Ruling Q14): working days in
    [final week start, target] over working days in the whole final week; 1.0 when that week has
    no working days. Capped at the whole week, so a target whole weeks out is unchanged."""
    n = weeks_until(today, target)
    if n <= 0:
        return 1.0
    hol = set(holidays)
    start = today + timedelta(weeks=n - 1)
    week = [start + timedelta(days=i) for i in range(7)]
    total = sum(1 for d in week if is_working_day(d, hol))
    if total == 0:
        return 1.0
    return sum(1 for d in week if d <= target and is_working_day(d, hol)) / total


@dataclass
class MvpForecast:
    milestone_id: str | None
    name: str | None
    found: bool
    remaining: float
    chance: float | None
    basis: Basis | None = None  # None when the milestone isn't found
    add_samples: list[float] = field(default_factory=list)  # the milestone's growth samples
    # MVP issues only, in rank order, banded by a by-date run over them with the MVP growth
    # (Ruling Q16); empty without a target.
    ranked: list[tuple[RankedIssue, float, str]] = field(default_factory=list)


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
    issues: list[RankedIssue] = field(default_factory=list)  # open issues in rank order, with or without a target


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
    """The project's own growth / done ratio over the weeks after its baseline (Ruling Q15), when
    there are enough of them."""
    done = series.done[series.growth_from:]
    if len(done) < min_weeks or sum(done) <= 0:
        return None
    return sum(series.added[series.growth_from:]) / sum(done)


def _chance(sim, remaining: float, today: date, target: date | None) -> float | None:
    if remaining <= 0:
        return 1.0
    if target is None:
        return None
    if target < today:
        return 0.0
    return chance_within(sim, weeks_until(today, target))


def _ratios(ctx: ComputeContext, today: date, weeks: int, holidays: list[date],
            time_off: list[TimeOff], extra_out_days: float, final_fraction: float = 1.0) -> list[float]:
    """Capacity ratio of each forecast week; extra days out spread evenly (Ruling Q1). The final
    week's ratio is scaled by `final_fraction`, the part of it before the target (Ruling Q14)."""
    if weeks <= 0:
        return []
    out = week_ratios(ctx.team, _future_weeks(today, weeks), _history(ctx), holidays, time_off,
                      [extra_out_days / weeks] * weeks)
    out[-1] *= final_fraction
    return out


def _future_weeks(today: date, weeks: int) -> list[tuple[date, date]]:
    return [(today + timedelta(weeks=i), today + timedelta(weeks=i + 1)) for i in range(weeks)]


def _history(ctx: ComputeContext) -> list[tuple[date, date]]:
    return [local_dates(w, ctx.team.timezone) for w in history_weeks(ctx)]


def capacity_weeks(ctx: ComputeContext, today: date, weeks: int, holidays: Iterable[date],
                   time_off: Iterable[TimeOff]) -> tuple[list[float], float]:
    """(person-days of each forecast week, person-days of the typical history week): what `_ratios`
    divides, so the planning page can redo the days-out adjustment exactly as `week_ratios` does."""
    holidays, time_off = list(holidays), list(time_off)
    days = [person_days(ctx.team, s, e, holidays, time_off).person_days for s, e in _future_weeks(today, weeks)]
    return days, typical_week(ctx.team, _history(ctx), holidays, time_off)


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
    if unit == "points" and open_issues:
        estimated = sum(1 for i in open_issues
                        if i.id in ctx.timelines and ctx.timelines[i.id].points is not None)
        notes.append(NOTE_COVERAGE.format(coverage=estimated / len(open_issues)))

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
    holidays = list(holidays)
    weeks_to_target = weeks_until(today, target) if target is not None else None
    final_fraction = final_week_fraction(today, target, holidays) if target is not None else 1.0
    horizon = params.plan_horizon_weeks
    ratios = _ratios(ctx, today, weeks_to_target if target is not None else horizon,
                     holidays, list(time_off), extra_out_days, final_fraction)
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
            mvp = _mvp_forecast(ctx, store, proj, milestone, unit, series, basis, team_samples, share, pooled,
                                done_samples, ranked_issues, ratios, today, target, weeks_to_target,
                                growth_mult)

    ranked: list[tuple[RankedIssue, float, str]] = []
    if weeks_to_target is not None:
        by_date = simulate_by_date(remaining, done_samples, add_samples, ratios, weeks_to_target,
                                   trials, seed, growth_mult)
        ranked = [(r, c, band(c, params.plan_band_high, params.plan_band_low))
                  for r, c in zip(ranked_issues, item_chances(by_date, sizes))]

    return ProjectForecast(
        project_id=proj.id, name=proj.name, kind=tp.kind, found=True, target=target, today=today,
        unit=unit, unit_reason=unit_reason, remaining=remaining, added_expected=sim.added_mean,
        basis=basis, finish=finish, chance=chance, mvp=mvp, ranked=ranked, notes=notes, issues=ranked_issues,
        inputs={"remaining": remaining, "done_samples": done_samples, "add_samples": add_samples,
                "ratios": ratios, "weeks_to_target": weeks_to_target, "final_fraction": final_fraction,
                "sizes": sizes,
                "mvp_flags": mvp_flags, "seed": seed, "trials": trials, "horizon": horizon})


def _mvp_forecast(ctx, store, proj, milestone, unit, project_series_, project_basis, team_samples, share,
                  pooled, done_samples, ranked_issues, ratios, today, target, weeks_to_target,
                  growth_mult) -> MvpForecast:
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
    m_issues = [r for r in ranked_issues if r.mvp]
    m_sizes = [r.size for r in m_issues]
    m_remaining = sum(m_sizes)
    sim = simulate_scope(m_remaining, done_samples, m_add, ratios, params.mc_trials, params.seed,
                         params.plan_horizon_weeks, growth_mult)
    m_ranked: list[tuple[RankedIssue, float, str]] = []
    if weeks_to_target is not None and m_issues:
        by_date = simulate_by_date(m_remaining, done_samples, m_add, ratios, weeks_to_target,
                                   params.mc_trials, params.seed, growth_mult)
        m_ranked = [(r, c, band(c, params.plan_band_high, params.plan_band_low))
                    for r, c in zip(m_issues, item_chances(by_date, m_sizes))]
    return MvpForecast(milestone_id=milestone.id, name=milestone.name, found=True,
                       remaining=m_remaining, chance=_chance(sim, m_remaining, today, target),
                       basis=Basis(project_basis.done, m_basis.growth), add_samples=list(m_add),
                       ranked=m_ranked)


def by_date_sim(fc: ProjectForecast, growth_mult: float = 1.0) -> ByDateSim | None:
    """Re-run the by-date simulation from a forecast's inputs (deterministic: same seed)."""
    i = fc.inputs
    if not i or i["weeks_to_target"] is None:
        return None
    return simulate_by_date(i["remaining"], i["done_samples"], i["add_samples"], i["ratios"],
                            i["weeks_to_target"], i["trials"], i["seed"], growth_mult)


def _iso_or_none(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def forecast_json(fc: ProjectForecast) -> dict:
    """Issue keys, titles and the project name only: no assignees or person names."""
    return {
        "project_id": fc.project_id, "name": fc.name, "kind": fc.kind, "found": fc.found,
        "target": _iso_or_none(fc.target), "today": fc.today.isoformat(),
        "unit": fc.unit, "unit_reason": fc.unit_reason,
        "remaining": fc.remaining, "added_expected": fc.added_expected,
        "basis": {"done": fc.basis.done, "growth": fc.basis.growth},
        "finish": dict(zip(("p50", "p85", "p95"), (_iso_or_none(d) for d in fc.finish))),
        "chance": fc.chance,
        "mvp": None if fc.mvp is None else {
            "milestone_id": fc.mvp.milestone_id, "name": fc.mvp.name, "found": fc.mvp.found,
            "remaining": fc.mvp.remaining, "chance": fc.mvp.chance,
            "basis": None if fc.mvp.basis is None else {"done": fc.mvp.basis.done,
                                                        "growth": fc.mvp.basis.growth}},
        "ranked": [{"id": r.id, "key": r.key, "title": r.title, "size": r.size, "mvp": r.mvp,
                    "chance": c, "band": b} for r, c, b in fc.ranked],
        "notes": fc.notes,
        "inputs": fc.inputs,
    }


# ------------------------------------------------------------------ backtests


def _last_done(s: ProjectSeries) -> int | None:
    return max((i for i, d in enumerate(s.done) if d > 0), default=None)


def _project_backtest(ctx: ComputeContext, s: ProjectSeries, trials: int) -> dict[str, int]:
    """Hits per segment and window count for one completed project's series. Windows whose done
    basis is not the project's own (no done yet) are skipped: they would forecast at team throughput."""
    params = ctx.catalogue.params
    min_weeks = params.plan_min_history_weeks
    out = {"growth": 0, "no_growth": 0, "n": 0}
    last_done = _last_done(s)
    if len(s.weeks) < min_weeks or last_done is None:
        return out
    for k in range(min_weeks, min(len(s.weeks) - 1, last_done + 1)):
        # Remaining at the start of week k: the project ends with nothing left.
        remaining = sum(s.done[k:]) - sum(s.added[k:])
        if remaining <= 0:
            continue
        # growth_from=0: the backtest keeps its every-week growth history (its windows start at
        # min_weeks, so growth is always the project's own there).
        past = ProjectSeries(weeks=s.weeks[:k], done=s.done[:k], added=s.added[:k], growth_from=0)
        # k >= min_weeks, so growth is always the project's own: no team samples or pooled ratio.
        done, add, basis = sample_basis(past, [], 1.0, None, params)
        if basis.done != "own":
            continue
        actual = last_done - k + 1
        for seg, adds in (("growth", add), ("no_growth", [0.0])):
            sim = simulate_scope(remaining, done, adds, [], trials, params.seed, params.plan_horizon_weeks)
            p85 = finish_percentiles(sim)[1]
            if p85 is not None and actual <= p85:
                out[seg] += 1
        out["n"] += 1
    return out


def _fingerprint(s: ProjectSeries, unit: Unit) -> str:
    """sha256 of the project's series, so re-estimates, moves, cancels, edits and reopenings
    invalidate a cached result. `done` is cut after the last done week (all zeros later); `added`
    is kept in full (a cancel or move-out after the last done changes `remaining`) except for
    trailing zero weeks, so each newly closed empty week doesn't invalidate the entry."""
    last = _last_done(s)
    end = last + 1 if last is not None else len(s.weeks)
    nonzero = [i for i, a in enumerate(s.added) if a != 0]
    added_end = max(end, nonzero[-1] + 1) if nonzero else end
    payload = {"unit": unit, "weeks": s.weeks[:added_end], "done": s.done[:end],
               "added": s.added[:added_end],
               # whether the week after the last done has closed: it decides the final window
               "closed_after": len(s.weeks) > end}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _cache_key(ctx: ComputeContext, project_id: str, unit: Unit, fingerprint: str) -> str:
    p = ctx.catalogue.params
    version = ctx.catalogue.get(BACKTEST_METRIC).method_version
    return (f"{project_id}|{unit}|v{version}|t{p.plan_backtest_trials}|s{p.seed}"
            f"|m{p.plan_min_history_weeks}|h{p.plan_horizon_weeks}|w{p.plan_own_window_weeks}|{fingerprint}")


def _key_unit(key: str) -> str:
    parts = key.split("|")
    return parts[1] if len(parts) > 1 else ""


def backtest_rows(ctx: ComputeContext, store: JsonlStore, unit: Unit) -> list[MetricRow]:
    """How often a completed project's actual finish fell within the P85 forecast made at past
    weeks, with growth modelled (`growth`) and without (`no_growth`). n = windows.

    Each completed project's result is cached in store state `plan_backtest_cache` (Ruling Q8),
    keyed on every param that affects it and a fingerprint of the project's series. The saved
    state keeps only this run's keys for this unit; other units' entries are left alone, since
    the sync makes one call per unit."""
    closed = _closed_weeks(ctx)
    if not closed:
        return []
    trials = ctx.catalogue.params.plan_backtest_trials
    cache = store.read_state(BACKTEST_CACHE_STATE)
    fresh = {k: v for k, v in cache.items() if _key_unit(k) != unit}
    hits = {"growth": 0, "no_growth": 0}
    n = projects = 0
    for p in store.load(Project):
        if p.status != "completed":
            continue
        s = project_series(ctx, p.id, unit, start_date=p.start_date)
        key = _cache_key(ctx, p.id, unit, _fingerprint(s, unit))
        res = cache[key] if key in cache else _project_backtest(ctx, s, trials)
        fresh[key] = res
        hits["growth"] += res["growth"]
        hits["no_growth"] += res["no_growth"]
        n += res["n"]
        projects += res["n"] > 0
    if fresh != cache:
        store.write_state(BACKTEST_CACHE_STATE, fresh)
    latest = closed[-1]
    period = Period(kind="window", id=latest.id, start=latest.start, end=latest.end)
    extras = {"unit": unit, "projects": projects}
    return [make_row(ctx, BACKTEST_METRIC, period, hits[seg] / n if n else None, n, 1.0 if n else None,
                     segment=seg, extras=extras)
            for seg in ("growth", "no_growth")]
