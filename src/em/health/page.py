"""Dashboard page and JSON model (spec §2.1, §7.6).

`build_model` gathers stored rows and runs the colour engine; `render_html` and `render_json` only
format. Nothing is computed while rendering, and only the "Built" text depends on `built_at`."""

from __future__ import annotations

import html as html_lib
import json
import math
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
from em.stats.bands import Bands
from em.render import CSS, FONT_LINK, SPARKLINE_LEN, STALE_SCRIPT, escape, stamp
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
BADGES = {1: "①", 2: "②", 3: "③"}
RATING_WORDS = {2: "green", 1: "yellow", 0: "red"}
HEALTH_CHECK_NOTE = "team's own rating, not a measured score"
HEALTH_CHECK_PREFIX = "health_check."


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


def dora_caption(bands: tuple) -> str:
    """The visible key for a DORA strip. The bands run in ascending value order, so a lower-is-better
    metric (first band is elite) reads elite to low from the left."""
    words = ["low", "medium", "high", "elite"]
    order = words if bands[0][2] == 1 else words[::-1]
    return f"DORA 2024 bands: {' · '.join(order)} (left to right)"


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
    strips = {}
    if bands is not None:
        for a in areas:
            for m in a.metrics:
                sb = dora_strip_bands(bands, m.metric_id)
                if sb is not None:
                    strips[m.metric_id] = sb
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
        band_strips=strips or None)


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
                ".learning table{border-collapse:collapse;width:100%}"
                ".learning th,.learning td{text-align:left;padding:4px 8px;border-top:1px solid var(--line)}"
                ".learning th,.learning td{padding:var(--s3) 12px}.learning td.rng span{display:inline-block;vertical-align:middle}"
                ".learning td.rng svg.chart{display:inline-block;vertical-align:middle;width:176px;margin-right:12px;flex:none}"
                ".learning .key{margin-top:0}"
                ".learning td span.red,.learning td span.green{white-space:nowrap}"
                ".learning ul.metrics li{display:block}.learning ul.metrics li svg.strip{width:240px;margin:var(--s2) 0 var(--s3)}")

LEARNING_KEY = "Bar = company middle half · tick = top quarter · dot = ours"
LEARNING_FOOTER = "Company range = middle half of {n} teams measured the same way. Teams are not named."


