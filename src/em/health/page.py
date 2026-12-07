"""Dashboard page and JSON model (spec §2.1, §7.6).

`build_model` gathers stored rows and runs the colour engine; `render_html` and `render_json` only
format. Nothing is computed while rendering, and only the "Built" text depends on `built_at`."""

from __future__ import annotations

import html as html_lib
import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from em.compare import display as disp
from em.config import Catalogue, TeamConfig
from em.health.colour import (
    AreaColour,
    Colour,
    MetricColour,
    address_first,
    area_colour,
    is_recent,
    previous_colour,
    metric_colour,
    overall,
)
from em.dashboard_config import HealthConfig
from em.health.rows import latest_rows
from em.staleness import Staleness, stale_after, staleness
from em.pagelinks import page_list
from em.charts import obs_chart, range_strip, status_mark
from em.compute import BANDED
from em.stats.bands import Bands, band
from em.render import CSS, FONT_LINK, SPARKLINE_LEN, STACK_CSS, STALE_REMEDY, STALE_SCRIPT, STRIP_KEY, better_note, escape, icon, rail, rail_entry, stamp, stamp_html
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
HEALTH_HINTS = {"forecast.backtest_calibration": "how often the 85% forecast held on past weeks; near 85% is right"}
PERCENT_METRICS = {"forecast.backtest_calibration"}  # shares stored as 0-1 but read as percentages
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
             'b.textContent=o?' + json.dumps(EXPAND_WORDS[1]) + ':' + json.dumps(EXPAND_WORDS[0]) + '})})();'
             # a link to a metric folded away inside a closed details opens it first
             '(function(){function show(){var t=location.hash&&document.getElementById(location.hash.slice(1));'
             'for(var p=t&&t.parentElement;p;p=p.parentElement){if(p.tagName==="DETAILS")p.open=true}'
             'if(t)t.scrollIntoView()}window.addEventListener("hashchange",show);show()})();')
SHORT_NOTE = "Each metric is judged against its own normal range; shading shows how close it is to a limit."
NORMAL_RANGE_NOTE = ("Each metric is judged against its normal range: the band it usually stays within, worked out "
                     "from its own recent history. Each sheet shades the zones of the rule that judged the metric, on the worse "
                     "side only: amber near a limit, red past it; for DORA metrics, the medium and low bands.")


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
    definitions: dict[str, str] | None = None  # catalogue definitions, shown under "What is this?"; never serialised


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
                # our band in words even when the table's edges can't be drawn as value bands
                # (DORA 2024's change failure rate puts medium at 10%, stricter than high's 20%)
                if m.metric_id in BANDED and m.value is not None and math.isfinite(m.value):
                    try:
                        names[m.metric_id] = band(bands, BANDED[m.metric_id], m.value)
                    except (AttributeError, KeyError, TypeError, ValueError):  # a malformed table: no name
                        pass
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
        band_strips=strips or None, band_names=names or None,
        definitions={m.id: m.definition for m in catalogue.metrics if m.definition} or None)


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
LEARNING_CSS = (".learning{margin-top:var(--s8)}.learning h2{margin-top:0}"
                ".learning .tw{overflow-x:auto;background:var(--surface);border:1px solid var(--line-strong);border-radius:6px}"
                ".learning table{border-collapse:collapse;width:100%;table-layout:fixed}.learning th:first-child{width:30%}"
                ".learning th,.learning td{text-align:left;padding:var(--s4);border-top:1px solid var(--line);vertical-align:top}"
                ".learning thead th{border-top:0;background:var(--bg);font-size:.75rem;color:var(--muted)}"
                ".learning tbody th{font-weight:700}.learning th .sub{display:block;font-weight:400;font-size:.8125rem;color:var(--muted)}"
                ".learning td:nth-child(2){font-size:1.125rem;font-weight:800;font-variant-numeric:tabular-nums}"
                ".learning td.rng span{display:inline-block;vertical-align:middle}"
                ".learning td.rng svg.chart{display:block;width:176px;max-width:100%;margin:2px 0 var(--s1)}"
                ".learning .key{margin-top:0}.learning p.foot{margin-top:var(--s4)}.learning .reason{max-width:70ch}"
                ".learning td .st{white-space:nowrap}"
                ".learning h3{margin-top:var(--s7)}.learning ul.metrics{list-style:none;margin:0;padding:0;border-top:2px solid var(--text);max-width:72ch}"
                ".learning ul.metrics li{display:block;max-width:72ch;padding:var(--s3) 0;border-bottom:1px solid var(--line-strong)}"
                ".learning ul.metrics .id{font-weight:700}.learning .reason{display:block;color:var(--muted);font-size:.9375rem}")

LEARNING_KEY = STRIP_KEY
MAX_GAPS = 3  # "Biggest gaps": the top few, not every row that needs attention
LEARNING_WINDOW_NOTE = ("Ours here is the median over the window, judged against other teams; the areas above "
                        "judge the latest period against our own normal range, so the two can differ.")
LEARNING_FOOTER = "Company range = middle half of {n} teams measured the same way. Teams are not named."


