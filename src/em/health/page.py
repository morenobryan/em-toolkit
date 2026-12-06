"""Dashboard page and JSON model (spec §2.1, §7.6).

`build_model` gathers stored rows and runs the colour engine; `render_html` and `render_json` only
format. Nothing is computed while rendering, and only the "Built" text depends on `built_at`."""

from __future__ import annotations

import html as html_lib
import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from em.compare import display as disp
from em.config import Catalogue, TeamConfig
from em.health.colour import (
    AreaColour,
    Colour,
    MetricColour,
    address_first,
    area_colour,
    metric_colour,
    overall,
)
from em.dashboard_config import HealthConfig
from em.health.rows import latest_rows
from em.staleness import Staleness, stale_after, staleness
from em.charts import range_strip, status_mark, trend_chart
from em.compute import BANDED
from em.stats.bands import Bands, band
from em.render import CSS, FONT_LINK, SPARKLINE_LEN, STACK_CSS, STALE_REMEDY, STALE_SCRIPT, STRIP_KEY, better_note, escape, stamp, stamp_html
from em.runlog import last_success, read_runs
from em.store.jsonl import JsonlStore

LABELS: dict[str, str] = {"red": "Red", "yellow": "Yellow", "green": "Green", "grey": "Grey"}
# Dashboard-only display names; compare's labels win where a metric has one (Ruling D5).
EXTRA_LABELS = {
    "flow.lead_time": "Lead time", "flow.throughput": "Throughput",
    "dora.rework_rate": "Rework rate", "followthrough.overdue_items": "Overdue follow-ups",
    "followthrough.stale_retro_tickets": "Stale retro tickets",
    "forecast.backtest_calibration": "Forecast calibration", "plan.projects_at_risk": "Projects at risk",
    "wellbeing.after_hours_share": "After-hours work share",
}
UNITS_NOT_SHOWN = {"count", "ratio", "fraction", ""}
# Bare counts that need their unit in words: "23" alone does not say 23 of what.
METRIC_UNITS = {"flow.throughput": "items", "dora.deploy_frequency": "deploys/week"}
HEALTH_HINTS = {"forecast.backtest_calibration": "how often the 85% forecast held on past weeks; near 0.85 is right"}
BADGES = {1: "①", 2: "②", 3: "③"}
RATING_WORDS = {2: "green", 1: "yellow", 0: "red"}
HEALTH_CHECK_AREA_NOTE = "Health checks are the team's own rating at the retro, not a measured score."
HEALTH_CHECK_PREFIX = "health_check."
EXPAND_WORDS = ("Show all metrics", "Fold healthy metrics")
# Shown only when scripts run (the button starts hidden): open or close every folded area at once.
EXPAND_JS = ('(function(){var b=document.getElementById("expand-all");if(!b)return;'
             'var d=document.querySelectorAll("details.calm");if(!d.length)return;b.hidden=false;'
             'b.addEventListener("click",function(){var o=b.getAttribute("aria-expanded")!=="true";'
             'd.forEach(function(x){x.open=o});b.setAttribute("aria-expanded",String(o));'
             'b.textContent=o?' + json.dumps(EXPAND_WORDS[1]) + ':' + json.dumps(EXPAND_WORDS[0]) + '})})();')
NORMAL_RANGE_NOTE = ("Each metric is judged against its normal range: the band it usually stays within, worked out "
                     "from its own recent history and shaded in each chart. Red and yellow mean outside that band, "
                     "past a set limit, or in a low or medium DORA band.")


@dataclass(frozen=True)
class DashboardModel:
    team: str
    built_at: datetime
    data_as_of: datetime | None
    stale: Staleness
    overall: tuple[Colour, int, int]
    address_first: list[tuple[int, AreaColour, MetricColour]]
    areas: list[AreaColour]
    timezone: str = "UTC"
    stale_after: datetime | None = None  # Ruling Q7: when the page itself goes stale
    learning: dict | None = None  # `em compare report` data; shown only when its status is "ok"
    learning_units: dict[str, str] | None = None  # catalogue units for the learning view; never serialised
    # DORA band strips for the area metrics whose cluster edges are strictly ordered; never serialised
    band_strips: dict[str, tuple[tuple[float | None, float | None, int], ...]] | None = None
    band_names: dict[str, str] | None = None  # our DORA band per stripped metric, for the strip's key; never serialised


