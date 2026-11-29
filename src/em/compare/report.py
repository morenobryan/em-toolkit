"""The comparison report, its daily snapshot and the data for the dashboard's learning view.

Privacy: nothing here may carry a comparison team's key, name, repository, own value or weekly
series. Only our values, the rounded company P25 / median / P75, the number of teams, a count of
teams excluded for a data error, the oldest included team's last successful sync time and fixed
words leave this module. `company_weekly_median` is used for trends only and is never serialised.

has_linear for a comparison team: it has a `linear_team_id` and its store holds Issues for that
team. A team without either is measured as GitHub-only (so shared-repo PR and DORA metrics drop out)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import ClassVar

from em.approval import is_approved
from em.compare.config import CompareConfig, CompareTeam, compare_store, load_compare, team_config_path
from em.compare.practices import PRACTICES
from em.compare.ranges import (AREAS, MetricComparison, Trend, company_weekly_median, compare_metric,
                               direction_of, gap_size)
from em.compare.sync import DISABLED_REASON, LAST_SUCCESS_STATE
from em.compare.values import (COMPARED, TeamValue, comparison_headcount, our_values, team_values,
                               window_periods)
from em.compute import build_context
from em.config import TeamConfig, load_catalogue, load_team
from em.health.config import load_health
from em.model import Record
from em.pipeline import data_as_of, load_after_hours
from em.runlog import last_success
from em.store.jsonl import JsonlStore

MAX_GAPS = 5
WORSE_TREND: dict[str, Trend] = {"lower_better": "up", "higher_better": "down"}


class CompareSnapshot(Record):
    """One day's comparison, only rounded company values (stored in our own team store)."""

    SOURCE: ClassVar[str] = "em"
    ENTITY: ClassVar[str] = "compare_snapshots"
    PARTITION_FIELD: ClassVar[str | None] = "day"

    id: str  # f"{team}:{day}"
    team: str
    day: date
    comparisons: list[dict]
    window_weeks: int


def _sorted(o):
    if isinstance(o, dict):
        return {k: _sorted(o[k]) for k in sorted(o)}
    if isinstance(o, list):
        return [_sorted(x) for x in o]
    return o


# ------------------------------------------------------------------ gaps and divergence


def gaps(comparisons: list[MetricComparison]) -> list[dict]:
    """Up to 5 `worse` metrics, largest gap first: ours, the range, the top-quarter bound and the
    fixed templates."""
    worse = sorted((c for c in comparisons if c.position == "worse"),
                   key=lambda c: (-gap_size(c), c.metric))
    out = []
    for c in worse[:MAX_GAPS]:
        why, practice = PRACTICES[c.metric]
        out.append({"metric": c.metric, "ours": c.ours,
                    "range": {"p25": c.p25, "median": c.median, "p75": c.p75},
                    "top_quarter": c.p25 if c.direction == "lower_better" else c.p75,
                    "why": why, "practice": practice})
    return out


def diverging(comparisons: list[MetricComparison]) -> list[dict]:
    """Metrics where our trend is worse while the company trend is flat or better."""
    out = []
    for c in comparisons:
        if c.our_trend is None or c.company_trend is None:
            continue
        if c.our_trend == WORSE_TREND[c.direction] and c.company_trend != WORSE_TREND[c.direction]:
            out.append({"metric": c.metric, "area": c.area, "our_trend": c.our_trend,
                        "company_trend": c.company_trend})
    return out


# ------------------------------------------------------------------ computing


def _our_ctx(store: JsonlStore, data_dir_cfg: Path, team: TeamConfig, catalogue, now: datetime,
             holidays: list[date]):
    return build_context(store, team, catalogue, now, data_as_of(last_success(store)), holidays,
                         load_after_hours(data_dir_cfg))


def _parse_time(raw) -> datetime | None:
    try:
        return datetime.fromisoformat(raw) if raw else None
    except (TypeError, ValueError):
        return None


def team_freshness(store: JsonlStore) -> dict[str, datetime]:
    """Per-source last successful comparison sync of one team (Ruling M-1); missing sources are left out."""
    state = store.read_state(LAST_SUCCESS_STATE)
    return {s: t for s in ("linear", "github") if (t := _parse_time(state.get(s))) is not None}


def _team_values_for(entry: CompareTeam, data_dir: Path, catalogue, now: datetime, window: int,
                     min_weeks: int) -> tuple[list[TeamValue], datetime | None] | None:
    """One comparison team's values and its last-success time (None if never recorded), or None when
    anything about the team fails (an unreadable config, a state its workflow doesn't know, ...).
    One other team's data must never break our outputs: the caller drops it from every range.
    compute_team runs once, inside team_values."""
    try:
        cfg = load_team(team_config_path(data_dir, entry.key))
        store = compare_store(data_dir, entry.key)
        fresh = team_freshness(store)
        ctx = build_context(store, cfg, catalogue, now, {"linear": fresh.get("linear", now),
                                                         "github": fresh.get("github", now)})
        confirmed = set(entry.confirmed)
        has_linear = bool(entry.linear_team_id and ctx.issues)
        shared = set(entry.shared_repos)
        headcount = comparison_headcount(ctx, window_periods(ctx, window), team_cfg=cfg, confirmed=confirmed,
                                         has_linear=has_linear, shared_repos=shared)
        values = team_values(ctx, team_cfg=cfg, confirmed=confirmed, has_linear=has_linear,
                             window_weeks=window, min_weeks_with_data=min_weeks, headcount=headcount,
                             shared_repos=shared)
    except Exception:  # noqa: BLE001  (counted as excluded; never names the team or the error)
        return None
    as_of = min(fresh.values()) if fresh else None  # a one-source team still counts toward "as of"
    return values, as_of