DASHBOARD_CSS = """section.area,ol.af li,.row{color:var(--text)}
.lede{color:var(--muted);max-width:54ch;margin:0 0 var(--s2)}
details.how{background:none;border:0;padding:0;margin:0 0 var(--s3);max-width:62ch;color:var(--muted)}
details.how>summary{font-weight:400;font-size:.9375rem;color:var(--muted);min-height:32px}
details.how p{margin:var(--s2) 0 0}
.back{margin:0 0 var(--s4);max-width:72ch}.back .st{margin-right:6px}.back .sub{color:var(--muted);font-size:.8125rem}
.also{margin:var(--s3) 0 0;color:var(--muted)}.also a{color:var(--text);text-underline-offset:3px}
.nc{margin:var(--s3) 0 0;color:var(--muted);font-size:.875rem}
details.def{background:none;border:0;padding:0;margin-top:2px}
details.def>summary{font-weight:400;font-size:.8125rem;color:var(--muted)}
details.def p{margin:4px 0 0;color:var(--muted);font-size:.8125rem;max-width:48ch}
.dora.ref .dora-key,.dora.ref li.on{color:var(--muted)}
.obs .was{fill:none;stroke-width:1.25}.obs .was.red{stroke:var(--red)}.obs .was.yellow{stroke:var(--amber)}
.obs .oh{font-size:12px}
.ch .wkm.own{display:flex;justify-content:space-between;font-size:.75rem;color:var(--muted);padding:0 4px 4px;width:100%}
.ch{flex-direction:column;justify-content:center}
.vl .old{color:var(--muted);font-size:1.25rem}
.zkey{display:flex;gap:var(--s5);flex-wrap:wrap;align-items:center;color:var(--muted);font-size:.875rem;margin:0 0 var(--s7)}
.zkey .zn{background:var(--surface);box-shadow:inset 0 0 0 1px var(--line-strong)}
.zkey .zc{height:0!important;border-top:1px dashed var(--range-edge);border-radius:0!important;vertical-align:3px!important}
.address{margin:0 0 var(--s8)}
.address h2{margin:0}
ol.af{list-style:none;margin:var(--s5) 0 0;padding:0;border-top:2px solid var(--text)}
ol.af li{display:grid;grid-template-columns:56px minmax(0,260px) minmax(0,1fr) auto;grid-template-areas:"rk ar mt av" "rk ar ad sn";
column-gap:var(--s5);row-gap:4px;padding:var(--s5) 0;border-bottom:1px solid var(--line-strong);align-items:baseline}
ol.af .rk{grid-area:rk;font-size:2.5rem;font-weight:800;line-height:1;color:var(--muted)}
ol.af a.area{grid-area:ar;display:flex;align-items:center;gap:10px;font-size:1.375rem;font-weight:700;text-decoration:none;color:var(--text)}
ol.af a.area svg.ic{width:22px;height:22px;color:var(--muted)}
ol.af .mt{grid-area:mt;font-weight:700;font-size:1.125rem;color:var(--text);text-decoration-color:var(--muted);
text-underline-offset:3px}
.row{scroll-margin-top:var(--s5)}
ol.af .afv{grid-area:av;font-size:1.75rem;font-weight:800;text-align:right;line-height:1;white-space:nowrap;font-variant-numeric:tabular-nums}
ol.af .afv small,.vl small{font-size:.875rem;font-weight:700;color:var(--muted)}
ol.af .ad{grid-area:ad;color:var(--muted)}
ol.af .sn{grid-area:sn;text-align:right;font-size:.875rem;color:var(--muted)}
.expand{margin:0 0 var(--s6)}.expand button{font:inherit;font-size:.9375rem;font-weight:700;color:var(--text);background:var(--surface);
border:1px solid var(--line-strong);border-radius:4px;padding:var(--s2) var(--s4);min-height:40px;cursor:pointer}
section.area{margin:0 0 var(--s8);scroll-margin-top:var(--s5)}
section.area>header{display:flex;align-items:center;gap:var(--s4);flex-wrap:wrap;margin:0 0 var(--s4)}
section.area h2{display:flex;align-items:center;gap:14px;margin:0;scroll-margin-top:var(--s5)}
section.area h2 svg.ic{width:30px;height:30px;color:var(--muted)}
section.area>header .st{font-size:1.125rem}
section.area .cnt{margin-left:auto;color:var(--muted)}
.sheet{background:var(--surface);border:1px solid var(--line-strong);border-radius:6px;overflow:hidden}
.colhead,.row{display:grid;grid-template-columns:minmax(0,300px) 150px minmax(0,1fr) 150px;align-items:center}
.colhead{font-size:.75rem;font-weight:700;color:var(--muted);border-bottom:1px solid var(--line-strong);background:var(--bg)}
.colhead>span{padding:10px 16px}
.colhead .wk{display:grid;grid-template-columns:repeat(12,1fr);padding:10px 0;text-align:center;font-variant-numeric:tabular-nums}
.row{border-bottom:1px solid var(--line);min-height:96px}
.sheet>.row:last-child{border-bottom:0}
.nm{padding:18px 16px;display:flex;flex-direction:column;gap:4px;min-width:0}
.nm b{font-size:1.0625rem}
.nm .sub,.nm .rs{color:var(--muted);font-size:.875rem;line-height:1.4}
.nm .sub{font-size:.8125rem}
.vl{padding:0 16px;font-size:1.75rem;font-weight:800;line-height:1.1;white-space:nowrap;font-variant-numeric:tabular-nums}
.vl.rating{font-size:1.375rem}
.row.quiet .vl{font-size:1.25rem;font-weight:700;color:var(--muted)}
.ch{align-self:stretch;display:flex;align-items:center;border-left:1px solid var(--line);border-right:1px solid var(--line)}
.ch svg.obs{width:100%;height:auto;display:block}
.obs .z-watch{fill:var(--amber-soft)}.obs .z-trig{fill:var(--red-soft)}
.obs .col{stroke:var(--line);stroke-width:1}
.obs .lim{stroke-dasharray:4 3;stroke-width:1.25}.obs .lim.red{stroke:var(--red)}.obs .lim.yellow{stroke:var(--amber)}
.obs .ctr{fill:none;stroke:var(--range-edge);stroke-dasharray:2 3;stroke-width:1}
.colhead .sk{display:block;font-weight:400;margin-top:2px}.colhead .sk i,.zkey i{display:inline-block;width:14px;height:9px;border-radius:2px;margin:0 4px 0 0;vertical-align:-1px}
.colhead .sk i+i{margin-left:8px}.sk .zw,.zkey .zw{background:var(--amber-soft);box-shadow:inset 0 0 0 1px var(--amber)}
.sk .zt,.zkey .zt{background:var(--red-soft);box-shadow:inset 0 0 0 1px var(--red)}
.ch .wkm{display:none}
.obs .ln{fill:none;stroke:var(--text);stroke-width:1.75}
.obs .pt{fill:var(--range-edge)}.obs .pt.clip{fill:var(--surface);stroke:var(--range-edge);stroke-width:1.5}.obs .last.red{fill:var(--red)}.obs .last.yellow{fill:var(--amber)}
.obs .last.green{fill:var(--green)}.obs .last.grey{fill:var(--grey)}.obs .empty{stroke:var(--line-strong)}
.sc{padding:0 16px;display:flex;flex-direction:column;gap:2px}
.sc small{color:var(--muted);font-size:.8125rem}
details.calm{border-top:1px solid var(--line-strong);background:var(--surface);padding:0}
.sheet>details.calm:first-child{border-top:0}
.sheet.calm-only{background:none;border:0;border-top:1px solid var(--line-strong);border-radius:0}
.sheet.calm-only details.calm{background:none;border:0}.sheet.calm-only details.calm>summary{padding-left:0}
details.calm>summary{padding:14px 16px;font-weight:400;color:var(--muted);font-size:.9375rem;min-height:44px}
details.calm .glance{display:block;color:var(--muted);font-size:.8125rem;margin-top:2px}
details.calm .row{border-bottom:0;border-top:1px solid var(--line)}
.dora{display:flex;align-items:center;gap:var(--s2);flex-wrap:wrap}
.dora-key{color:var(--muted);font-size:.8125rem}
ol.steps{display:inline;list-style:none;margin:0;padding:0}
ol.steps li{display:inline;font-size:.8125rem;color:var(--muted)}
ol.steps li+li::before{content:"·";margin:0 var(--s1)}
ol.steps li.on{font-weight:700;color:var(--text)}
ol.steps li.on.red{color:var(--red)}ol.steps li.on.yellow{color:var(--amber)}
@media (max-width:900px){
ol.af li{grid-template-columns:36px minmax(0,1fr) auto;grid-template-areas:"rk ar av" "rk mt mt" "rk ad ad" "rk sn sn"}
ol.af .rk{font-size:1.75rem}ol.af a.area{font-size:1.125rem}ol.af .afv{font-size:1.375rem}ol.af .sn{text-align:left}
.colhead{display:none}
.row{grid-template-columns:minmax(0,1fr) auto;grid-template-areas:"nm vl" "ch ch" "sc sc";min-height:0}
.nm{grid-area:nm;padding:14px 16px 4px}.vl{grid-area:vl;font-size:1.375rem;padding:14px 16px 4px;align-self:start}
.ch{grid-area:ch;border:0;padding:0 16px;flex-direction:column;align-items:stretch}
.ch .wkm{display:flex;justify-content:space-between;font-size:.75rem;color:var(--muted);font-variant-numeric:tabular-nums}.sc{grid-area:sc;flex-direction:row;gap:12px;padding:8px 16px 14px}
section.area .cnt{margin-left:0;width:100%}
.zkey{display:grid;grid-template-columns:1fr 1fr;gap:var(--s2) var(--s4)}}"""

