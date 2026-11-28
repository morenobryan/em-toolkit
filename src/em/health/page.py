"""Dashboard page and JSON model (spec §2.1, §7.6).

`build_model` gathers stored rows and runs the colour engine; `render_html` and `render_json` only
format. Nothing is computed while rendering, and only the "Built" text depends on `built_at`."""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from em.config import Catalogue, TeamConfig
from em.health.colour import (
    SPARKLINE_LEN,
    AreaColour,
    Colour,
    MetricColour,
    address_first,
    area_colour,
    metric_colour,
    overall,
)
from em.health.config import HealthConfig
from em.health.rows import latest_rows
from em.health.stale import Staleness, stale_after, staleness
from em.runlog import last_success, read_runs
from em.store.jsonl import JsonlStore

SYMBOLS: dict[str, str] = {"red": "🔴", "yellow": "🟡", "green": "🟢", "grey": "⚪"}
LABELS: dict[str, str] = {"red": "Red", "yellow": "Yellow", "green": "Green", "grey": "Grey"}
BADGES = {1: "①", 2: "②", 3: "③"}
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


def build_model(store: JsonlStore, team: TeamConfig, cfg: HealthConfig, catalogue: Catalogue,
                now: datetime, holidays: list[date], learning: dict | None = None) -> DashboardModel:
    units = {m.id: m.unit for m in catalogue.metrics}  # Ruling Q1: unknown ids get ""
    refs = [m for a in cfg.areas for m in a.metrics]
    rows = latest_rows(store, team.key, [m.id for m in refs])
    today = now.astimezone(ZoneInfo(team.timezone)).date()
    areas: list[AreaColour] = []
    for area in sorted(cfg.areas, key=lambda a: a.order):
        colours = [metric_colour(ref, rows.get(ref.id, []), today, cfg, units.get(ref.id, ""))
                   for ref in area.metrics]
        areas.append(area_colour(area, colours))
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
        learning_units=units if learning and learning.get("status") == "ok" else None)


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

CSS = """
:root{color-scheme:light dark;--bg:#f6f7f9;--fg:#1c2128;--muted:#5b6573;--card:#fff;--line:#d8dde3;
--red:#b42318;--yellow:#946200;--green:#1a7f37;--grey:#5b6573;--banner:#fff4d6}
@media (prefers-color-scheme:dark){:root{--bg:#12161b;--fg:#e6e9ed;--muted:#a0a9b5;--card:#1b2128;
--line:#323a44;--red:#ff8b82;--yellow:#e3b341;--green:#56d364;--grey:#a0a9b5;--banner:#3a3014}}
*{box-sizing:border-box}
body{margin:0;padding:16px;background:var(--bg);color:var(--fg);
font:16px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1100px;margin:0 auto}
h1{margin:0 0 4px;font-size:1.5rem}
.meta{color:var(--muted);font-size:.875rem;margin:0 0 12px}
.banner{background:var(--banner);border:1px solid var(--yellow);border-radius:8px;padding:8px 12px;margin:0 0 12px}
.overall{font-size:1.25rem;font-weight:600;margin:0 0 12px}
.ribbon{list-style:none;margin:0 0 16px;padding:0;display:flex;flex-wrap:wrap;gap:8px}
.ribbon li{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px 10px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
@media (max-width:900px){.grid{grid-template-columns:repeat(2,1fr)}}
@media (max-width:600px){.grid{grid-template-columns:1fr}}
details{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
summary{cursor:pointer;font-weight:600}
.red{color:var(--red)}.yellow{color:var(--yellow)}.green{color:var(--green)}.grey{color:var(--grey)}
ul.metrics{list-style:none;margin:8px 0 0;padding:0}
ul.metrics li{padding:6px 0;border-top:1px solid var(--line)}
.id{font-weight:600}.reason{display:block;color:var(--muted);font-size:.875rem}
.note{display:block;color:var(--muted);font-size:.8125rem;font-style:italic}
svg.spark{width:120px;height:24px;vertical-align:middle;margin-left:6px}
svg.spark polyline{fill:none;stroke:currentColor;stroke-width:1.5}
svg.spark circle{fill:currentColor}
""".strip()

# Added to the page only when the learning section is shown, so the page without it is unchanged.
LEARNING_CSS = (".learning{margin-top:16px}.learning .tw{overflow-x:auto}"
                ".learning table{border-collapse:collapse;width:100%}"
                ".learning th,.learning td{text-align:left;padding:4px 8px;border-top:1px solid var(--line)}")

