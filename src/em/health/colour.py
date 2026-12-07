"""Colour engine (spec §7.2, §7.4): metric colours and reasons, area colour, overall, "Address first".

Pure functions: no wall clock (callers pass `today`), no I/O."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from em.dashboard_config import Area, HealthConfig, MetricRef
from em.metrics.rows import MetricRow
from em.render import SPARKLINE_LEN

Colour = Literal["red", "yellow", "green", "grey"]

SEVERITY: dict[str, int] = {"red": 0, "yellow": 1, "green": 2, "grey": 3}
MAX_ADDRESS_FIRST = 3
WITHIN = "Within normal range"
NO_DATA = "No data"
STATUS_REASONS = {
    "insufficient_data": "Too few periods yet to set a normal range",
    "not_configured": "Not configured",
    "low_n": "Too few events in the period to judge",
    # Not named in the spec's grey list; green needs status ok, so a stale source is grey too.
    "source_stale": "Source data is stale",
}
RATINGS = {2: "green", 1: "yellow", 0: "red"}
ARROWS = {"up": "↑", "flat": "→", "down": "↓"}
FOLLOWTHROUGH_PREFIX = "followthrough."
PERIOD_PLURALS = {"week": "weeks", "cycle": "cycles"}


@dataclass(frozen=True)
class MetricColour:
    metric_id: str
    colour: Colour
    reason: str
    value: float | None
    unit: str
    n: int
    period: str | None
    first_seen: str | None
    sparkline: list[float | None]
    limits: tuple[float | None, float | None] = (None, None)  # latest closed row's (lower, upper)
    threshold: float | None = None  # threshold metrics: yellow_above if set, else red_above
    # For the observation sheet (never serialised): each sparkline point's period and its own
    # (centre, lower, upper), the rule family that judged the metric, and its limits.
    spark_periods: list[str] = field(default_factory=list)
    history: list[tuple[float | None, float | None, float | None]] = field(default_factory=list)
    role: str = ""
    direction: str | None = None
    yellow_above: float | None = None
    red_above: float | None = None
    bands: list[str | None] = field(default_factory=list)  # each point's DORA band, for band-judged metrics
    spark_colours: list[str] = field(default_factory=list)  # each point's own colour, judged as of its period
    period_start: str | None = None  # the latest row's start date (ISO), to date cycle columns


@dataclass(frozen=True)
class AreaColour:
    area_id: str
    name: str
    order: int
    colour: Colour
    metrics: list[MetricColour]


# ------------------------------------------------------------------------- metric


def _wrong_side(ref: MetricRef, r: MetricRow) -> bool:
    if r.value is None or r.centre is None:
        return False
    return r.value > r.centre if ref.direction == "lower_better" else r.value < r.centre


def _run_length(ref: MetricRef, closed: list[MetricRow], i: int) -> int:
    k = 0
    while i - k >= 0 and _wrong_side(ref, closed[i - k]):
        k += 1
    return k


def _signal(ref: MetricRef, closed: list[MetricRow], i: int) -> tuple[Colour, str]:
    """XmR rules. Signals only count on the wrong side of the row's centre; without a centre they
    are not applicable. forecast.backtest_calibration (window rows, no XmR per Project 1 R8) has
    no centre, so it is effectively green when ok (grey handled by status before this)."""
    r = closed[i]
    if not _wrong_side(ref, r):
        return "green", WITHIN
    if "beyond_limit" in r.signals:
        side = "upper" if r.value > r.centre else "lower"  # type: ignore[operator]
        return "red", f"Beyond the {side} limit ({r.period})"
    kind = PERIOD_PLURALS.get(r.period_kind, "periods")
    if "run_of_8" in r.signals:
        k = max(_run_length(ref, closed, i), 8)  # the signal itself guarantees at least 8
        return "yellow", f"{k} {kind} in a row on the worse side of its usual level ({r.period})"
    if "3_of_4_near_limit" in r.signals:
        return "yellow", f"Close to the limit in 3 of the last 4 {kind} ({r.period})"
    return "green", WITHIN


def _threshold(ref: MetricRef, r: MetricRow, unit: str) -> tuple[Colour, str]:
    value = r.value
    assert value is not None
    noun = unit[:-1] if value == 1 and unit.endswith("s") else unit  # "1 item", "3 items"
    label = f"{value:g} {noun}" if noun else f"{value:g}"
    for colour, limit in (("red", ref.red_above), ("yellow", ref.yellow_above)):
        if limit is not None and value > limit:
            return colour, f"{label}, above the {colour} limit of {limit:g}"  # type: ignore[return-value]
    return "green", WITHIN


def _health_check(r: MetricRow, today: date, cfg: HealthConfig) -> tuple[Colour, str]:
    days = cfg.health_check_max_age_days
    rated_on = r.extras.get("rated_on")
    stale = f"Not rated in the last {days} days"
    if not isinstance(rated_on, str):
        return "grey", stale
    if (today - date.fromisoformat(rated_on)).days > days:
        return "grey", stale
    rating = RATINGS.get(int(r.value))  # type: ignore[arg-type]
    if rating is None:
        return "grey", NO_DATA
    trend = str(r.extras.get("trend", "flat"))
    colour: Colour = "yellow" if rating == "green" and trend == "down" else rating  # type: ignore[assignment]
    return colour, f"Team rated {rating} at the {rated_on} retro, trend {ARROWS.get(trend, '→')}"


def _classify(ref: MetricRef, closed: list[MetricRow], i: int, today: date, cfg: HealthConfig,
              unit: str) -> tuple[Colour, str]:
    r = closed[i]
    if r.status != "ok":
        reason = r.extras.get("reason")  # a row may say why it isn't ok ("No tracked projects")
        return "grey", reason if isinstance(reason, str) else STATUS_REASONS.get(r.status, NO_DATA)
    if r.value is None:
        return "grey", NO_DATA
    if ref.role == "health_check":
        return _health_check(r, today, cfg)
    if ref.role == "threshold":
        return _threshold(ref, r, unit)
    if ref.role == "band" and r.band is not None:
        if r.band == "low":
            return "red", "Low DORA band"
        if r.band == "medium":
            return "yellow", "Medium DORA band"
        return "green", WITHIN
    return _signal(ref, closed, i)


def _before_last_week(r: MetricRow, today: date) -> bool:
    """True when a weekly row's week ended before the week before `today` (A3b). The row's
    mid-week date is used so a team-local Monday stored in UTC (Sunday evening) stays in its week."""
    last_monday = today - timedelta(days=today.weekday() + 7)
    return (r.period_start + timedelta(days=3)).date() < last_monday


def _as_of(ref: MetricRef, r: MetricRow, today: date) -> date:
    """The date an earlier row is judged on: a health-check row against its own retro date (so an
    old rating is not "too old" relative to itself), everything else against `today`."""
    rated_on = r.extras.get("rated_on")
    if ref.role == "health_check" and isinstance(rated_on, str):
        return date.fromisoformat(rated_on)
    return today


def metric_colour(ref: MetricRef, rows: list[MetricRow], today: date, cfg: HealthConfig,
                  unit: str) -> MetricColour:
    """Colour the latest closed row (rows with extras.open_period are never coloured)."""
    closed = [r for r in rows if not r.extras.get("open_period")]
    spark = [r.value for r in closed[-SPARKLINE_LEN:]]
    sheet = dict(spark_periods=[r.period for r in closed[-SPARKLINE_LEN:]],
                 history=[(r.centre, r.lower, r.upper) for r in closed[-SPARKLINE_LEN:]],
                 role=ref.role, direction=ref.direction, yellow_above=ref.yellow_above, red_above=ref.red_above,
                 bands=[r.band for r in closed[-SPARKLINE_LEN:]],
                 period_start=closed[-1].period_start.date().isoformat() if closed else None)
    if not closed:
        return MetricColour(ref.id, "grey", NO_DATA, None, unit, 0, None, None, spark, **sheet)
    last = len(closed) - 1
    r = closed[last]
    limits = (r.lower, r.upper)
    threshold = ((ref.yellow_above if ref.yellow_above is not None else ref.red_above)
                 if ref.role == "threshold" else None)
    if ref.id.startswith(FOLLOWTHROUGH_PREFIX) and _before_last_week(r, today):
        return MetricColour(ref.id, "grey", f"Not updated since {r.period}", r.value, unit, r.n, r.period,
                            None, spark, limits, threshold, **sheet)
    colour, reason = _classify(ref, closed, last, today, cfg, unit)
    start = max(0, len(closed) - SPARKLINE_LEN)
    sheet["spark_colours"] = [_classify(ref, closed, j, _as_of(ref, closed[j], today), cfg, unit)[0]
                              for j in range(start, last)] + [colour]
    first_seen = None
    if colour in ("red", "yellow"):
        j = last
        while j > 0 and _classify(ref, closed, j - 1, _as_of(ref, closed[j - 1], today), cfg, unit)[0] == colour:
            j -= 1
        first_seen = closed[j].period
    return MetricColour(ref.id, colour, reason, r.value, unit, r.n, r.period, first_seen, spark, limits, threshold,
                        **sheet)


# ---------------------------------------------------------------- area / overall


def _worst(colours: list[Colour]) -> Colour:
    known = [c for c in colours if c != "grey"]
    return min(known, key=SEVERITY.__getitem__) if known else "grey"


def area_colour(area: Area, metric_colours: list[MetricColour]) -> AreaColour:
    """Worst of red/yellow/green over the metrics; grey only if every metric is grey."""
    return AreaColour(area.id, area.name, area.order, _worst([m.colour for m in metric_colours]),
                      list(metric_colours))


def overall(areas: list[AreaColour]) -> tuple[Colour, int, int]:
    """(colour, red areas, yellow areas): red if any red, else yellow if any yellow, else green.
    Never an average. Grey only when no area has a known colour."""
    reds = sum(a.colour == "red" for a in areas)
    yellows = sum(a.colour == "yellow" for a in areas)
    return _worst([a.colour for a in areas]), reds, yellows


def previous_colour(m: MetricColour) -> str | None:
    """The colour of the period before the latest one, when known."""
    return m.spark_colours[-2] if len(m.spark_colours) >= 2 else None


def is_recent(m: MetricColour) -> bool:
    """Ruling Q8: a red/yellow metric is recent when its colour was first seen in its own latest
    coloured period (a week, a cycle or a follow-through/health-check snapshot week), and it came from
    calm (green, grey or no data): easing from red to yellow is not news."""
    if m.first_seen is None or m.first_seen != m.period:
        return False
    return previous_colour(m) not in ("red", "yellow") or SEVERITY[previous_colour(m)] > SEVERITY[m.colour]


def _entry_metric(area: AreaColour) -> tuple[MetricColour, bool]:
    """The metric an "Address first" entry names, and whether the area counts as recent: the first
    recent metric with the area's colour, else the first metric with that colour (health.yaml order)."""
    worst = [m for m in area.metrics if m.colour == area.colour]
    recent = [m for m in worst if is_recent(m)]
    return (recent[0], True) if recent else (worst[0], False)


def address_first(areas: list[AreaColour], cfg: HealthConfig) -> list[tuple[int, AreaColour, MetricColour]]:
    """At most 3 red/yellow areas ranked by colour, weight (higher first), then how much is wrong
    (more red metrics, then more red-or-yellow metrics), recency (any metric with the area's colour
    first seen in its own latest period, Ruling Q8), then area order. The counts come before
    recency so the list agrees with the rail's trigger scores. Entries are numbered from 1."""
    weights = {a.id: a.weight for a in cfg.areas}
    picked = [(a, *_entry_metric(a)) for a in areas if a.colour in ("red", "yellow") and a.metrics]

    def reds(a: AreaColour) -> int:
        return sum(m.colour == "red" for m in a.metrics)

    def flagged(a: AreaColour) -> int:
        return sum(m.colour in ("red", "yellow") for m in a.metrics)
    picked.sort(key=lambda e: (SEVERITY[e[0].colour], -weights.get(e[0].area_id, 1.0),
                               -reds(e[0]), -flagged(e[0]), 0 if e[2] else 1, e[0].order))
    return [(i, a, m) for i, (a, m, _) in enumerate(picked[:MAX_ADDRESS_FIRST], start=1)]