def _tag(colour: str) -> str:
    return f'<span class="st {escape(colour)}">{status_mark(colour)} {LABELS[colour]}</span>'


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
    if metric_id in PERCENT_METRICS:
        unit = "fraction"
    if unit == "hours" and 0 < value < 1:  # 0.895 hours reads as 54 minutes
        mins = round(value * 60)
        return f"{mins} minute{'' if mins == 1 else 's'}"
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
    if m.role == "band" and m.bands and m.bands[-1]:
        label += f", DORA band {m.bands[-1]}"
    elif lo is not None and hi is not None:
        label += f", normal range {v(lo)} to {v(hi)}"
    if m.yellow_above is not None or m.red_above is not None:
        limits = [f"{c} above {v(x)}" for c, x in (("yellow", m.yellow_above), ("red", m.red_above)) if x is not None]
        label += ", " + " and ".join(limits)
    elif m.threshold is not None:
        label += f", limit {v(m.threshold)}"
    return label + f", last {n} {'period' if n == 1 else 'periods'}"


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
        return _clean_reason(m.reason)
    return _clean_reason(reason_after_value(m, display_value(m.value, m.unit, m.metric_id)))


def metric_anchor(metric_id: str) -> str:
    """A stable anchor for a metric's sheet row: "m-flow-cycle_time"."""
    return "m-" + re.sub(r"[^a-z0-9_]+", "-", metric_id.lower())