_HIGHER = ("min", "min_exclusive")
_LOWER = ("max", "max_exclusive")


def dora_strip_bands(bands: Bands, metric_id: str) -> tuple[tuple[float | None, float | None, int], ...] | None:
    """Four bands (lo, hi, level 1=low..4=elite) in ascending value order, or None when the metric has no
    table or its cluster edges are not strictly ordered (Ruling D3)."""
    key = BANDED.get(metric_id)
    raw = bands.raw if isinstance(bands.raw, dict) else {}
    table = raw.get(key) if key else None
    if not isinstance(table, dict):
        return None
    edges, kinds = [], set()
    for name in ("elite", "high", "medium"):
        th = table.get(name)
        if not isinstance(th, dict) or len(th) != 1:
            return None
        (k, v), = th.items()
        if k not in _HIGHER + _LOWER or isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        kinds.add(k in _HIGHER)
        edges.append(v)
    if len(kinds) != 1:
        return None
    e, h, m = edges
    if kinds == {True} and e > h > m:  # higher is better
        return ((None, m, 1), (m, h, 2), (h, e, 3), (e, None, 4))
    if kinds == {False} and e < h < m:  # lower is better
        return ((None, e, 4), (e, h, 3), (h, m, 2), (m, None, 1))
    return None


DORA_WORDS = ("low", "medium", "high", "elite")


def build_model(store: JsonlStore, team: TeamConfig, cfg: HealthConfig, catalogue: Catalogue,
                now: datetime, holidays: list[date], learning: dict | None = None,
                bands: Bands | None = None) -> DashboardModel:
    units = {m.id: m.unit for m in catalogue.metrics}  # Ruling Q1: unknown ids get ""
    refs = [m for a in cfg.areas for m in a.metrics]
    rows = latest_rows(store, team.key, [m.id for m in refs])
    today = now.astimezone(ZoneInfo(team.timezone)).date()
    areas: list[AreaColour] = []
    for area in sorted(cfg.areas, key=lambda a: a.order):
        colours = [metric_colour(ref, rows.get(ref.id, []), today, cfg, units.get(ref.id, ""))
                   for ref in area.metrics]
        areas.append(area_colour(area, colours))
    strips, names = {}, {}
    if bands is not None:
        for a in areas:
            for m in a.metrics:
                sb = dora_strip_bands(bands, m.metric_id)
                if sb is not None:
                    strips[m.metric_id] = sb
                    if m.value is not None and math.isfinite(m.value):
                        names[m.metric_id] = band(bands, BANDED[m.metric_id], m.value)
    runs = read_runs(store)
    succ = last_success(store)
    data_as_of = min(succ["github"], succ["linear"]) if "github" in succ and "linear" in succ else None
    return DashboardModel(
        team=team.name, built_at=now, data_as_of=data_as_of,
        stale=staleness(runs, now, team.timezone, cfg, holidays),
        overall=overall(areas),
        address_first=address_first(areas, cfg),
        areas=areas, timezone=team.timezone,
        stale_after=stale_after(now, team.timezone, cfg, holidays),
        learning=learning if learning and learning.get("status") == "ok" else None,
        learning_units=units if learning and learning.get("status") == "ok" else None,
        band_strips=strips or None, band_names=names or None)


# --------------------------------------------------------------------------- json


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _metric_dict(m: MetricColour) -> dict:
    return {"metric_id": m.metric_id, "colour": m.colour, "reason": m.reason, "value": m.value,
            "unit": m.unit, "n": m.n, "period": m.period, "first_seen": m.first_seen,
            "sparkline": m.sparkline}


def model_dict(model: DashboardModel) -> dict:
    colour, reds, yellows = model.overall
    s = model.stale
    out = {
        "team": model.team,
        "timezone": model.timezone,
        "built_at": _iso(model.built_at),
        "data_as_of": _iso(model.data_as_of),
        "stale_after": _iso(model.stale_after.astimezone(ZoneInfo(model.timezone)) if model.stale_after else None),
        "stale": {"stale": s.stale, "reason": s.reason, "last_success": _iso(s.last_success),
                  "missed_slots": s.missed_slots},
        "overall": {"colour": colour, "red_areas": reds, "yellow_areas": yellows},
        "address_first": [{"rank": i, "area_id": a.area_id, "area": a.name, "colour": a.colour,
                           "metric_id": m.metric_id, "reason": m.reason, "n": m.n, "period": m.period}
                          for i, a, m in model.address_first],
        "areas": [{"area_id": a.area_id, "name": a.name, "order": a.order, "colour": a.colour,
                   "metrics": [_metric_dict(m) for m in a.metrics]} for a in model.areas],
    }
    if model.learning:
        out["learning"] = model.learning
    return out


