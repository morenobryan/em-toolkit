"""Dashboard page and JSON model (spec §2.1, §7.6).

`build_model` gathers stored rows and runs the colour engine; `render_html` and `render_json` only
format. Nothing is computed while rendering, and only the "Built" text depends on `built_at`."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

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
from em.render import CSS, FONT_LINK, STALE_SCRIPT, escape, format_value, sparkline, stamp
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

# Added to the page only when the learning section is shown, so the page without it is unchanged.
LEARNING_CSS = (".learning{margin-top:16px}.learning .tw{overflow-x:auto}"
                ".learning table{border-collapse:collapse;width:100%}"
                ".learning th,.learning td{text-align:left;padding:4px 8px;border-top:1px solid var(--line)}")

LEARNING_FOOTER = "Company range = middle half of {n} teams measured the same way. Teams are not named."


def _tag(colour: str) -> str:
    return f'<span class="{escape(colour)}">{SYMBOLS[colour]} {LABELS[colour]}</span>'


def _metric_li(m: MetricColour) -> str:
    health = m.metric_id.startswith(HEALTH_CHECK_PREFIX)
    value = ""
    if m.value is not None and not health:
        value = f" <span>{format_value(m.value, m.unit)}</span>"
    note = f'<span class="note">{escape(HEALTH_CHECK_NOTE)}</span>' if health else ""
    period = f" ({escape(m.period)})" if m.period and not health else ""
    return (f'<li><span class="id">{escape(m.metric_id)}</span>{value}{period} '
            f'{_tag(m.colour)}{sparkline(m.sparkline)}'
            f'<span class="reason">{escape(m.reason)}</span>{note}</li>')


def _tile(a: AreaColour, rank: int | None) -> str:
    badge = f" {BADGES[rank]}" if rank else ""
    items = "".join(_metric_li(m) for m in a.metrics)
    return (f'<details><summary>{_tag(a.colour)} {escape(a.name)}{badge}</summary>'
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
            rows.append(f"<tr><td>{escape(d.label(mid))}</td><td>{d.fmt_value(d.ours_value(m['ours']), mid, u)}</td>"
                        f"<td>{d.fmt_range(m['p25'], m['p75'], mid, u)}</td><td>{escape(m['n_teams'])}</td>"
                        f"<td>{escape(d.POSITION_WORDS.get(m['position'], ''))}</td></tr>")
    if not rows:
        return ""
    gaps = []
    for g in learning.get("gaps", []):
        mid, u = g["metric"], units.get(g["metric"], "")
        r = g["range"]
        gaps.append(f'<li><span class="id">{escape(d.label(mid))}</span>: ours '
                    f'{d.fmt_value(d.ours_value(g["ours"]), mid, u)}; company range '
                    f'{d.fmt_range(r["p25"], r["p75"], mid, u)}; top-quarter teams: '
                    f'{d.fmt_value(g["top_quarter"], mid, u, sig=d.COMPANY_SIGNIFICANT)}'
                    f'<span class="reason">{escape(g["why"])}</span><span class="reason">{escape(g["practice"])}</span></li>')
    div = [f'<li>{escape(d.label(x["metric"]))}: ours {escape(d.TREND_WORDS[x["our_trend"]])}, company '
           f'{escape(d.TREND_WORDS[x["company_trend"]])}</li>' for x in learning.get("diverging", [])]
    meta = [f"Last {escape(learning.get('window_weeks'))} weeks"]
    if learning.get("company_data_as_of"):
        meta.append(f"Company data as of {escape(stamp(datetime.fromisoformat(learning['company_data_as_of']), tz))}")
    if learning.get("excluded_teams"):
        meta.append(escape(d.excluded_text(learning["excluded_teams"])))
    return ('<section class="learning"><h2>Learning from other teams</h2>\n'
            f'<p class="meta">{" · ".join(meta)}</p>\n'
            '<div class="tw"><table><thead><tr><th>Metric</th><th>Ours</th><th>Company range</th><th>Teams</th>'
            f'<th>Position</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>\n'
            + (f'<h3>Biggest gaps</h3>\n<ul class="metrics">{"".join(gaps)}</ul>\n' if gaps else "")
            + '<h3>Diverging trends</h3>\n'
            + (f'<ul class="metrics">{"".join(div)}</ul>\n' if div else '<p class="meta">None in the window.</p>\n')
            + f'<p class="meta">{escape(LEARNING_FOOTER.format(n=n))}</p></section>\n')


def render_html(model: DashboardModel) -> str:
    learning = (_learning_section(model.learning, model.learning_units or {}, model.timezone)
                if model.learning else "")
    css = CSS + ("\n" + LEARNING_CSS if learning else "")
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
    ribbon = ""
    if model.address_first:
        ribbon = ('<ul class="ribbon" aria-label="Address first">'
                  + "".join(f"<li>{BADGES[i]} {escape(a.name)} {_tag(a.colour)}: {escape(m.reason)}</li>"
                            for i, a, m in model.address_first) + "</ul>")
    tiles = "".join(_tile(a, ranks.get(a.area_id)) for a in model.areas)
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
        f"{ribbon}\n"
        f'<div class="grid">\n{tiles}\n</div>\n'
        f"{learning}"
        f"</main>{STALE_SCRIPT}</body></html>\n"
    )