def _run_start(m: MetricColour) -> int:
    """Index where the current same-colour run begins in the window."""
    i = len(m.spark_colours) - 1
    while i > 0 and m.spark_colours[i - 1] == m.colour:
        i -= 1
    return max(i, 0)


def _earlier_same(m: MetricColour) -> list[str]:
    """Earlier periods in the sheet's window that were the same colour, before the current run."""
    run = _run_start(m)
    return [p for p, c in zip(m.spark_periods[:run], m.spark_colours[:run]) if c == m.colour]


def _when(period: str, latest: str | None) -> str:
    """"week 44", or "week 52 of 2026" when the year differs from the latest period's."""
    k, lk = pkey(period), pkey(latest)
    words = period_words(period)
    if k and lk and k[0] == "W" and k[1] and lk[1] and k[1] != lk[1]:
        return f"{words} of {k[1]}"
    return words


def since(m: MetricColour) -> str:
    """What changed for a flagged metric: "new this period" (from calm), "eased from red this period",
    "red again this period (also C20, C21)", "turned red this period", or "since week 44"."""
    if m.colour not in ("red", "yellow") or not m.first_seen:
        return ""
    if m.first_seen != m.period:
        return f"since {_when(m.first_seen, m.period)}"
    prev = previous_colour(m)
    if prev == "red" and m.colour == "yellow":
        return "eased from red this period"
    if prev == "yellow" and m.colour == "red":
        return "turned red this period"
    earlier = _earlier_same(m)
    if earlier:
        if len(earlier) <= 3:
            return f"{m.colour} again this period (also {', '.join(columns_label(p) for p in earlier)})"
        unit = "cycles" if (pkey(m.period) or ("",))[0] == "C" else "weeks"
        return f"{m.colour} again this period (also {len(earlier)} earlier {unit})"
    return "new this period"


def columns_label(period: str) -> str:
    k = pkey(period)
    return f"{k[0]}{k[2]}" if k else period


def _rating(m: MetricColour) -> str | None:
    return RATING_WORDS.get(int(m.value)) if m.value is not None and math.isfinite(m.value) else None


def value_html(m: MetricColour) -> str:
    """The latest value: the number large and its unit small, so the column never wraps."""
    if m.metric_id.startswith(HEALTH_CHECK_PREFIX):
        r = _rating(m)
        return f"<small>rated</small> {r}" if r else "<small>no rating</small>"
    if m.value is None or not math.isfinite(m.value):
        last = [(p, v) for p, v in zip(m.spark_periods, m.sparkline) if v is not None and math.isfinite(v)]
        if not last:
            return "–"
        p, v = last[-1]
        num, _, unit = html_lib.unescape(display_value(v, m.unit, m.metric_id)).partition(" ")
        return (f'<span class="old">{escape(num)}' + (f" <small>{escape(unit)}</small>" if unit else "")
                + '</span>')  # the reason says "last data week 40"
    num, _, unit = html_lib.unescape(display_value(m.value, m.unit, m.metric_id)).partition(" ")
    return escape(num) + (f" <small>{escape(unit)}</small>" if unit else "")


def pkey(period: str | None) -> tuple[str, int | None, int] | None:
    """A period's column key: ("W", 2026, 48) for "2026-W48", ("W", None, 48) for a bare "W48",
    ("C", None, 26) for "cycle-26"."""
    w = re.fullmatch(r"(?:(\d{4})-)?W(\d{1,2})", period or "")
    if w:
        return ("W", int(w.group(1)) if w.group(1) else None, int(w.group(2)))
    c = re.fullmatch(r"cycle-(\d+)", period or "")
    return ("C", None, int(c.group(1))) if c else None


def column_keys(period: str | None) -> list[tuple[str, int | None, int] | None]:
    """The keys of an area's 12 columns, ending at `period`. Weeks come from the calendar (ISO weeks,
    so a 53-week year keeps its W53 and the next year starts at W1); a bare "W48" without a year can
    only count back by 52."""
    k = pkey(period)
    if k is None:
        return [None] * SPARKLINE_LEN
    kind, year, n = k
    if kind == "W" and year is not None:
        try:
            end = date.fromisocalendar(year, n, 1)
        except ValueError:  # a malformed week (W00, W54, or W53 in a 52-week year): no dated columns
            return [None] * SPARKLINE_LEN
        out = []
        for back in range(SPARKLINE_LEN - 1, -1, -1):
            y, w, _ = (end - timedelta(weeks=back)).isocalendar()
            out.append(("W", y, w))
        return out
    if kind == "W":
        weeks = 53 if n == 53 else 52  # a bare week has no year; a W53 at least proves its year had one
        return [("W", None, (n - 12 + i) % weeks + 1) for i in range(12)]
    return [("C", None, n - 11 + i) if n - 11 + i > 0 else None for i in range(12)]


def _index(keys: list) -> tuple[dict, dict]:
    """Exact and year-blind lookups for the columns."""
    exact = {k: i for i, k in enumerate(keys) if k is not None}
    loose = {(k[0], k[2]): i for i, k in enumerate(keys) if k is not None}
    return exact, loose


def _find(index: tuple[dict, dict], key) -> int | None:
    exact, loose = index
    if key is None:
        return None
    if key in exact:
        return exact[key]
    # a key or a column without a year (tests, older rows) matches on the week alone
    if key[1] is None or all(k[1] is None for k in exact):
        return loose.get((key[0], key[2]))
    return None