LEARNING_FOOTER = "Company range = middle half of {n} teams measured the same way. Teams are not named."


# Ruling Q7: the page's one inline script (no external scripts, spec §7.6). Constant text: only the
# banner's data attributes change with the build time.
STALE_SCRIPT = (
    '<script>(function(){var b=document.getElementById("stale-check");'
    'if(!b)return;var t=Date.parse(b.dataset.staleAfter);'
    'if(!isNaN(t)&&Date.now()>=t){b.textContent="Data may be out of date: the page has not refreshed since "'
    '+b.dataset.built;b.hidden=false}})();</script>'
)


def _e(s: object) -> str:
    return html.escape(str(s))


def _stamp(dt: datetime, tz: str) -> str:
    return dt.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M %Z")


def _tag(colour: str) -> str:
    return f'<span class="{_e(colour)}">{SYMBOLS[colour]} {LABELS[colour]}</span>'


def sparkline(values: list[float | None], length: int = SPARKLINE_LEN, label: str = "periods") -> str:
    """Inline SVG: one polyline per run of consecutive values (None breaks the line), right-aligned
    on `length` slots."""
    w, h, pad = 120.0, 24.0, 3.0
    vals = values[-length:]
    offset = length - len(vals)
    known = [v for v in vals if v is not None]
    lo, hi = (min(known), max(known)) if known else (0.0, 0.0)

    def pt(i: int, v: float) -> tuple[float, float]:
        x = pad + (i + offset) * (w - 2 * pad) / (length - 1)
        y = h / 2 if hi == lo else h - pad - (v - lo) * (h - 2 * pad) / (hi - lo)
        return x, y

    runs: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    for i, v in enumerate(vals):
        if v is None:
            if cur:
                runs.append(cur)
            cur = []
        else:
            cur.append(pt(i, v))
    if cur:
        runs.append(cur)
    parts = []
    for run in runs:
        if len(run) == 1:
            parts.append(f'<circle cx="{run[0][0]:.1f}" cy="{run[0][1]:.1f}" r="2"/>')
        else:
            parts.append('<polyline points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in run) + '"/>')
    return (f'<svg class="spark" viewBox="0 0 {w:g} {h:g}" role="img" aria-label="Last {length} '
            f'{label}">' + "".join(parts) + "</svg>")


def _value(value: float, unit: str) -> str:
    """A fraction as a whole percentage ("23%"); anything else as the number and its unit."""
    if unit == "fraction":
        return f"{value * 100:.0f}%"
    return f"{value:g}{(' ' + _e(unit)) if unit else ''}"


def _metric_li(m: MetricColour) -> str:
    health = m.metric_id.startswith(HEALTH_CHECK_PREFIX)
    value = ""
    if m.value is not None and not health:
        value = f" <span>{_value(m.value, m.unit)}</span>"
    note = f'<span class="note">{_e(HEALTH_CHECK_NOTE)}</span>' if health else ""
    period = f" ({_e(m.period)})" if m.period and not health else ""
    return (f'<li><span class="id">{_e(m.metric_id)}</span>{value}{period} '
            f'{_tag(m.colour)}{sparkline(m.sparkline)}'
            f'<span class="reason">{_e(m.reason)}</span>{note}</li>')


def _tile(a: AreaColour, rank: int | None) -> str:
    badge = f" {BADGES[rank]}" if rank else ""
    items = "".join(_metric_li(m) for m in a.metrics)
    return (f'<details><summary>{_tag(a.colour)} {_e(a.name)}{badge}</summary>'
            f'<ul class="metrics">{items}</ul></details>')


def _learning_section(learning: dict, units: dict[str, str], tz: str) -> str:
    """Optional section from `em compare report` data (spec §7.4): our values, rounded company ranges,
    the biggest gaps with the top-quarter value, diverging trends and fixed template text only.
    Labels, units and number formats are the VP page's (em.compare.display). Empty when there is
    nothing to show."""
    from em.compare import display as d

    rows, n = [], 0
    for a in learning.get("areas", []):
        for m in a["metrics"]:
            if m.get("p25") is None:
                continue
            mid, u = m["metric"], units.get(m["metric"], "")
            n = max(n, m.get("n_teams") or 0)
            rows.append(f"<tr><td>{_e(d.label(mid))}</td><td>{d.fmt_value(d.ours_value(m['ours']), mid, u)}</td>"
                        f"<td>{d.fmt_range(m['p25'], m['p75'], mid, u)}</td><td>{_e(m['n_teams'])}</td>"
                        f"<td>{_e(d.POSITION_WORDS.get(m['position'], ''))}</td></tr>")
    if not rows:
        return ""
    gaps = []
    for g in learning.get("gaps", []):
        mid, u = g["metric"], units.get(g["metric"], "")
        r = g["range"]
        gaps.append(f'<li><span class="id">{_e(d.label(mid))}</span>: ours '
                    f'{d.fmt_value(d.ours_value(g["ours"]), mid, u)}; company range '
                    f'{d.fmt_range(r["p25"], r["p75"], mid, u)}; top-quarter teams: '
                    f'{d.fmt_value(g["top_quarter"], mid, u, sig=d.COMPANY_SIGNIFICANT)}'
                    f'<span class="reason">{_e(g["why"])}</span><span class="reason">{_e(g["practice"])}</span></li>')
    div = [f'<li>{_e(d.label(x["metric"]))}: ours {_e(d.TREND_WORDS[x["our_trend"]])}, company '
           f'{_e(d.TREND_WORDS[x["company_trend"]])}</li>' for x in learning.get("diverging", [])]
    meta = [f"Last {_e(learning.get('window_weeks'))} weeks"]
    if learning.get("company_data_as_of"):
        meta.append(f"Company data as of {_e(_stamp(datetime.fromisoformat(learning['company_data_as_of']), tz))}")
    if learning.get("excluded_teams"):
        meta.append(_e(d.excluded_text(learning["excluded_teams"])))
    return ('<section class="learning"><h2>Learning from other teams</h2>\n'
            f'<p class="meta">{" · ".join(meta)}</p>\n'
            '<div class="tw"><table><thead><tr><th>Metric</th><th>Ours</th><th>Company range</th><th>Teams</th>'
            f'<th>Position</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>\n'
            + (f'<h3>Biggest gaps</h3>\n<ul class="metrics">{"".join(gaps)}</ul>\n' if gaps else "")
            + '<h3>Diverging trends</h3>\n'
            + (f'<ul class="metrics">{"".join(div)}</ul>\n' if div else '<p class="meta">None in the window.</p>\n')
            + f'<p class="meta">{_e(LEARNING_FOOTER.format(n=n))}</p></section>\n')


def render_html(model: DashboardModel) -> str:
    learning = (_learning_section(model.learning, model.learning_units or {}, model.timezone)
                if model.learning else "")
    css = CSS + ("\n" + LEARNING_CSS if learning else "")
    colour, reds, yellows = model.overall
    ranks = {a.area_id: i for i, a, _ in model.address_first}
    asof = (f"Data as of {_stamp(model.data_as_of, model.timezone)}" if model.data_as_of
            else "Data as of: no successful sync yet")
    banner = ""
    if model.stale.stale:
        banner = f'<p class="banner" role="alert">Data may be out of date: {_e(model.stale.reason)}</p>'
    elif model.stale_after is not None:
        after = model.stale_after.astimezone(ZoneInfo(model.timezone)).isoformat()
        banner = (f'<p class="banner" id="stale-check" role="alert" hidden data-stale-after="{_e(after)}" '
                  f'data-built="{_e(_stamp(model.built_at, model.timezone))}"></p>')
    ribbon = ""
    if model.address_first:
        ribbon = ('<ul class="ribbon" aria-label="Address first">'
                  + "".join(f"<li>{BADGES[i]} {_e(a.name)} {_tag(a.colour)}: {_e(m.reason)}</li>"
                            for i, a, m in model.address_first) + "</ul>")
    tiles = "".join(_tile(a, ranks.get(a.area_id)) for a in model.areas)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Team health</title>"
        f"<style>{css}</style></head><body><main>\n"
        f"<h1>{_e(model.team)}</h1>\n"
        f'<p class="meta">{_e(asof)} · Built {_e(_stamp(model.built_at, model.timezone))}</p>\n'
        f"{banner}\n"
        f'<p class="overall">Overall: {_tag(colour)} · {reds} red, {yellows} yellow areas</p>\n'
        f"{ribbon}\n"
        f'<div class="grid">\n{tiles}\n</div>\n'
        f"{learning}"
        f"</main>{STALE_SCRIPT}</body></html>\n"
    )
