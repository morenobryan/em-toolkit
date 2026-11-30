"""Company ranges, our position against them, and trends, for the compared metrics.

Privacy: only the rounded (2 significant figures) P25, median and P75 of the eligible other teams
leave this module, never a minimum, a maximum or any single team's value. A trend is only a
direction word. Position and gap are judged on our value rounded the same way (2 significant figures)
against the displayed (rounded) quartiles, inclusive (Ruling C11, revised), so identical teams are
never "worse" at the rounding grain. The unrounded value is kept in `ours` for display."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean
from typing import Literal

from em.compare.config import MIN_TEAMS_FLOOR
from em.compare.values import NOT_ENOUGH_WEEKS, TeamValue
from em.stats.summary import median, percentile

Direction = Literal["higher_better", "lower_better"]
Status = Literal["ok", "not_enough_teams", "not_comparable", "no_data"]
Trend = Literal["up", "down", "flat"]

AREAS: dict[str, str] = {
    "team.throughput_per_engineer": "Delivery", "flow.cycle_time": "Delivery",
    "dora.deploy_frequency": "Reliability", "dora.change_failure_rate": "Reliability",
    "dora.recovery_time": "Reliability",
    "commitment.say_do": "Planning", "velocity.cv": "Planning",
    "estimation.signal_strength": "Estimation",
    "pr.time_to_first_review": "Developer experience", "pr.time_to_merge": "Developer experience",
}

# Directions come from config/health.yaml; these two are not listed there.
FALLBACK_DIRECTION: dict[str, Direction] = {
    "team.throughput_per_engineer": "higher_better", "estimation.signal_strength": "higher_better",
}
# Ruling C10: their `weekly` is per cycle, with no dates, so no cross-team series is built.
CYCLE_METRICS = frozenset({"commitment.say_do", "velocity.cv"})
TREND_WINDOW = 4
MIN_PER_HALF = 2
GAP_CAP = 10.0  # Ruling C12: a degenerate range must not dominate the ranking
FLAT_BAND = 0.10
NOT_COMPARABLE_TEXT = "not measured the same way"
NO_DATA_TEXT = "no data in the window"


def round2(x: float) -> float:
    """Round to 2 significant figures (3.149 -> 3.1, 0.04567 -> 0.046)."""
    return float(f"{x:.2g}")


def direction_of(metric: str, health) -> Direction:
    """Direction from the health config (a HealthConfig), else the documented fallback."""
    for area in health.areas:
        for m in area.metrics:
            if m.id == metric:
                return m.direction
    return FALLBACK_DIRECTION[metric]


@dataclass
class MetricComparison:
    metric: str
    area: str
    direction: Direction
    ours: float | None
    status: Status
    p25: float | None = None
    median: float | None = None
    p75: float | None = None
    n_teams: int | None = None
    position: Literal["within", "better", "worse"] | None = None
    our_trend: Trend | None = None
    company_trend: Trend | None = None
    text: str = ""


def _half_mean(xs: list[float | None]) -> float | None:
    vals = [x for x in xs if x is not None]
    return fmean(vals) if len(vals) >= MIN_PER_HALF else None


def _trend(series: list[float | None]) -> Trend | None:
    """Mean of the last 4 periods against the mean of the 4 before. Needs at least 8 entries and at
    least 2 non-null values in each half, otherwise None. Flat within +-10% of the earlier mean.
    An earlier mean of 0 has no percentage: 0 -> 0 is flat, and 0 -> anything else follows the sign
    of the change (no division)."""
    if len(series) < 2 * TREND_WINDOW:
        return None
    recent = _half_mean(series[-TREND_WINDOW:])
    prior = _half_mean(series[-2 * TREND_WINDOW:-TREND_WINDOW])
    if recent is None or prior is None:
        return None
    change = recent - prior
    if abs(change) <= FLAT_BAND * abs(prior) + 1e-12:
        return "flat"
    return "up" if change > 0 else "down"


def company_weekly_median(others: list[TeamValue], min_teams: int, metric: str) -> list[float | None]:
    """Internal; never serialise or output: at exactly min_teams values an index equals one team's value.

    Index-wise median of the eligible others' `weekly` lists (those with a value, as in
    compare_metric), right-aligned so the newest period lines up. An index with fewer than
    `min_teams` non-null values is None. Week-based metrics only: for the cycle metrics (Ruling C10)
    the lists are per cycle and not aligned, so the result is []."""
    min_teams = max(min_teams, MIN_TEAMS_FLOOR)
    pool = [o.weekly for o in others if o.eligible and o.value is not None and o.weekly]
    if not pool or metric in CYCLE_METRICS:
        return []
    n = max(len(w) for w in pool)
    padded = [[None] * (n - len(w)) + list(w) for w in pool]
    out: list[float | None] = []
    for i in range(n):
        vals = [w[i] for w in padded if w[i] is not None]
        out.append(median(vals) if len(vals) >= min_teams else None)
    return out


def compare_metric(metric: str, ours: TeamValue, others: list[TeamValue], direction: Direction,
                   min_teams: int, our_weekly: list[float | None],
                   company_weekly_median: list[float | None]) -> MetricComparison:
    min_teams = max(min_teams, MIN_TEAMS_FLOOR)  # Ruling C18: a hard floor, whatever the caller passes
    c = MetricComparison(metric=metric, area=AREAS[metric], direction=direction, ours=ours.value,
                         status="ok", our_trend=_trend(our_weekly))
    # No value for lack of data (team_values reports it as "not enough weeks") is no_data; the
    # not-comparable status is for a config gap (sweep M3).
    if ours.value is None and (ours.eligible or ours.reason == NOT_ENOUGH_WEEKS):
        c.status, c.text = "no_data", NO_DATA_TEXT
        return c
    if not ours.eligible:
        c.status, c.text = "not_comparable", NOT_COMPARABLE_TEXT
        return c
    values = [o.value for o in others if o.eligible and o.value is not None]
    if len(values) < min_teams:
        c.status, c.text = "not_enough_teams", f"fewer than {min_teams} teams to compare"
        return c
    c.p25, c.median, c.p75 = (round2(percentile(values, 25)), round2(median(values)),
                              round2(percentile(values, 75)))
    c.n_teams = len(values)
    # Ruling C11 (revised): round2(ours) against the displayed (rounded) bounds, inclusive.
    judged = round2(ours.value)
    if c.p25 <= judged <= c.p75:
        c.position = "within"
    elif (judged > c.p75) == (direction == "higher_better"):
        c.position = "better"
    else:
        c.position = "worse"
    if metric not in CYCLE_METRICS:
        c.company_trend = _trend(company_weekly_median)
    return c


def gap_size(c: MetricComparison) -> float:
    """Distance of round2(ours) outside the displayed range (the same value the position uses, C11),
    in units of the range width (floored so it never divides by 0, capped at GAP_CAP: Ruling C12).
    0 unless the position is `worse`."""
    if c.position != "worse" or c.ours is None or c.p25 is None or c.p75 is None or c.median is None:
        return 0.0
    judged = round2(c.ours)
    distance = max(c.p25 - judged, judged - c.p75, 0.0)
    return min(distance / max(c.p75 - c.p25, abs(c.median) * 0.1, 1e-9), GAP_CAP)