def _placed(m: MetricColour, keys: list) -> tuple[list, list, bool]:
    """(values, history, own_axis): the metric's points placed under the sheet's columns by period. A
    metric whose periods are of another kind (a weekly count in a cycle sheet) keeps its own last 12
    points in order instead, and says so (own_axis). A point after the last column is not drawn; the
    row names its period."""
    index = _index(keys)
    if not index[0]:  # the sheet has no dated columns: keep the metric's own order
        return list(m.sparkline), list(m.history), False
    vals: list = [None] * len(keys)
    hist: list = [None] * len(keys)
    periods = m.spark_periods or []
    placed = False
    for j, p in enumerate(periods):
        i = _find(index, pkey(p))
        if i is not None:
            vals[i] = m.sparkline[j] if j < len(m.sparkline) else None
            hist[i] = m.history[j] if j < len(m.history) else None
            placed = True
    if placed or not periods:
        if not periods:  # no period data: keep the old order (tests and hand-built models)
            return list(m.sparkline), list(m.history), False
        return vals, hist, False
    return list(m.sparkline), list(m.history), True


def _obs(m: MetricColour, keys: list, strips: dict | None = None) -> tuple[str, bool]:
    vals, hist, own = _placed(m, keys)
    kind = {"health_check": "rating", "threshold": "threshold"}.get(m.role, "xmr")
    if m.metric_id.startswith(HEALTH_CHECK_PREFIX):
        kind = "rating"
    bands = (strips or {}).get(m.metric_id)
    per_band = None
    if m.role == "band" and bands:
        kind = "band"
    elif m.role == "band":  # judged by DORA band but the edges aren't ordered: shade each week by its band
        kind, per_band = "bandcol", _placed_bands(m, keys)
    bad = {"lower_better": "up", "higher_better": "down"}.get(m.direction or "")
    if kind == "threshold" and m.yellow_above is None and m.red_above is None and m.threshold is not None:
        ya, ra = None, m.threshold  # a hand-built model with only the old single threshold
    else:
        ya, ra = m.yellow_above, m.red_above
    if kind == "xmr" and not any(hist) and any(v is not None for v in m.limits):
        lo, up = m.limits  # no per-period history: the latest limits across the sheet
        hist = [((lo + up) / 2 if lo is not None and up is not None else None, lo, up)] * len(vals)
    drawn = [(k, v) for k, v in zip(keys, vals) if v is not None]
    at = _find(_index(keys), pkey(m.period)) if m.period and any(keys) else None
    latest_drawn = (own or not m.period or not any(keys) or not m.spark_periods
                    or (at is not None and at < len(vals) and vals[at] is not None))
    label = _label(m).rsplit(", last ", 1)[0] + f", {len(drawn)} point{'' if len(drawn) == 1 else 's'} shown"
    if m.colour == "grey" and drawn and any(keys):
        label += ": " + ", ".join(f"{k[0]}{k[2]} {html_lib.unescape(display_value(v, m.unit, m.metric_id))}"
                                  for k, v in drawn if k)
    if not latest_drawn:
        label += f"; the latest, {period_words(m.period)}, is after the last column"
    # rings mark earlier episodes only: the current run is what "since week N" already describes
    run = _run_start(m)
    earlier = [c if j < run else None for j, c in enumerate(m.spark_colours)]
    past = _placed_seq(m, keys, earlier) if not own else earlier
    return obs_chart(vals, label=label, status=m.colour, kind=kind, history=hist, bad=bad,
                     last_is_latest=latest_drawn, past=past,
                     overhang_label=columns_label(m.period) if not latest_drawn and m.period else "",
                     overhang=(m.value if not latest_drawn and m.value is not None and kind != "rating" else None),
                     yellow_above=ya, red_above=ra, bands=bands, column_bands=per_band,
                     slots=len(vals) or SPARKLINE_LEN), own


def _placed_seq(m: MetricColour, keys: list, seq: list) -> list:
    """Any per-point list (colours, bands) placed under the sheet's columns like the values."""
    index = _index(keys)
    out: list = [None] * len(keys)
    if not index[0] or not m.spark_periods:
        return (list(seq) + [None] * len(keys))[:len(keys)]
    for j, p in enumerate(m.spark_periods):
        i = _find(index, pkey(p))
        if i is not None and j < len(seq):
            out[i] = seq[j]
    return out


def _placed_bands(m: MetricColour, keys: list) -> list:
    """Each column's DORA band name, placed like the values."""
    index = _index(keys)
    out: list = [None] * len(keys)
    if not index[0] or not m.spark_periods:
        return (list(m.bands) + [None] * len(keys))[:len(keys)]
    for j, p in enumerate(m.spark_periods):
        i = _find(index, pkey(p))
        if i is not None and j < len(m.bands):
            out[i] = m.bands[j]
    return out


_PERIOD_IN_REASON = re.compile(r" \((?:\d{4}-)?W\d{1,2}\)| \(cycle-\d+\)")


def _clean_reason(reason: str) -> str:
    """Drop the trailing raw period ("(2026-W48)"): the sheet's columns and the row's period say it."""
    return _PERIOD_IN_REASON.sub("", reason)


def _last_seen(m: MetricColour) -> str:
    """For a grey metric with older points: when its data stops."""
    seen = [p for p, v in zip(m.spark_periods, m.sparkline) if v is not None]
    if m.colour != "grey" or not seen or seen[-1] == m.period:
        return ""
    return f"last data {period_words(seen[-1])}"


