"""Company ranges, our position against them, and trends, for the compared metrics.

Privacy: only the rounded (2 significant figures) P25, median and P75 of the eligible other teams
leave this module, never a minimum, a maximum or any single team's value. A trend is only a
direction word. Position is judged on the unrounded quartiles; the rounded ones are for display."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean
from typing import Literal

from em.compare.values import COMPARED, TeamValue
from em.stats.summary import _pct, median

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
assert tuple(AREAS) == COMPARED  # display order and grouping are shared with values.COMPARED

# Directions come from config/health.yaml; these two are not listed there.
FALLBACK_DIRECTION: dict[str, Direction] = {
    "team.throughput_per_engineer": "higher_better", "estimation.signal_strength": "higher_better",
}
# Ruling C10: their `weekly` is per cycle, with no dates, so no cross-team series is built.
CYCLE_METRICS = frozenset({"commitment.say_do", "velocity.cv"})
TREND_WINDOW = 4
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


def _mean(xs: list[float | None]) -> float | None:
    vals = [x for x in xs if x is not None]
    return fmean(vals) if vals else None


def _trend(series: list[float | None]) -> Trend | None:
    """Mean of the last 4 periods against the mean of the 4 before. Flat within +-10% of the earlier
    mean. None when either mean is missing. An earlier mean of 0 has no percentage: 0 -> 0 is flat,
    and 0 -> anything else follows the sign of the change (no division)."""
    recent, prior = _mean(series[-TREND_WINDOW:]), _mean(series[-2 * TREND_WINDOW:-TREND_WINDOW])
    if recent is None or prior is None:
        return None
    change = recent - prior
    if abs(change) <= FLAT_BAND * abs(prior) + 1e-12:
        return "flat"
    return "up" if change > 0 else "down"


def company_weekly_median(others: list[TeamValue], min_teams: int) -> list[float | None]:
    """Index-wise median of the eligible others' `weekly` lists (right-aligned, so the newest period
    lines up). An index with fewer than `min_teams` non-null values is None. Week-based metrics
    only: for the cycle metrics (Ruling C10) the lists are per cycle and not aligned, so it is []."""
    pool = [o.weekly for o in others if o.eligible and o.weekly]
    if not pool or others[0].metric in CYCLE_METRICS:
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
    c = MetricComparison(metric=metric, area=AREAS[metric], direction=direction, ours=ours.value,
                         status="ok", our_trend=_trend(our_weekly))
    if not ours.eligible:
        c.status, c.text = "not_comparable", NOT_COMPARABLE_TEXT
        return c
    if ours.value is None:
        c.status, c.text = "no_data", NO_DATA_TEXT
        return c
    values = [o.value for o in others if o.eligible and o.value is not None]
    if len(values) < min_teams:
        c.status, c.text = "not_enough_teams", f"fewer than {min_teams} teams to compare"
        return c
    p25, mid, p75 = _pct(values, 25), median(values), _pct(values, 75)
    c.p25, c.median, c.p75 = round2(p25), round2(mid), round2(p75)
    c.n_teams = len(values)
    if p25 <= ours.value <= p75:
        c.position = "within"
    elif (ours.value > p75) == (direction == "higher_better"):
        c.position = "better"
    else:
        c.position = "worse"
    if metric not in CYCLE_METRICS:
        c.company_trend = _trend(company_weekly_median)
    return c


def gap_size(c: MetricComparison) -> float:
    """Distance outside the range, in units of the range width (floored so it never divides by 0).
    0 unless the position is `worse`."""
    if c.position != "worse" or c.ours is None or c.p25 is None or c.p75 is None or c.median is None:
        return 0.0
    distance = max(c.p25 - c.ours, c.ours - c.p75, 0.0)
    return distance / max(c.p75 - c.p25, abs(c.median) * 0.1, 1e-9)