def render_json(model: DashboardModel) -> str:
    return json.dumps(model_dict(model), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- html

# Added to the page only when the learning section is shown, so the page without it is unchanged.
LEARNING_CSS = (".learning{margin-top:16px}.learning .tw{overflow-x:auto}"
                ".learning table{border-collapse:collapse;width:100%;table-layout:fixed}.learning th:first-child{width:30%}"
                ".learning th,.learning td{text-align:left;padding:4px 8px;border-top:1px solid var(--line)}"
                ".learning th,.learning td{padding:var(--s3) 12px;vertical-align:top}.learning tbody th{font-weight:500}.learning td.rng span{display:inline-block;vertical-align:middle}"
                ".learning td.rng svg.chart{display:block;width:176px;max-width:100%;margin:2px 0 var(--s1)}"
                ".learning .key{margin-top:0}.learning p.foot{margin-top:var(--s4)}.learning .reason{max-width:70ch}.learning ul.metrics li{max-width:70ch}"
                ".learning td span.red,.learning td span.green{white-space:nowrap}"
                ".learning ul.metrics li{display:block}.learning ul.metrics li svg.strip{width:240px;margin:var(--s2) 0 var(--s3)}")

LEARNING_KEY = STRIP_KEY
MAX_GAPS = 3  # "Biggest gaps": the top few, not every row that needs attention
LEARNING_WINDOW_NOTE = ("Ours here is the median over the window, judged against other teams; the areas above "
                        "judge the latest period against our own normal range, so the two can differ.")
LEARNING_FOOTER = "Company range = middle half of {n} teams measured the same way. Teams are not named."


DASHBOARD_CSS = """.overall .red,.overall .yellow,.overall .green,.overall .grey{white-space:nowrap}
.address{margin:var(--s5) 0 var(--s6)}
.address h2{margin-top:0}
ol.af{list-style:none;margin:0;padding:0}
ol.af li{padding-right:max(0px,calc(100% - 960px))!important}
ol.af li{display:flex;flex-wrap:wrap;align-items:center;padding:var(--s3) 0;border-top:1px solid var(--line);color:var(--text)}
ol.af li:last-child{border-bottom:1px solid var(--line)}
ol.af .badge{font-size:1.25rem;line-height:1.2;margin-right:var(--s3)}
ol.af .area{font-weight:600;margin-right:var(--s2)}
ol.af li>span.red,ol.af li>span.yellow{font-size:.875rem}
ol.af .name{color:var(--text)}
ol.af .reason{display:block;flex:1 1 0;min-width:0;margin:0 var(--s4) 0 var(--s2);font-size:.9375rem}
ol.af svg.chart{flex:0 0 240px;width:240px}
.grid{margin-top:var(--s6)}
.grid>section.area{break-inside:avoid;margin:0 0 var(--s6)}
@media (min-width:900px){.grid{columns:2;column-gap:var(--s6)}}
section.area{color:var(--text);border-top:1px solid var(--line);padding-top:var(--s3);min-width:0}
section.area.red{border-top:2px solid var(--red)}
section.area.yellow{border-top:2px solid var(--amber)}
section.area h2{margin:0 0 var(--s2);font-size:1.125rem;display:flex;align-items:center;gap:var(--s2);flex-wrap:wrap}
section.area h2 span.red,section.area h2 span.yellow,section.area h2 span.green,section.area h2 span.grey{
font:500 .8125rem var(--font-sans)}
li.metric{color:var(--text);display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:"id status" "val chart" "band band" "reason reason" "note note";
column-gap:var(--s3);row-gap:2px;align-items:center;padding:var(--s3) 0;border-top:1px solid var(--line)}
li.metric:first-child{border-top:0}
li.metric .id{grid-area:id;font-weight:500;overflow-wrap:anywhere}
li.metric>span.red,li.metric>span.yellow,li.metric>span.green,li.metric>span.grey{grid-area:status;justify-self:end;
font-size:.875rem;white-space:nowrap}
li.metric .val{grid-area:val;font-size:1.5rem;font-weight:600;line-height:1.2;min-height:1.2em}
li.metric .val.rating{font-size:.9375rem;font-weight:400;font-variant-numeric:normal}
.expand{margin:var(--s5) 0 0}.expand button{font:inherit;font-size:.875rem;color:var(--text);background:var(--surface);
border:1px solid var(--line-strong);padding:var(--s1) var(--s3);min-height:32px;cursor:pointer}
details.calm .glance{display:block;color:var(--muted);font-size:.8125rem;margin-top:2px}
li.metric .period{white-space:nowrap;font-size:.875rem;font-weight:400;color:var(--muted)}
li.metric svg.chart{grid-area:chart;width:240px;max-width:100%;justify-self:end}
li.metric svg.strip{grid-area:band;width:240px;max-width:100%;justify-self:start;margin-top:var(--s2)}
li.metric .reason{grid-area:reason}
li.metric .dora{grid-area:band;display:flex;align-items:center;gap:var(--s2);flex-wrap:wrap;margin-top:var(--s2)}
.dora-key{color:var(--muted);font-size:.8125rem}
ol.steps{display:inline;list-style:none;margin:0;padding:0}
ol.steps li{display:inline;font-size:.8125rem;color:var(--muted)}
ol.steps li+li::before{content:"·";margin:0 var(--s1)}
ol.steps li.on{font-weight:600;color:var(--text)}
ol.steps li.on.red{color:var(--red)}ol.steps li.on.yellow{color:var(--amber)}
ol.af a.area{color:inherit;text-decoration-color:var(--line-strong)}
.area-note{margin:var(--s2) 0 0}
section.area h2 .when{order:3;margin-left:auto;font:400 .8125rem var(--font-sans);color:var(--muted)}
details.calm{background:none;border:0;padding:0}
details.calm>summary{font-weight:400;color:var(--muted);font-size:.875rem;padding:var(--s1) 0;min-height:24px}
li.metric .id .sub,.learning th .sub{display:block;font-weight:400;font-size:.8125rem;color:var(--muted)}
li.metric .note{grid-area:note}
li.metric.green .reason{font-size:.8125rem}
li.metric.green .val,li.metric.grey .val{font-size:1.125rem;font-weight:500}
li.metric.grey .val{color:var(--muted)}
li.metric>span.green,section.area h2 span.green{color:var(--muted)}
li.metric>span.green svg.mark,section.area h2 span.green svg.mark{color:var(--green)}
ol.af .afv{font-weight:600;font-variant-numeric:tabular-nums}
@media (max-width:600px){
ol.af .reason{flex:1 1 100%;margin:var(--s1) 0 var(--s2)}
ol.af svg.chart{flex:0 0 auto;width:100%;max-width:240px}
li.metric{grid-template-columns:minmax(0,1fr) auto}
li.metric svg.chart{width:min(140px,36vw)}
li.metric{grid-template-areas:"id id" "val chart" "status chart" "band band" "reason reason" "note note"}
li.metric svg.strip{width:min(240px,100%)}
li.metric>span.red,li.metric>span.yellow,li.metric>span.green,li.metric>span.grey{justify-self:start}
li.metric .id{font-size:.9375rem}
li.metric .val{font-size:1.25rem}}"""


def _tag(colour: str) -> str:
    return f'<span class="{escape(colour)}">{status_mark(colour)} {LABELS[colour]}</span>'


def metric_name(metric_id: str) -> str:
    if metric_id in disp.LABELS:
        return disp.LABELS[metric_id]
    if metric_id in EXTRA_LABELS:
        return EXTRA_LABELS[metric_id]
    if metric_id.startswith(HEALTH_CHECK_PREFIX):
        return "Health check: " + metric_id[len(HEALTH_CHECK_PREFIX):].replace("_", " ")
    return metric_id


def _name(metric_id: str, cls: str = "name") -> str:
    hint = disp.HINTS.get(metric_id) or HEALTH_HINTS.get(metric_id)
    hint = f' <span class="sub">{escape(hint)}</span>' if hint and cls == "id" else ""
    return f'<span class="{cls}">{escape(metric_name(metric_id))}{hint}</span>'


COUNT_UNITS = {"items", "tickets", "projects", "issues", "incidents", "deploys", "days", "hours", "weeks"}


def unit_words(value: float, unit: str) -> str:
    """'1 item', '1 day': not '1 items'."""
    return unit[:-1] if value == 1 and unit in COUNT_UNITS else unit


def display_value(value: float, unit: str, metric_id: str | None = None) -> str:
    """Ruling D6: 3 significant figures, integers kept whole, no "count" or "ratio" words."""
    if metric_id in METRIC_UNITS and unit in ("count", ""):
        unit = METRIC_UNITS[metric_id]
    unit = unit_words(value, unit)
    if unit == "fraction":
        return disp.fmt_value(value, "", "fraction")
    if float(value).is_integer():
        num = str(int(value))
    else:
        num = disp.fmt_value(value, "", "")
    return num if unit in UNITS_NOT_SHOWN else f"{num} {escape(unit)}"


def _label(m: MetricColour) -> str:
    """The chart's spoken text: latest value, normal range and limit in the page's own units."""
    def v(x: float) -> str:
        return html_lib.unescape(display_value(x, m.unit, m.metric_id))
    n = len(m.sparkline)
    label = metric_name(m.metric_id)
    if m.metric_id.startswith(HEALTH_CHECK_PREFIX):
        rating = RATING_WORDS.get(int(m.value)) if m.value is not None and math.isfinite(m.value) else None
        if rating:
            label += f", latest rating {rating}"
    elif m.value is not None and math.isfinite(m.value):
        label += f", latest {v(m.value)}"
    lo, hi = m.limits
    if lo is not None and hi is not None:
        label += f", normal range {v(lo)} to {v(hi)}"
    if m.threshold is not None:
        label += f", limit {v(m.threshold)}"
    return label + f", last {n} {'period' if n == 1 else 'periods'}"


def _trend(m: MetricColour) -> str:
    health = m.metric_id.startswith(HEALTH_CHECK_PREFIX)
    series = m.sparkline
    if health:  # retros are rarer than weeks: plot the ratings there are, not 12 mostly empty slots
        series = [x for x in series if x is not None] or series
    return trend_chart(series, label=_label(m), status=m.colour,
                       band=m.limits if any(v is not None for v in m.limits) else None,
                       threshold=m.threshold, slots=max(len(series), 2) if health else SPARKLINE_LEN,
                       domain=(0.0, 2.0) if health else None, rules=health, bridge=True)


def overall_words(reds: int, yellows: int) -> str:
    """The verdict in words (spec: "5 areas need attention, 2 to watch")."""
    if not reds and not yellows:
        return "no area needs attention"
    parts = []
    if reds:
        parts.append(f"{reds} area{'s' if reds != 1 else ''} need{'' if reds != 1 else 's'} attention")
    if yellows:
        parts.append(f"{yellows} to watch")
    return ", ".join(parts)


def _af_value(m: MetricColour) -> str:
    """The latest value for an Address-first row, so the reader need not scroll to the tile for it."""
    if m.metric_id.startswith(HEALTH_CHECK_PREFIX) or m.value is None or not math.isfinite(m.value):
        return ""
    return f' <b class="afv">{display_value(m.value, m.unit, m.metric_id)}</b>'


def reason_after_value(m: MetricColour, value: str) -> str:
    """The reason without a leading copy of the value shown beside it ("6 items, above …" → "Above …")."""
    lead = html_lib.unescape(value) + ", "
    if value and m.reason.startswith(lead):
        rest = m.reason[len(lead):]
        return rest[:1].upper() + rest[1:]
    return m.reason


def nowrap_dates(text: str) -> str:
    """Escaped text whose ISO dates never break at their hyphens."""
    return re.sub(r"\d{4}-\d{2}-\d{2}", lambda d: f'<span class="nowrap">{d.group(0)}</span>', escape(text))


def _af_reason(m: MetricColour) -> str:
    shown = _af_value(m)
    if not shown:
        return m.reason
    return reason_after_value(m, display_value(m.value, m.unit, m.metric_id))


def _metric_li(m: MetricColour, strips: dict | None = None, names: dict | None = None,
               area_period: str | None = None) -> str:
    health = m.metric_id.startswith(HEALTH_CHECK_PREFIX)
    value = period = ""
    reason = m.reason
    if health:  # the retro rating sentence sits in the value slot, beside its chart
        rating = RATING_WORDS.get(int(m.value)) if m.value is not None and math.isfinite(m.value) else None
        value, reason = (nowrap_dates(m.reason), "") if rating else ("No rating", reason)
    elif m.value is not None:
        value = display_value(m.value, m.unit, m.metric_id)
        if m.period and m.period != area_period:  # the area heading names the usual period once
            period = f' <span class="period">({escape(m.period)})</span>'
        reason = reason_after_value(m, value)  # "4 items, above the yellow limit of 0" under a big "4 items"
    steps = ""
    ours = (names or {}).get(m.metric_id)
    if strips and m.metric_id in strips and ours:
        steps = dora_steps(ours, m.colour)
    val_cls = "val rating" if health else "val"
    return (f'<li class="metric {escape(m.colour)}">{_name(m.metric_id, "id")}'
            + (f'<span class="{val_cls}">{value}{period}</span>' if value or period else "") +
            f'{_tag(m.colour)}{_trend(m)}{steps}'
            + (f'<span class="reason">{escape(reason)}</span>' if reason else "") + '</li>')


def dora_steps(ours: str, colour: str) -> str:
    """Our DORA 2024 band as four labelled steps, low to elite, with ours filled: the band reads in
    words, never from a scaled position."""
    cls = colour if colour in ("red", "yellow") else "here"
    items = "".join(
        f'<li class="on {cls}" aria-current="true">{w}</li>' if w == ours else f"<li>{w}</li>"
        for w in DORA_WORDS)
    return (f'<div class="dora"><span class="dora-key">DORA 2024 band</span>'
            f'<ol class="steps" aria-label="DORA 2024 band: {escape(ours)}">{items}</ol></div>')


def _area_period(a: AreaColour) -> str | None:
    """The period most of an area's measured metrics report, shown once by its heading."""
    periods = [m.period for m in a.metrics if m.period and not m.metric_id.startswith(HEALTH_CHECK_PREFIX)]
    if not periods:
        return None
    return max(sorted(set(periods)), key=periods.count)


def period_words(period: str) -> str:
    """"2026-W48" → "week 48", "cycle-26" → "cycle 26"; anything else as it is."""
    m = re.fullmatch(r"(?:\d{4}-)?W(\d{1,2})", period)
    if m:
        return f"week {int(m.group(1))}"
    m = re.fullmatch(r"cycle-(\d+)", period)
    return f"cycle {m.group(1)}" if m else period


def _glance(m: MetricColour) -> str:
    name = metric_name(m.metric_id)
    value = display_value(m.value, m.unit, m.metric_id)
    words = html_lib.unescape(value).split(" ", 1)
    if len(words) == 2 and words[1].lower() in name.lower():  # "Projects at risk: 0", not "… 0 projects"
        value = escape(words[0])
    return f"{escape(name)}: {value}"


def _tile(a: AreaColour, rank: int | None, strips: dict | None = None, names: dict | None = None) -> str:
    badge = (f' <span aria-hidden="true">{BADGES[rank]}</span><span class="sr"> (address first, number {rank})</span>'
             if rank else "")
    period = _area_period(a)
    when = f'<span class="when">Latest: {escape(period_words(period))}</span>' if period else ""

    def ul(ms: list[MetricColour]) -> str:
        return f'<ul class="metrics">{"".join(_metric_li(m, strips, names, period) for m in ms)}</ul>'

    def calm(ms: list[MetricColour], words: str, glance: bool = False) -> str:
        n = len(ms)
        seen = ""
        if glance:  # a healthy area still shows its first few numbers without a click
            bits = [_glance(m) for m in ms
                    if m.value is not None and math.isfinite(m.value)
                    and not m.metric_id.startswith(HEALTH_CHECK_PREFIX)][:3]
            seen = f'<span class="glance">{" · ".join(bits)}</span>' if bits else ""
        return (f'<details class="calm"><summary>{n} {words if n != 1 else words.replace("metrics", "metric")}'
                f'{seen}</summary>{ul(ms)}</details>')

    if a.colour == "green":  # nothing to act on: one line, detail on demand (spec §2: detail increases down)
        body = calm(a.metrics, "metrics, none red or yellow", glance=True)
    else:  # show what needs attention; the area's green rows fold away under it
        loud = [m for m in a.metrics if m.colour != "green"]
        quiet = [m for m in a.metrics if m.colour == "green"]
        body = ul(loud) + (calm(quiet, "more metrics within normal range") if quiet else "")
    return (f'<section class="area {escape(a.colour)}" aria-labelledby="area-{escape(a.area_id)}">'
            f'<h2 id="area-{escape(a.area_id)}">{escape(a.name)}{badge} {_tag(a.colour)}{when}</h2>'
            f'{body}</section>')


def _learning_section(learning: dict, units: dict[str, str], tz: str) -> str:
    """Optional section from `em compare report` data (spec §7.4): our values, rounded company ranges,
    the biggest gaps with the top-quarter value, diverging trends and fixed template text only.
    Labels, units and number formats are the VP page's (em.compare.display). Empty when there is
    nothing to show."""
    from em.compare import display as d

    def plain(x: str) -> str:
        return html_lib.unescape(x)

    def strip_label(name, ours, rng):
        return f"{name}: ours {plain(ours)}; company middle half {plain(rng)}"

    rows, n = [], 0
    sizes = {m.get("n_teams") for a in learning.get("areas", []) for m in a["metrics"] if m.get("p25") is not None}
    show_teams = len(sizes) > 1  # one size for every row is said once, in the footer
    for a in learning.get("areas", []):
        for m in a["metrics"]:
            if m.get("p25") is None:
                continue
            mid, u = m["metric"], units.get(m["metric"], "")
            n = max(n, m.get("n_teams") or 0)
            ours = d.fmt_value(d.ours_value(m["ours"]), mid, u)
            rng = d.fmt_range(m["p25"], m["p75"], mid, u)
            strip = range_strip(label=strip_label(metric_name(mid), ours, rng), ours=m["ours"],
                                bands=[(m["p25"], m["p75"], 3)],
                                ours_status={"worse": "red", "better": "green"}.get(m["position"]))
            word = escape(d.POSITION_WORDS.get(m["position"], ""))
            mark = {"worse": "red", "better": "green"}.get(m["position"])
            position = f'<span class="{mark}">{status_mark(mark)} {word}</span>' if mark else word
            hint = d.HINTS.get(mid)
            hint = f' <span class="sub">{escape(hint)}</span>' if hint else ""
            if mid in d.PER_CYCLE:
                hint = ' <span class="sub">per cycle</span>' + hint
            rows.append(f'<tr role="row"><th scope="row" role="rowheader">{escape(metric_name(mid))}{hint}</th>'
                        f'<td role="cell" data-label="Ours">{ours}</td>'
                        f'<td role="cell" class="rng" data-label="Company range">{strip}<span>{rng}</span>'
                        f'{better_note(m["direction"])}</td>'
                        + (f'<td role="cell" data-label="Teams">{escape(m["n_teams"])}</td>' if show_teams else "")
                        +                         f'<td role="cell" data-label="Position">{position}</td></tr>')
    if not rows:
        return ""
    gaps = []
    for g in learning.get("gaps", [])[:MAX_GAPS]:
        # the numbers are in the table above; the gap adds why it matters and what others do
        gaps.append(f'<li><span class="id">{escape(metric_name(g["metric"]))}</span>'
                    f'<span class="reason">{escape(g["why"])}</span><span class="reason">{escape(g["practice"])}</span></li>')
    div = [f'<li>{escape(metric_name(x["metric"]))}: ours {escape(d.TREND_WORDS[x["our_trend"]])}, company '
           f'{escape(d.TREND_WORDS[x["company_trend"]])}</li>' for x in learning.get("diverging", [])]
    meta = [f"Last {escape(learning.get('window_weeks'))} weeks"]
    if learning.get("company_data_as_of"):
        meta.append(f"Company data as of {stamp_html(datetime.fromisoformat(learning['company_data_as_of']), tz)}")
    if learning.get("excluded_teams"):
        meta.append(escape(d.excluded_text(learning["excluded_teams"])))
    return ('<section class="learning"><h2>Learning from other teams</h2>\n'
            f'<p class="meta">{" · ".join(meta)}</p>\n'
            f'<p class="meta">{escape(LEARNING_WINDOW_NOTE)}</p>\n'
            f'<p class="meta key">{escape(LEARNING_KEY)}</p>\n'
            '<div class="tw"><table class="stack" role="table"><thead role="rowgroup"><tr role="row">'
            + "".join(f'<th scope="col" role="columnheader">{c}</th>'
                      for c in ("Metric", "Ours", "Company range") + (("Teams",) if show_teams else ())
                      + ("Position",))
            + f'</tr></thead><tbody role="rowgroup">{"".join(rows)}</tbody></table></div>\n'
            + (f'<h3>Biggest gaps</h3>\n<ul class="metrics">{"".join(gaps)}</ul>\n' if gaps else "")
            + '<h3>Diverging trends</h3>\n'
            + (f'<ul class="metrics">{"".join(div)}</ul>\n' if div else '<p class="meta">None in the window.</p>\n')
            + f'<p class="meta foot">{escape(LEARNING_FOOTER.format(n=n))}</p></section>\n')


def render_html(model: DashboardModel) -> str:
    learning = (_learning_section(model.learning, model.learning_units or {}, model.timezone)
                if model.learning else "")
    css = CSS + "\n" + DASHBOARD_CSS + ("\n" + LEARNING_CSS + "\n" + STACK_CSS if learning else "")
    colour, reds, yellows = model.overall
    ranks = {a.area_id: i for i, a, _ in model.address_first}
    asof = (f"Data as of {stamp_html(model.data_as_of, model.timezone)}" if model.data_as_of
            else "Data as of: no successful sync yet")
    banner = ""
    if model.stale.stale:
        banner = f'<p class="banner" role="status">Data may be out of date: {escape(model.stale.reason)}. {STALE_REMEDY}</p>'
    elif model.stale_after is not None:
        after = model.stale_after.astimezone(ZoneInfo(model.timezone)).isoformat()
        banner = (f'<p class="banner" id="stale-check" role="status" hidden data-stale-after="{escape(after)}" '
                  f'data-built="{escape(stamp(model.built_at, model.timezone))}"></p>')
    address = ""
    if model.address_first:
        entries = "".join(
            f'<li class="{escape(a.colour)}"><span class="badge" aria-hidden="true">{BADGES[i]}</span> '
            f'<a class="area" href="#area-{escape(a.area_id)}">{escape(a.name)}</a> {_tag(a.colour)}: '
            f'<span class="reason">{_name(m.metric_id)}{_af_value(m)} · {nowrap_dates(_af_reason(m))}</span>{_trend(m)}</li>'
            for i, a, m in model.address_first)
        address = (f'<section class="address" aria-label="Address first"><h2>Address first</h2>'
                   f'<ol class="af" role="list">{entries}</ol></section>')
    health_note = (" " + escape(HEALTH_CHECK_AREA_NOTE)
                   if any(m.metric_id.startswith(HEALTH_CHECK_PREFIX) for a in model.areas for m in a.metrics) else "")
    urgent = {"red": 0, "yellow": 1}
    # Address-first rank, then colour; stable, so config order within each
    shown = sorted(model.areas, key=lambda a: (ranks.get(a.area_id, len(BADGES) + 1), urgent.get(a.colour, 2)))
    tiles = "".join(_tile(a, ranks.get(a.area_id), model.band_strips, model.band_names) for a in shown)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">' +
        FONT_LINK +
        f"<title>{escape(model.team)} · Health</title>"
        f"<style>{css}</style></head><body><main>\n"
        f"<h1>{escape(model.team)}</h1>\n"
        f'<p class="meta">{asof} · Built {stamp_html(model.built_at, model.timezone)}</p>\n'
        f"{banner}\n"
        f'<p class="overall">Overall: {_tag(colour)} · {escape(overall_words(reds, yellows))}</p>\n'
        f'<p class="meta">{escape(NORMAL_RANGE_NOTE)}{health_note}</p>\n'
        f"{address}\n"
        f'<p class="expand"><button type="button" id="expand-all" hidden aria-expanded="false">'
        f'{EXPAND_WORDS[0]}</button></p>\n'
        f'<div class="grid">\n{tiles}\n</div>\n'
        f"{learning}"
        f"</main>{STALE_SCRIPT.replace('</script>', EXPAND_JS + '</script>')}</body></html>\n"
    )