def _metric_row(m: MetricColour, strips: dict | None = None, names: dict | None = None,
                area_period: str | None = None, quiet: bool = False, defs: dict | None = None) -> str:
    chart, own = _obs(m, column_keys(area_period), strips)
    labels = columns(area_period)
    health = m.metric_id.startswith(HEALTH_CHECK_PREFIX)
    if health:
        reason = m.reason
    else:
        shown = display_value(m.value, m.unit, m.metric_id) if m.value is not None else ""
        reason = reason_after_value(m, shown)
    reason = _clean_reason(reason)
    gap = _last_seen(m)
    if gap:
        reason = f"{reason} · {gap}"
    period = ""
    own_seen = [p for p, v in zip(m.spark_periods, m.sparkline) if v is not None]
    if own:  # another cadence than the sheet's columns
        n_own = len(own_seen) or len([v for v in m.sparkline if v is not None])
        kind_words = "weeks" if (pkey(m.period) or ("",))[0] == "W" else "periods"
        period = (f' <span class="sub">(its own last {n_own} {kind_words if n_own != 1 else kind_words[:-1]}, '
                  f'not this sheet\'s columns)</span>')
    elif not health and m.period and m.period != area_period:  # the column header names the usual period
        later = _find(_index(column_keys(area_period)), pkey(m.period)) is None and any(column_keys(area_period))
        period = f' <span class="sub">(latest: {escape(period_words(m.period))})</span>'
    hint = disp.HINTS.get(m.metric_id) or HEALTH_HINTS.get(m.metric_id)
    steps = ""
    ours = (names or {}).get(m.metric_id)
    if ours in DORA_WORDS:
        steps = dora_steps(ours, m.colour, reference=m.colour == "grey")
    when = since(m)
    return (f'<div class="row {escape(m.colour)}{" quiet" if quiet else ""}" role="row" id="{metric_anchor(m.metric_id)}">'
            f'<div class="nm" role="rowheader"><b>{escape(metric_name(m.metric_id))}</b>{period}'
            + (f'<span class="sub">{escape(hint)}</span>' if hint else "")
            + f'<span class="rs">{nowrap_dates(reason)}</span>{steps}'
            + (f'<details class="def"><summary>What is this?</summary><p>{escape((defs or {})[m.metric_id])}</p></details>'
               if (defs or {}).get(m.metric_id) and not health else "") + '</div>'
            f'<div class="vl{" rating" if health else ""}" role="cell">{value_html(m)}</div>'
            f'<div class="ch" role="cell">{chart}'
            + (_own_labels(own_seen) if own else "" if not labels[0] and not labels[-1] else
               f'<span class="wkm" aria-hidden="true"><span>{labels[0]}</span><span>{labels[5]}</span>'
               f'<span>{labels[-1]}</span></span>') + '</div>'
            f'<div class="sc" role="cell">{_tag(m.colour)}'
            + (f"<small>{escape(when)}</small>" if when else "") + '</div></div>')