def _our_comparison_values(ctx, team: TeamConfig, window: int, min_weeks: int) -> list[TeamValue]:
    """Our values for the comparison. Ruling C16: throughput per engineer uses the comparison
    headcount (active contributors, on our real config and context), the same definition as the
    other teams. The Project 3 dashboard keeps its own value."""
    headcount = comparison_headcount(ctx, window_periods(ctx, window), team_cfg=team, confirmed=set(),
                                     has_linear=True, shared_repos=set())
    return our_values(ctx, team, window, min_weeks, headcount=headcount)


@dataclass
class _Compared:
    comparisons: list[MetricComparison]
    data_as_of: datetime | None
    company_data_as_of: datetime | None
    excluded_teams: int


def _compare(store: JsonlStore, data_dir: Path, config_dir: Path, team: TeamConfig, now: datetime,
             holidays: list[date], cfg: CompareConfig) -> _Compared:
    catalogue = load_catalogue(Path(config_dir) / "metrics.yaml")
    health = load_health(Path(config_dir) / "health.yaml", catalogue)
    window, min_weeks = cfg.window_weeks, cfg.min_weeks_with_data
    ctx = _our_ctx(store, Path(config_dir), team, catalogue, now, holidays)
    ours = {v.metric: v for v in _our_comparison_values(ctx, team, window, min_weeks)}
    results = [_team_values_for(t, Path(data_dir), catalogue, now, window, min_weeks) for t in cfg.teams]
    included = [r for r in results if r is not None]
    others = [vals for vals, _ in included]
    stamps = [at for _, at in included if at is not None]
    out = []
    for metric in COMPARED:
        peers = [next(v for v in vals if v.metric == metric) for vals in others]
        out.append(compare_metric(metric, ours[metric], peers, direction_of(metric, health), cfg.min_teams,
                                  ours[metric].weekly, company_weekly_median(peers, cfg.min_teams, metric)))
    succ = last_success(store)
    return _Compared(out, min(succ["github"], succ["linear"]) if "github" in succ and "linear" in succ else None,
                     min(stamps) if stamps else None, len(results) - len(included))


def _ours_only(store: JsonlStore, config_dir: Path, team: TeamConfig, now: datetime, holidays: list[date],
               cfg: CompareConfig) -> list[dict]:
    catalogue = load_catalogue(Path(config_dir) / "metrics.yaml")
    health = load_health(Path(config_dir) / "health.yaml", catalogue)
    ctx = _our_ctx(store, Path(config_dir), team, catalogue, now, holidays)
    return [{"metric": v.metric, "area": AREAS[v.metric], "direction": direction_of(v.metric, health),
             "ours": v.value}
            for v in _our_comparison_values(ctx, team, cfg.window_weeks, cfg.min_weeks_with_data)]


def _disabled(store, config_dir, team, now, holidays, cfg) -> dict:
    return _sorted({"status": "disabled", "reason": DISABLED_REASON, "team": team.key,
                    "ours": _ours_only(store, config_dir, team, now, holidays, cfg)})


def build_report(store: JsonlStore, data_dir: Path, config_dir: Path, team: TeamConfig, now: datetime,
                 holidays: list[date]) -> dict:
    """The comparison report for `team`. Disabled (off, unapproved or no config) returns our values
    only and reads nothing under <data>/compare."""
    cfg = load_compare(config_dir, data_dir)
    if not is_approved(cfg):
        return _disabled(store, config_dir, team, now, holidays, cfg)
    res = _compare(store, data_dir, config_dir, team, now, holidays, cfg)
    comps = res.comparisons
    areas: dict[str, list[dict]] = {}
    for c in comps:
        areas.setdefault(c.area, []).append(asdict(c))
    return _sorted({
        "status": "ok", "team": team.key, "data_as_of": res.data_as_of.isoformat() if res.data_as_of else None,
        "company_data_as_of": res.company_data_as_of.isoformat() if res.company_data_as_of else None,
        "excluded_teams": res.excluded_teams, "window_weeks": cfg.window_weeks,
        "areas": [{"area": a, "metrics": m} for a, m in areas.items()],
        "gaps": gaps(comps), "diverging": diverging(comps)})


def write_snapshot(store: JsonlStore, data_dir: Path, config_dir: Path, team: TeamConfig, now: datetime,
                   holidays: list[date]) -> dict:
    """Store today's comparison in `store` (a same-day rerun replaces it). Disabled writes nothing."""
    cfg = load_compare(config_dir, data_dir)
    if not is_approved(cfg):
        return {"status": "disabled", "reason": DISABLED_REASON}
    comps = _compare(store, data_dir, config_dir, team, now, holidays, cfg).comparisons
    from zoneinfo import ZoneInfo
    day = now.astimezone(ZoneInfo(team.timezone)).date()
    store.upsert([CompareSnapshot(id=f"{team.key}:{day}", team=team.key, day=day,
                                  comparisons=[_sorted(asdict(c)) for c in comps],
                                  window_weeks=cfg.window_weeks)])
    return {"status": "ok", "team": team.key, "day": day.isoformat(), "metrics": len(comps)}


def learning_report(store: JsonlStore, data_dir: Path, config_dir: Path, team: TeamConfig, now: datetime,
                    holidays: list[date]) -> dict | None:
    """Report data for the dashboard's learning view; None (nothing computed, nothing read from
    <data>/compare) unless comparison is enabled."""
    if not is_approved(load_compare(config_dir, data_dir)):
        return None
    return build_report(store, data_dir, config_dir, team, now, holidays)