DASHBOARD_CSS = """.overall{display:flex;align-items:center;gap:var(--s2);flex-wrap:wrap}
.address{margin:var(--s5) 0 var(--s6)}
.address h2{margin-top:0}
ol.af{list-style:none;margin:0;padding:0}
ol.af li{display:flex;flex-wrap:wrap;align-items:center;padding:var(--s3) 0;border-top:1px solid var(--line);color:var(--text)}
ol.af li:last-child{border-bottom:1px solid var(--line)}
ol.af .badge{font-size:1.25rem;line-height:1.2;margin-right:var(--s3)}
ol.af .area{font-weight:600;margin-right:var(--s2)}
ol.af li>span.red,ol.af li>span.yellow{font-size:.875rem}
ol.af .name{color:var(--text)}
ol.af .reason{display:block;flex:1 1 0;min-width:0;margin:0 var(--s4) 0 var(--s2);font-size:.9375rem}
ol.af svg.chart{flex:0 0 240px;width:240px}
.grid{display:grid;align-items:start;grid-template-columns:1fr;gap:var(--s6);margin-top:var(--s6)}
@media (min-width:900px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
section.area{color:var(--text);border-top:1px solid var(--line);padding-top:var(--s3);min-width:0}
section.area.red{border-top:2px solid var(--red)}
section.area.yellow{border-top:2px solid var(--amber)}
section.area h3{margin:0 0 var(--s2);display:flex;align-items:center;gap:var(--s2);flex-wrap:wrap}
section.area h3 span.red,section.area h3 span.yellow,section.area h3 span.green,section.area h3 span.grey{
font:500 .8125rem var(--font-sans);order:2}
li.metric{color:var(--text);display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:"id status" "val chart" "band band" "reason reason" "note note";
column-gap:var(--s3);row-gap:2px;align-items:center;padding:var(--s3) 0;border-top:1px solid var(--line)}
li.metric:first-child{border-top:0}
li.metric .id{grid-area:id;font-weight:500;overflow-wrap:anywhere}
li.metric>span.red,li.metric>span.yellow,li.metric>span.green,li.metric>span.grey{grid-area:status;justify-self:end;
font-size:.875rem;white-space:nowrap}
li.metric .val{grid-area:val;font-size:1.5rem;font-weight:600;line-height:1.2;min-height:1.2em}
li.metric .period{white-space:nowrap;font-size:.875rem;font-weight:400;color:var(--muted)}
li.metric svg.chart{grid-area:chart;width:240px;max-width:100%;justify-self:end}
li.metric svg.strip{grid-area:band;width:240px;max-width:100%;justify-self:start;margin-top:var(--s2)}
li.metric .reason{grid-area:reason}
li.metric .dora{grid-area:band}.dora-key{display:block;color:var(--muted);font-size:.8125rem;margin-top:var(--s1)}
li.metric .note{grid-area:note}
li.metric.green .reason{font-size:.8125rem}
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
    return f'<span class="{cls}" title="{escape(metric_id)}">{escape(metric_name(metric_id))}</span>'


def display_value(value: float, unit: str) -> str:
    """Ruling D6: 3 significant figures, integers kept whole, no "count" or "ratio" words."""
    if unit == "fraction":
        return disp.fmt_value(value, "", "fraction")
    if float(value).is_integer():
        num = str(int(value))
    else:
        num = disp.fmt_value(value, "", "")
    return num if unit in UNITS_NOT_SHOWN else f"{num} {escape(unit)}"


def _label(m: MetricColour) -> str:
    n = len(m.sparkline)
    label = f"{metric_name(m.metric_id)}: last {n} period{'' if n == 1 else 's'}"
    lo, hi = m.limits
    if lo is not None and hi is not None:
        label += f"; normal range {lo:g} to {hi:g}"
    if m.threshold is not None:
        label += f"; limit {m.threshold:g}"
    return label


def _trend(m: MetricColour) -> str:
    return trend_chart(m.sparkline, label=_label(m), status=m.colour,
                       band=m.limits if any(v is not None for v in m.limits) else None,
                       threshold=m.threshold, slots=SPARKLINE_LEN)


def _metric_li(m: MetricColour, strips: dict | None = None) -> str:
    health = m.metric_id.startswith(HEALTH_CHECK_PREFIX)
    value = period = ""
    if health:
        rating = RATING_WORDS.get(int(m.value)) if m.value is not None and math.isfinite(m.value) else None
        value = LABELS[rating] if rating else "No rating"
    elif m.value is not None:
        value = display_value(m.value, m.unit)
        if m.period:
            period = f' <span class="period">({escape(m.period)})</span>'
    note = f'<span class="note">{escape(HEALTH_CHECK_NOTE)}</span>' if health else ""
    strip = ""
    if strips and m.metric_id in strips and m.value is not None:
        text = html_lib.unescape(display_value(m.value, m.unit))
        strip = range_strip(label=f"{metric_name(m.metric_id)}: {text} against the DORA 2024 bands, low to elite",
                            ours=m.value, bands=strips[m.metric_id],
                            ours_status=m.colour if m.colour in ("red", "yellow") else None)
        strip = (f'<div class="dora">{strip}<span class="dora-key">{escape(dora_caption(strips[m.metric_id]))}'
                 f'</span></div>')
    return (f'<li class="metric {escape(m.colour)}">{_name(m.metric_id, "id")}'
            f'<span class="val">{value}{period}</span>{_tag(m.colour)}{_trend(m)}{strip}'
            f'<span class="reason">{escape(m.reason)}</span>{note}</li>')


def _tile(a: AreaColour, rank: int | None, strips: dict | None = None) -> str:
    badge = f" {BADGES[rank]}" if rank else ""
    items = "".join(_metric_li(m, strips) for m in a.metrics)
    return (f'<section class="area {escape(a.colour)}" aria-labelledby="area-{escape(a.area_id)}">'
            f'<h3 id="area-{escape(a.area_id)}">{_tag(a.colour)} {escape(a.name)}{badge}</h3>'
            f'<ul class="metrics">{items}</ul></section>')


def _learning_section(learning: dict, units: dict[str, str], tz: str) -> str:
    """Optional section from `em compare report` data (spec §7.4): our values, rounded company ranges,
    the biggest gaps with the top-quarter value, diverging trends and fixed template text only.
    Labels, units and number formats are the VP page's (em.compare.display). Empty when there is
    nothing to show."""
    from em.compare import display as d

    def plain(x: str) -> str:
        return html_lib.unescape(x)

    def strip_label(name, ours, rng, tq):
        return f"{name}: ours {plain(ours)}; company middle half {plain(rng)}; top quarter {plain(tq)}"

    rows, n = [], 0
    for a in learning.get("areas", []):
        for m in a["metrics"]:
            if m.get("p25") is None:
                continue
            mid, u = m["metric"], units.get(m["metric"], "")
            n = max(n, m.get("n_teams") or 0)
            ours = d.fmt_value(d.ours_value(m["ours"]), mid, u)
            rng = d.fmt_range(m["p25"], m["p75"], mid, u)
            tq_value = m["p25"] if m["direction"] == "lower_better" else m["p75"]
            tq = d.fmt_value(tq_value, mid, u, sig=d.COMPANY_SIGNIFICANT)
            strip = range_strip(label=strip_label(metric_name(mid), ours, rng, tq), ours=m["ours"],
                                bands=[(m["p25"], m["p75"], 3)], tick=tq_value,
                                ours_status={"worse": "red", "better": "green"}.get(m["position"]))
            word = escape(d.POSITION_WORDS.get(m["position"], ""))
            mark = {"worse": "red", "better": "green"}.get(m["position"])
            position = f'<span class="{mark}">{status_mark(mark)} {word}</span>' if mark else word
            rows.append(f'<tr><td>{escape(metric_name(mid))}</td><td>{ours}</td>'
                        f'<td class="rng">{strip}<span>{rng}</span></td><td>{escape(m["n_teams"])}</td>'
                        f'<td>{position}</td></tr>')
    if not rows:
        return ""
    gaps = []
    for g in learning.get("gaps", []):
        mid, u = g["metric"], units.get(g["metric"], "")
        r = g["range"]
        ours = d.fmt_value(d.ours_value(g["ours"]), mid, u)
        rng = d.fmt_range(r["p25"], r["p75"], mid, u)
        tq = d.fmt_value(g["top_quarter"], mid, u, sig=d.COMPANY_SIGNIFICANT)
        strip = range_strip(label=strip_label(metric_name(mid), ours, rng, tq), ours=g["ours"],
                            bands=[(r["p25"], r["p75"], 3)], tick=g["top_quarter"], ours_status="red")
        gaps.append(f'<li><span class="id">{escape(metric_name(mid))}</span>: ours {ours}; company range '
                    f'{rng}; top-quarter teams: {tq}{strip}'
                    f'<span class="reason">{escape(g["why"])}</span><span class="reason">{escape(g["practice"])}</span></li>')
    div = [f'<li>{escape(metric_name(x["metric"]))}: ours {escape(d.TREND_WORDS[x["our_trend"]])}, company '
           f'{escape(d.TREND_WORDS[x["company_trend"]])}</li>' for x in learning.get("diverging", [])]
    meta = [f"Last {escape(learning.get('window_weeks'))} weeks"]
    if learning.get("company_data_as_of"):
        meta.append(f"Company data as of {escape(stamp(datetime.fromisoformat(learning['company_data_as_of']), tz))}")
    if learning.get("excluded_teams"):
        meta.append(escape(d.excluded_text(learning["excluded_teams"])))
    return ('<section class="learning"><h2>Learning from other teams</h2>\n'
            f'<p class="meta">{" · ".join(meta)}</p>\n'
            f'<p class="meta key">{escape(LEARNING_KEY)}</p>\n'
            '<div class="tw"><table><thead><tr><th>Metric</th><th>Ours</th><th>Company range</th><th>Teams</th>'
            f'<th>Position</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>\n'
            + (f'<h3>Biggest gaps</h3>\n<ul class="metrics">{"".join(gaps)}</ul>\n' if gaps else "")
            + '<h3>Diverging trends</h3>\n'
            + (f'<ul class="metrics">{"".join(div)}</ul>\n' if div else '<p class="meta">None in the window.</p>\n')
            + f'<p class="meta">{escape(LEARNING_FOOTER.format(n=n))}</p></section>\n')


def render_html(model: DashboardModel) -> str:
    learning = (_learning_section(model.learning, model.learning_units or {}, model.timezone)
                if model.learning else "")
    css = CSS + "\n" + DASHBOARD_CSS + ("\n" + LEARNING_CSS if learning else "")
    colour, reds, yellows = model.overall
    ranks = {a.area_id: i for i, a, _ in model.address_first}
    asof = (f"Data as of {stamp(model.data_as_of, model.timezone)}" if model.data_as_of
            else "Data as of: no successful sync yet")
    banner = ""
    if model.stale.stale:
        banner = f'<p class="banner" role="alert">Data may be out of date: {escape(model.stale.reason)}</p>'
    elif model.stale_after is not None:
        after = model.stale_after.astimezone(ZoneInfo(model.timezone)).isoformat()
        banner = (f'<p class="banner" id="stale-check" role="alert" hidden data-stale-after="{escape(after)}" '
                  f'data-built="{escape(stamp(model.built_at, model.timezone))}"></p>')
    address = ""
    if model.address_first:
        entries = "".join(
            f'<li class="{escape(a.colour)}"><span class="badge">{BADGES[i]}</span> '
            f'<span class="area">{escape(a.name)}</span> {_tag(a.colour)}: '
            f'<span class="reason">{_name(m.metric_id)}: {escape(m.reason)}</span>{_trend(m)}</li>'
            for i, a, m in model.address_first)
        address = (f'<section class="address" aria-label="Address first"><h2>Address first</h2>'
                   f'<ol class="af">{entries}</ol></section>')
    tiles = "".join(_tile(a, ranks.get(a.area_id), model.band_strips) for a in model.areas)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">' +
        FONT_LINK +
        "<title>Team health</title>"
        f"<style>{css}</style></head><body><main>\n"
        f"<h1>{escape(model.team)}</h1>\n"
        f'<p class="meta">{escape(asof)} · Built {escape(stamp(model.built_at, model.timezone))}</p>\n'
        f"{banner}\n"
        f'<p class="overall">Overall: {_tag(colour)} · {reds} red, {yellows} yellow areas</p>\n'
        f"{address}\n"
        f'<div class="grid">\n{tiles}\n</div>\n'
        f"{learning}"
        f"</main>{STALE_SCRIPT}</body></html>\n"
    )