def _own_labels(periods: list[str]) -> str:
    """First, middle and last labels for a row on its own axis, shown on every width."""
    if not periods:
        return ""
    picks = [periods[0], periods[len(periods) // 2], periods[-1]]
    return ('<span class="wkm own" aria-hidden="true">'
            + "".join(f"<span>{escape(columns_label(p))}</span>" for p in picks) + "</span>")


def dora_steps(ours: str, colour: str, reference: bool = False) -> str:
    """Our DORA 2024 band as four labelled steps, low to elite, with ours filled: the band reads in
    words, never from a scaled position."""
    cls = colour if colour in ("red", "yellow") else "here"
    items = "".join(
        f'<li class="on {cls}" aria-current="true">{w}</li>' if w == ours else f"<li>{w}</li>"
        for w in DORA_WORDS)
    key = "DORA 2024 band, for reference (not judged yet)" if reference else "DORA 2024 band"
    return (f'<div class="dora{" ref" if reference else ""}"><span class="dora-key">{key}</span>'
            f'<ol class="steps" aria-label="DORA 2024 band: {escape(ours)}">{items}</ol></div>')


def _area_period(a: AreaColour) -> str | None:
    """The period most of an area's measured metrics report, shown once by its heading."""
    periods = [m.period for m in a.metrics if m.period and not m.metric_id.startswith(HEALTH_CHECK_PREFIX)]
    if not periods:
        return None
    return max(set(periods), key=lambda p: (periods.count(p), _order(p)))


def period_words(period: str) -> str:
    """"2026-W48" → "week 48", "cycle-26" → "cycle 26"; anything else as it is."""
    m = re.fullmatch(r"(?:\d{4}-)?W(\d{1,2})", period)
    if m:
        return f"week {int(m.group(1))}"
    m = re.fullmatch(r"cycle-(\d+)", period)
    return f"cycle {m.group(1)}" if m else period


def _glance(m: MetricColour) -> str:
    name = metric_name(m.metric_id)
    if m.metric_id.startswith(HEALTH_CHECK_PREFIX):
        r = _rating(m)
        return f"{escape(name.removeprefix('Health check: ').capitalize())}: rated {r}" if r else ""
    value = display_value(m.value, m.unit, m.metric_id)
    words = html_lib.unescape(value).split(" ", 1)
    if len(words) == 2 and words[1].lower() in name.lower():  # "Projects at risk: 0", not "… 0 projects"
        value = escape(words[0])
    return f"{escape(name)}: {value}"


def columns(period: str | None) -> list[str]:
    """Column labels for an area's last 12 periods, from its latest one ("W37" … "W48", "C15" … "C26")."""
    return [f"{k[0]}{k[2]}" if k else "" for k in column_keys(period)]


SHEET_KEY = ('<span class="sk" aria-hidden="true"><i class="zw"></i>near the limit <i class="zt"></i>past it</span>')

NOT_CONFIGURED = "Not configured"


def _latest_words(a: AreaColour, period: str | None) -> str:
    """"latest week 48", or for cycles "latest cycle 26, started 2026-11-09"."""
    if not period:
        return ""
    words = f"latest {period_words(period)}"
    if (pkey(period) or ("",))[0] == "C":
        start = next((m.period_start for m in a.metrics if m.period == period and m.period_start), None)
        if start:
            words += f", started {start}"
    return words


def _also_flagged(model: DashboardModel) -> str:
    """Red and yellow areas beyond Address first's three, so none is silently dropped."""
    listed = {a.area_id for _, a, _ in model.address_first}
    rest = [a for a in model.areas if a.colour in ("red", "yellow") and a.area_id not in listed]
    if not rest:
        return ""
    parts = []
    for colour in ("red", "yellow"):
        names = [a for a in rest if a.colour == colour]
        if names:
            links = ", ".join(f'<a href="#area-{escape(a.area_id)}">{escape(a.name)}</a>' for a in names)
            parts.append(f"Also {colour}: {links}")
    return f'<p class="also">{" · ".join(parts)}</p>'


def _back_in_range(model: DashboardModel) -> str:
    """Metrics that were red or yellow last period and are green now: what improved."""
    back = [(a, m) for a in model.areas for m in a.metrics
            if m.colour == "green" and previous_colour(m) in ("red", "yellow")]
    if not back:
        return ""
    links = ", ".join(f'<a href="#{metric_anchor(m.metric_id)}">{escape(metric_name(m.metric_id))}</a> '
                      f'<span class="sub">({escape(a.name)})</span>' for a, m in back)
    return f'<p class="back"><span class="st green">{status_mark("green")} Back in range this period:</span> {links}</p>\n'


def _area_is_new(a: AreaColour) -> bool:
    """The area itself turned its colour this period, from calm: every metric at the area's colour turned
    this period and none of them merely eased from a worse colour or was already flagged before."""
    same = [m for m in a.metrics if m.colour == a.colour and m.colour in ("red", "yellow")]
    return bool(same) and all(is_recent(m) and previous_colour(m) not in ("red", "yellow") for m in same)


def _order(period: str) -> tuple[int, int]:
    """Calendar order of a period, for breaking ties towards the latest."""
    k = pkey(period)
    return ((k[1] or 0), k[2]) if k else (0, 0)


def page_week(areas: list[AreaColour]) -> str | None:
    """The latest week most weekly metrics report: every weekly sheet ends on it."""
    weeks = [m.period for a in areas for m in a.metrics
             if m.period and not m.metric_id.startswith(HEALTH_CHECK_PREFIX) and (pkey(m.period) or ("",))[0] == "W"]
    return max(set(weeks), key=lambda p: (weeks.count(p), _order(p))) if weeks else None


def _loud(a: AreaColour) -> list[MetricColour]:
    return [m for m in a.metrics if m.colour in ("red", "yellow")]


def _spoken(a: AreaColour) -> str:
    n = len(_loud(a))
    return f"{LABELS[a.colour]}, {n} flagged metric{'' if n == 1 else 's'}"


def _tile(a: AreaColour, rank: int | None, strips: dict | None = None, names: dict | None = None,
          page_week: str | None = None, defs: dict | None = None) -> str:
    period = _area_period(a)
    if page_week and (period is None or (pkey(period) or ("",))[0] == "W"):  # one set of weekly columns
        period = page_week
    rank_html = f'<span class="sr"> (address first, number {rank})</span>' if rank else ""
    loud = _loud(a)
    unset = [m for m in a.metrics if m.colour == "grey" and m.reason == NOT_CONFIGURED]
    shown = [m for m in a.metrics if m.colour != "green" and m not in unset]  # red, yellow, grey stay open
    quiet = [m for m in a.metrics if m.colour == "green"]

    def rows(ms: list[MetricColour], q: bool = False) -> str:
        return "".join(_metric_row(m, strips, names, period, q, defs) for m in ms)

    calm = ""
    if quiet:
        words = "metrics, none red or yellow" if not shown else "more metrics within normal range"
        n = len(quiet)
        seen = ""
        if not shown:  # a healthy area still shows its first few numbers without a click
            bits = [g for g in (_glance(m) for m in quiet if m.value is not None and math.isfinite(m.value)) if g][:4]
            seen = f'<span class="glance">{" · ".join(bits)}</span>' if bits else ""
        calm = (f'<details class="calm"><summary>{n} {words if n != 1 else words.replace("metrics", "metric")}'
                f'{seen}</summary>{rows(quiet, True)}</details>')
    head = "".join(f"<span>{c}</span>" for c in columns(period))
    colhead = (f'<div class="colhead" role="row"><span role="columnheader">Metric{SHEET_KEY}</span>'
               f'<span role="columnheader">Latest</span><span class="wk" role="columnheader">{head}</span>'
               f'<span role="columnheader">Status</span></div>')
    count = (f"{len(loud)} of {len(a.metrics)} flagged" if loud
             else "" if not shown else f"{len(a.metrics)} metrics")  # a folded area says its count once, below
    return (f'<section class="area {escape(a.colour)}" aria-labelledby="area-{escape(a.area_id)}">'
            f'<header><h2 id="area-{escape(a.area_id)}">{icon(a.area_id)}{escape(a.name)}{rank_html}</h2>'
            f'{_tag(a.colour)}<span class="cnt">{escape(" · ".join(x for x in (count, _latest_words(a, period)) if x))}'
            + '</span></header>'
            f'<div class="sheet{"" if shown else " calm-only"}" role="table" aria-label="{escape(a.name)} metrics">'
            + (colhead if shown else "") + rows(shown) + calm + '</div>'
            + (f'<p class="nc">Not configured: {escape(", ".join(metric_name(m.metric_id) for m in unset))}. '
               f'Set {"it" if len(unset) == 1 else "them"} up in the team config to have {"it" if len(unset) == 1 else "them"} judged.</p>'
               if unset else "") + '</section>')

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
            position = f'<span class="st {mark}">{status_mark(mark)} {word}</span>' if mark else word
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
    return ('<section class="learning" id="learning"><h2>Learning from other teams</h2>\n'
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


def _af_entry(i: int, a: AreaColour, m: MetricColour) -> str:
    health = m.metric_id.startswith(HEALTH_CHECK_PREFIX)
    reason = m.reason if health else _af_reason(m)
    when = since(m)
    return (f'<li class="{escape(a.colour)}"><span class="rk" aria-hidden="true">{i}</span>'
            f'<a class="area" href="#area-{escape(a.area_id)}">{icon(a.area_id)}{escape(a.name)}</a>'
            f'<a class="mt" href="#{metric_anchor(m.metric_id)}">{_name(m.metric_id)}</a><b class="afv">{value_html(m)}</b>'
            f'<span class="ad">{nowrap_dates(reason)}</span>'
            f'<span class="sn">{_tag(m.colour)}{(" " + escape(when)) if when else ""}</span></li>')


def render_html(model: DashboardModel, page_urls: dict[str, str] | None = None) -> str:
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
        entries = "".join(_af_entry(i, a, m) for i, a, m in model.address_first)
        address = (f'<section class="address" aria-labelledby="af-h"><h2 id="af-h">Address first</h2>'
                   f'<p class="meta">Worst first: red before yellow, then the areas with the most red and flagged '
                   f'metrics, then what turned this period.</p>'
                   f'<ol class="af" role="list">{entries}</ol>{_also_flagged(model)}</section>')
    health_note = (" " + escape(HEALTH_CHECK_AREA_NOTE)
                   if any(m.metric_id.startswith(HEALTH_CHECK_PREFIX) for a in model.areas for m in a.metrics) else "")
    urgent = {"red": 0, "yellow": 1}
    # Address-first rank, then colour; stable, so config order within each
    shown = sorted(model.areas, key=lambda a: (ranks.get(a.area_id, len(BADGES) + 1), urgent.get(a.colour, 2),
                                               -sum(m.colour == "red" for m in a.metrics), -len(_loud(a))))
    week = page_week(model.areas)
    tiles = "".join(_tile(a, ranks.get(a.area_id), model.band_strips, model.band_names, week, model.definitions)
                    for a in shown)
    words = overall_words(reds, yellows)
    title = words[:1].upper() + words[1:]
    jump = [rail_entry(href=f"#area-{a.area_id}", colour=a.colour,
                       mark=status_mark(a.colour) if _loud(a) else "",  # a 0 box carries no mark, as on every page
                       count=str(len(_loud(a))), icon_name=a.area_id, label=a.name,
                       new=_area_is_new(a), spoken=_spoken(a))
            for a in shown]
    counts = " · ".join(f"{n} {w}" for n, w in ((reds, "red"), (yellows, "yellow"),
                        (sum(a.colour == "green" for a in model.areas), "green")) if n) or "no area judged yet"
    nav = rail(team=model.team, page="Team health", verdict=_tag(colour), summary=f"Areas: {counts}", entries=jump,
               caption="Flagged metrics per area",
               extra=[("#learning", "Learning from other teams")] if learning else None,
               pages=page_list("health", page_urls),
               label="Areas", foot=f"{asof}<br>Built {stamp_html(model.built_at, model.timezone)}")
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">' +
        FONT_LINK +
        f"<title>{escape(model.team)} · Health</title>"
        f"<style>{css}</style></head><body>\n{nav}\n<main>\n"
        f"{banner}\n"
        f'<h1>{escape(title)}</h1>\n'
        f'<p class="meta">{asof} · Built {stamp_html(model.built_at, model.timezone)}</p>\n'
        f'{_back_in_range(model)}'
        f'<p class="lede">{escape(SHORT_NOTE)}</p>\n'
        f'<details class="how"><summary>How to read this page</summary>'
        f'<p>{escape(NORMAL_RANGE_NOTE)}{health_note}</p></details>\n'
        f'<p class="zkey" aria-hidden="true"><span><i class="zn"></i>within the normal range</span>'
        f'<span><i class="zw"></i>near the limit, or rated yellow</span><span><i class="zt"></i>past the limit, or rated red</span>'
        f'<span><i class="zc"></i>usual level</span></p>\n'
        f"{address}\n"
        f'<p class="expand"><button type="button" id="expand-all" hidden aria-expanded="false">'
        f'{EXPAND_WORDS[0]}</button></p>\n'
        f'{tiles}\n'
        f"{learning}"
        f"</main>{STALE_SCRIPT.replace('</script>', EXPAND_JS + '</script>')}</body></html>\n"
    )
