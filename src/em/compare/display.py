"""Display labels, units and number formats shared by the VP page and the dashboard's learning view.

Pure formatting: nothing here reads data. Company values arrive already rounded to 2 significant
figures; our own value is shown to 3 (Ruling C14). Fractions are shown as percentages with the same
significant figures, so a shown value equals a shown bound only when the position is "within"
(Ruling C11, revised)."""

from __future__ import annotations

import html
from decimal import Decimal

LABELS = {
    "team.throughput_per_engineer": "Throughput per engineer", "flow.cycle_time": "Cycle time",
    "dora.deploy_frequency": "Deploy frequency", "dora.change_failure_rate": "Change failure rate",
    "dora.recovery_time": "Recovery time", "commitment.say_do": "Say-do ratio",
    "velocity.cv": "Velocity variability",
    "estimation.signal_strength": "Estimates predict size",
    "pr.time_to_first_review": "PR time to first review", "pr.time_to_merge": "PR time to merge",
}
# Plain-language help shown under a label on the pages; the formula sits here, not in the name.
HINTS = {
    "velocity.cv": "how much velocity swings cycle to cycle (stdev ÷ mean); lower is steadier",
    "estimation.signal_strength": "rank correlation of estimate and actual size, −1 to 1; higher is better",
}
# Correlations read as two decimals; more digits are noise.
# The report keeps `estimation.signal_strength` under "Estimation" (stored data); the dashboard has no such
# area, so the VP page files it under the dashboard's Planning.
AREA_DISPLAY = {"Estimation": "Planning"}


def display_area(area: str) -> str:
    return AREA_DISPLAY.get(area, area)


TWO_DECIMALS = frozenset({"estimation.signal_strength"})
# Per-metric display units (catalogue units such as "count" or "ratio" are not shown as words).
METRIC_UNIT_WORDS = {"dora.deploy_frequency": "deploys/week", "team.throughput_per_engineer": "items/engineer/week"}
SHOWN_UNITS = ("fraction", "days", "hours")
PER_CYCLE = frozenset({"commitment.say_do", "velocity.cv"})
POSITION_WORDS = {"within": "Within range", "better": "Better than most", "worse": "Behind most"}
ARROWS = {"up": "↑", "down": "↓", "flat": "→"}
ARROW_WORDS = {"↑": "rising", "↓": "falling", "→": "flat"}
TREND_WORDS = {"up": "rising", "down": "falling", "flat": "flat"}
OURS_SIGNIFICANT = 3  # Ruling C14
COMPANY_SIGNIFICANT = 2


def esc(s: object) -> str:
    return html.escape(str(s))


def ours_value(x: float | None) -> float | None:
    """Our value at 3 significant figures (Ruling C14)."""
    return None if x is None else float(f"{x:.{OURS_SIGNIFICANT}g}")


def label(metric: str) -> str:
    return LABELS.get(metric, metric)


def unit_text(metric: str, unit: str) -> str:
    """The unit shown for a metric, from its catalogue unit: "fraction", "days", "hours", a per-metric
    word, or ""."""
    if metric in METRIC_UNIT_WORDS:
        return METRIC_UNIT_WORDS[metric]
    return unit if unit in SHOWN_UNITS else ""


def _sig(x: float, sig: int) -> str:
    """x to `sig` significant figures, without an exponent or trailing zeros (1200, 83.3, 0.0046)."""
    d = Decimal(f"{x:.{sig}g}").normalize()
    out = format(d, "f")
    return "0" if out in ("-0", "") else out


def _number(x: float, unit: str, sig: int) -> str:
    return f"{_sig(x * 100, sig)}%" if unit == "fraction" else _sig(x, sig)


def fmt_value(x: float | None, metric: str, unit: str, sig: int = OURS_SIGNIFICANT) -> str:
    """One value with its unit ("83.3%", "4.23 days", "3 deploys/week"); "–" when there is none."""
    if x is None:
        return "–"
    u = unit_text(metric, unit)
    if metric in TWO_DECIMALS:
        num = f"{x:.2f}".replace("-0.00", "0.00")
    else:
        num = _number(x, u, sig)
    return num if u in ("fraction", "") else f"{num} {esc(u)}"


def fmt_range(lo: float, hi: float, metric: str, unit: str) -> str:
    """A company range at 2 significant figures, the unit once ("60–80%", "3.1–5.2 days")."""
    u = unit_text(metric, unit)

    def n(x: float) -> str:
        out = f"{x:.2f}".replace("-0.00", "0.00") if metric in TWO_DECIMALS else _sig(x, COMPANY_SIGNIFICANT)
        return out.replace("-", "\u2212")  # a true minus beside the dash

    if u == "fraction":
        lo_t, hi_t = n(lo * 100), n(hi * 100) + "%"
    else:
        lo_t, hi_t = n(lo), n(hi)
    if lo_t.rstrip("%") == hi_t.rstrip("%"):  # every middle-half team at one value: not a range
        text = f"all at {hi_t}"
    else:
        text = f"{lo_t} to {hi_t}" if lo < 0 else f"{lo_t}–{hi_t}"
    return f"{text} {esc(u)}" if u and u != "fraction" else text


def excluded_text(n: int) -> str:
    """Count only: never which team or why (C-1)."""
    return f"{n} team{'s' if n != 1 else ''} excluded (data error)"
