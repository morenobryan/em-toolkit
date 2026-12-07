"""The planning page (spec §7.8): one self-contained HTML file with a client-side what-if.

`build_planning_model` runs the forecasts and reads the snapshots; `render_planning_html` and
`render_planning_json` only format. The page embeds the simulation inputs and the server results;
`whatif.js` (inlined) reruns `em.plan.sim` with the same seed when a control changes. No person
names, assignees or per-person time off: capacity appears only as person-days and source counts.
"""

from __future__ import annotations

import re

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from importlib import resources
from pathlib import Path
from zoneinfo import ZoneInfo

from em.charts import burnup_chart, forecast_bar, status_mark, trend_chart
from em.compute import SNAPSHOT_DIR, build_context
from em.config import TeamConfig
from em.dashboard_config import load_health
from em.staleness import Staleness, stale_after, staleness
from em.model import Project
from em.pipeline import data_as_of, load_config
from em.pagelinks import page_list
from em.render import round_display, CSS as CSS_BASE
from em.render import FONT_LINK, icon, rail, rail_entry
from em.render import STALE_REMEDY, STALE_SCRIPT, escape, stamp, stamp_html
from em.plan.config import load_planning
from em.plan.history import ProjectSeries
from em.plan.forecasts import BACKTEST_METRIC, ProjectForecast, capacity_weeks, forecast_json, forecast_project
from em.plan.sim import finish_percentiles, simulate_scope
from em.plan.sprint import plan_sprint, sprint_json, sprint_label
from em.plan.timeoff import active_time_off, unreadable_text
from em.plan.track import (
    PlanSnapshot,
    flags_for,
    history_of,
    judged_history,
    status,
    tracked_chance,
    tracked_series,
)
from em.runlog import last_success, read_runs
from em.store.jsonl import JsonlStore
from em.workweek import load_after_hours, load_holidays

TREND_DAYS = 28
STATUS_COLOUR = {"on_track": "green", "at_risk": "yellow", "off_track": "red"}
STATUS_TEXT = {"on_track": "on track", "at_risk": "at risk", "off_track": "off track",
               "mvp_undefined": "MVP not defined", "unknown": "unknown"}
KIND_TEXT = {"fixed_scope": "fixed scope", "fixed_date": "fixed date"}
# Plain words for em.plan.history.choose_unit's reasons (its own text stays terse for the terminal).
UNIT_AIM = 85  # the calibration goal, in percent, as history.CALIBRATION_GOAL
UNIT_REQUESTED = "set in the team config"
UNIT_NOT_ENOUGH = "not enough finished projects to compare items and points yet"
SOURCE_NAMES = {"hr": "HR"}  # calendar sources by display name
TREND_STEADY = 0.05  # a tracked chance that moved less than 5 points reads as a sentence, not a chart
CUT_WHAT = {"mvp": "Chance for the MVP items", "will": "Chance for the items above the cut",
            "drag": "Chance for the items above the cut", "top": "Chance for the items above the cut"}
GROWTH_ERROR = "Enter 0 or more; the what-if keeps the last valid value."
CHANCE_TEXT = {"fixed_scope": "Chance all scope is done by the target",
               "fixed_date": "Chance the MVP is done by the target"}
BAND_TEXT = {"will": "will make it", "coin": "uncertain", "wont": "won't make it"}
SPRINT_TEXT = {"comfortable": "comfortable", "stretch": "stretch", "over": "over-committed",
               "no_candidates": "no candidates yet", "no_history": "no history yet"}
BEYOND = "beyond 2 years"
SCOPE_NOTE = {False: "Full scope, not just the MVP: when everything is likely done",
              True: "Full scope likely lands after the target; the headline chance is for the MVP only"}
GROWTH_OPTIONS = (("learned", "from past weeks"), ("none", "none"), ("custom", "custom ×"))
FINISH_ALL_BEYOND = "Finish: beyond 2 years in every trial"
RESET_CUT = "Reset cut line"
RULES = ("Each item’s chance includes every item above it. Drag the cut line, or focus it and use the "
         "arrow keys.")
SPRINT_WORD = {"comfortable": "fits", "stretch": "tight", "over": "over"}  # the rail box: a word or a dash
LINK_NOTE = "The page address keeps these settings: copy it to share this what-if."
BACKTEST_FEW = 3  # fewer finished projects than this: the backtest says it is a rough check


@dataclass(frozen=True)
class PlanningModel:
    team: str
    built_at: datetime
    timezone: str
    data_as_of: datetime | None
    stale: Staleness
    stale_after: datetime | None
    sprint: dict
    projects: list[dict]
    backtests: list[dict] = ()  # latest plan.backtest_calibration per unit: {unit, growth, no_growth, n, projects}
    burnups: tuple[dict, ...] = ()  # aligned with `projects`; drawn on the page, never in the JSON


# --------------------------------------------------------------------------- model


def burnup(series: ProjectSeries, remaining: float) -> dict:
    """Cumulative done and scope per closed week. Scope ends at done-so-far plus what remains, and
    each earlier week is the next week's scope less the scope added in that next week."""
    n = len(series.weeks)
    done, total = [], 0.0
    for d in series.done:
        total += d
        done.append(total)
    scope = [0.0] * n
    if n:
        scope[-1] = done[-1] + remaining
        for i in range(n - 1, 0, -1):
            scope[i - 1] = max(scope[i] - series.added[i], 0.0)
    done = [max(d, 0.0) for d in done]
    scope = [max(v, 0.0) for v in scope]
    return {"weeks": list(series.weeks), "done": done, "scope": scope}


def latest_backtests(store: JsonlStore, team: str) -> list[dict]:
    """The latest stored `plan.backtest_calibration` window per unit, both segments, sorted by unit."""
    snap = store.root / SNAPSHOT_DIR
    by_unit: dict[str, dict[datetime, dict[str, dict]]] = {}
    for path in sorted(snap.glob("*.jsonl")) if snap.exists() else []:
        for obj in store.read_partition(f"{SNAPSHOT_DIR}/{path.name}").values():
            if obj.get("metric_id") != BACKTEST_METRIC or obj.get("team") != team:
                continue
            unit = (obj.get("extras") or {}).get("unit")
            seg = str(obj.get("segment") or "")
            if ":" in seg:  # "items:growth" (Ruling Q18); rows written before it carry the bare segment
                unit, seg = seg.split(":", 1)
            start = datetime.fromisoformat(str(obj["period_start"]).replace("Z", "+00:00"))
            by_unit.setdefault(unit, {}).setdefault(start, {})[seg] = obj
    out = []
    for unit in sorted(u for u in by_unit if u):
        segs = by_unit[unit][max(by_unit[unit])]
        any_row = next(iter(segs.values()))
        out.append({"unit": unit, "growth": (segs.get("growth") or {}).get("value"),
                    "no_growth": (segs.get("no_growth") or {}).get("value"), "n": int(any_row.get("n") or 0),
                    "projects": int((any_row.get("extras") or {}).get("projects") or 0)})
    return out


def mvp_prefix(issues) -> int:
    """How many issues at the top of the ranking are all MVP issues."""
    n = 0
    for i in issues:
        if not i.mvp:
            break
        n += 1
    return n


def unified_ranked(fc: ProjectForecast) -> list[dict]:
    """The ranked chances the page shows: an issue with only MVP issues above it (and itself MVP) takes
    the MVP's own by-date run (Ruling Q16: MVP scope growth), so the last of them agrees with the MVP
    chance; below the first non-MVP issue, the whole project's run. Each chance is still "this issue and
    every issue above it"; whatif.js does the same."""
    rows = [dict(r) for r in forecast_json(fc)["ranked"]]
    if fc.mvp is None or not fc.mvp.found or not fc.mvp.ranked:
        return rows
    for i in range(min(mvp_prefix(fc.issues), len(fc.mvp.ranked), len(rows))):
        _, chance, band_ = fc.mvp.ranked[i]
        rows[i]["chance"], rows[i]["band"] = chance, band_
    return rows


def mvp_finish(fc: ProjectForecast) -> dict | None:
    """P50/P85/P95 finish dates of the MVP items alone: the MVP's own scope-growth samples run through
    the same simulation, seed and week ratios `forecast_project` used for its MVP chance (no new maths)."""
    if fc.mvp is None or not fc.mvp.found or not fc.inputs:
        return None
    i = fc.inputs
    sim = simulate_scope(fc.mvp.remaining, i["done_samples"], fc.mvp.add_samples, i["ratios"], i["trials"],
                         i["seed"], i["horizon"])
    return dict(zip(("p50", "p85", "p95"),
                    ((fc.today + timedelta(weeks=w)).isoformat() if w is not None else None
                     for w in finish_percentiles(sim))))


def _page_inputs(fc: ProjectForecast, week_days: list[float], typical: float, band_high: float,
                 band_low: float, holidays: Iterable[date] = ()) -> dict:
    """The forecast's simulation inputs plus what the page needs to redo the target, days-out and
    growth changes exactly as `forecast_project` does. `holidays` (public dates, within the weeks
    shown) let the page work out a new target's partial final week (Ruling Q14)."""
    if not fc.inputs:
        return {}
    end = fc.today + timedelta(weeks=len(week_days))
    hols = sorted({d.isoformat() for d in holidays if fc.today <= d <= end})
    mvp = None
    if fc.mvp is not None and fc.mvp.found:
        mvp = {"remaining": fc.mvp.remaining, "add_samples": fc.mvp.add_samples,
               "sizes": [i.size for i in fc.issues if i.mvp], "prefix": mvp_prefix(fc.issues)}
    return {**fc.inputs, "today": fc.today.isoformat(), "week_days": week_days, "typical": typical,
            "mvp": mvp, "band_high": band_high, "band_low": band_low, "holidays": hols}


def build_planning_model(store: JsonlStore, config_dir: Path, data_dir: Path, team: TeamConfig,
                         now: datetime) -> PlanningModel:
    config_dir, data_dir = Path(config_dir), Path(data_dir)
    _, catalogue, _ = load_config(config_dir, data_dir)
    health = load_health(config_dir / "health.yaml", catalogue)
    holidays = load_holidays(config_dir, data_dir)
    cfg = load_planning(config_dir, data_dir)
    succ = last_success(store)
    ctx = build_context(store, team, catalogue, now, data_as_of(succ), holidays, load_after_hours(config_dir))
    params = catalogue.params
    time_off = active_time_off(store)
    today = now.astimezone(ZoneInfo(team.timezone)).date()

    plan = plan_sprint(ctx, store, holidays, time_off)
    sprint = {**sprint_json(plan), "inputs": plan.inputs}

    linear = {p.id: p for p in store.load(Project)}
    stored = store.load(PlanSnapshot)
    projects, burnups = [], []
    for tp in cfg.projects_for(team.key):
        fc = forecast_project(ctx, store, cfg, tp, holidays, time_off)
        series = tracked_series(ctx, linear, tp.linear_project_id, fc.unit)
        hist = judged_history(stored, fc, series, team.key, today)
        flags = flags_for(hist, series, cfg.flags, today, holidays)
        chance = tracked_chance(hist[-1])
        by_day = {s.day: tracked_chance(s) for s in history_of(stored, team.key, fc.project_id, today)}
        n_days = max(params.plan_horizon_weeks, fc.inputs.get("weeks_to_target") or 0)
        week_days, typical = capacity_weeks(ctx, today, n_days, holidays, time_off) if fc.inputs else ([], 0.0)
        burnups.append(burnup(series, fc.remaining))
        fj = forecast_json(fc)
        if fj["mvp"] is not None:
            fj["mvp"]["finish"] = mvp_finish(fc)
        projects.append({
            **fj,
            "ranked": unified_ranked(fc),
            "issues": [{"key": i.key, "title": i.title, "size": i.size, "mvp": i.mvp} for i in fc.issues],
            "tracked_chance": chance,
            "status": status(chance, flags),
            "flags": [{"kind": f.kind, "text": f.text} for f in flags],
            "trend": [by_day.get(today - timedelta(days=TREND_DAYS - 1 - i)) for i in range(TREND_DAYS)],
            "inputs": _page_inputs(fc, week_days, typical, params.plan_band_high, params.plan_band_low,
                                   holidays),
        })

    return PlanningModel(
        team=team.name, built_at=now, timezone=team.timezone, data_as_of=succ.get("linear"),
        stale=staleness(read_runs(store), now, team.timezone, health, holidays),
        stale_after=stale_after(now, team.timezone, health, holidays), sprint=sprint, projects=projects,
        backtests=latest_backtests(store, team.key), burnups=tuple(burnups))


# --------------------------------------------------------------------------- json


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def model_dict(model: PlanningModel) -> dict:
    s = model.stale
    after = model.stale_after.astimezone(ZoneInfo(model.timezone)) if model.stale_after else None
    return {
        "team": model.team, "timezone": model.timezone, "built_at": _iso(model.built_at),
        "data_as_of": _iso(model.data_as_of), "stale_after": _iso(after),
        "stale": {"stale": s.stale, "reason": s.reason, "last_success": _iso(s.last_success),
                  "missed_slots": s.missed_slots},
        "sprint": model.sprint, "projects": model.projects, "backtests": list(model.backtests),
    }


def render_planning_json(model: PlanningModel) -> str:
    return json.dumps(model_dict(model), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- html

CSS = CSS_BASE + """
.lede{color:var(--muted);max-width:58ch;margin:0 0 var(--s3)}
.lede:last-of-type{margin-bottom:var(--s7)}
section.project,section.sprint{margin:0 0 var(--s8);scroll-margin-top:var(--s5);min-width:0;color:var(--text)}
section.project>header,section.sprint>header{display:flex;align-items:center;gap:var(--s4);flex-wrap:wrap;margin:0 0 var(--s2)}
section.project h2,section.sprint h2{display:flex;align-items:center;gap:14px;margin:0;scroll-margin-top:var(--s5)}
section.project h2 svg.ic,section.sprint h2 svg.ic{width:30px;height:30px;color:var(--muted)}
section.project>header .st,section.sprint>header .st{font-size:1.125rem}
section.project>.meta,section.sprint>.meta{margin:0 0 var(--s4)}
.sheet{background:var(--surface);border:1px solid var(--line-strong);border-radius:6px;padding:var(--s6);
display:grid;grid-template-columns:minmax(0,1fr);gap:var(--s6) var(--s7);min-width:0}
@media (min-width:1100px){section.project .sheet{grid-template-columns:minmax(0,4fr) minmax(0,7fr)}}
.pj-text,.pj-charts{min-width:0}
.pj-text p,.sheet p{margin:var(--s1) 0}
.sheet p.meta{margin:var(--s1) 0 var(--s2)}
.big{font-size:3.5rem;font-weight:800;line-height:1;letter-spacing:-.02em;margin:0}
.sheet p.big{margin:0 0 var(--s2)}
.sprint .big{font-size:2.25rem;line-height:1.1}
.chance{margin:0 0 var(--s2)}
.chance .big{font-size:4.5rem}
.sheet svg.chart{margin:var(--s2) 0}
.sheet svg.fbar,.sheet svg.burnup{width:100%;max-width:640px}
.sheet svg.fbar .axis-label{paint-order:stroke;stroke:var(--surface);stroke-width:4px;stroke-linejoin:round}
.sheet svg.trend{width:100%;max-width:280px;margin-top:var(--s1)}
.sheet p.cap{font-size:.8125rem;margin:0 0 var(--s5)}
.sheet p.trend-label{margin:var(--s4) 0 0}
.scope-note{font-weight:700;margin:0 0 var(--s1)}
ul.flags{margin:var(--s3) 0 0;padding-left:var(--s5);color:var(--muted)}
details.whatif{grid-column:1/-1;margin:0;background:none;border:0;border-top:1px solid var(--line-strong);padding:var(--s4) 0 0;min-width:0}
details.whatif>summary{font-size:1.0625rem;min-height:44px;display:flex;align-items:center;gap:10px}
details.whatif>summary::before{content:"";width:8px;height:8px;border-right:2px solid currentColor;border-bottom:2px solid currentColor;
transform:rotate(-45deg);transition:transform .15s ease-out;flex:none}
details.whatif[open]>summary::before{transform:rotate(45deg)}
details.whatif{accent-color:var(--shell)}
@media (prefers-color-scheme:dark){details.whatif{accent-color:#c9a3c4}}
@media (prefers-reduced-motion:reduce){details.whatif>summary::before{transition:none}}
.controls{display:flex;flex-wrap:wrap;gap:var(--s2) var(--s4);align-items:center;margin:var(--s2) 0;font-size:.9375rem}
.controls button,button[data-reset],.controls select,.controls input[type=date],.controls input[type=number]{
font:inherit;color:var(--text);background:var(--surface);border:1px solid var(--line-strong);border-radius:4px;
padding:0 var(--s2);min-height:36px}
.controls button,button[data-reset]{min-width:36px;font-weight:700;cursor:pointer}
.controls button:hover,button[data-reset]:hover{border-color:var(--text)}
.controls label{display:inline-flex;align-items:center;gap:var(--s1);min-height:36px}
@media (max-width:600px){.sheet{padding:var(--s4)}.chance .big{font-size:3.5rem}
.controls button,button[data-reset],.controls label,.controls select,.controls input[type=date],
.controls input[type=number]{min-height:44px}.controls button,button[data-reset]{min-width:44px}
.sheet svg.fbar .axis-label{font-size:20px}.sheet svg.burnup .axis-label{font-size:17px}
.sheet svg.burnup .end-label{font-size:19px}
ol.ranked li.item{display:grid;grid-template-columns:minmax(0,1fr) auto;column-gap:var(--s3);align-items:start}
ol.ranked li.item .row-main{grid-row:1/3}
ol.ranked li.item .pc{grid-column:2;grid-row:1;text-align:right;margin:0}
ol.ranked li.item .band{grid-column:2;grid-row:2;text-align:right;margin:0}}
.err{display:block;color:var(--red);font-size:.8125rem}.err[hidden]{display:none}
p.what{margin-top:0}
.wi{font-size:.75rem;font-weight:700;color:var(--muted);border:1px dashed var(--muted);border-radius:4px;
padding:0 4px;margin-left:4px}
.wi[hidden]{display:none}
[data-view=scope] .out-date,[data-view=date] .out-scope{display:none}
svg.hist{width:100%;max-width:480px;height:80px;display:block;margin-top:8px}
svg.hist .bar{fill:var(--range-3)}svg.hist .beyond{fill:var(--range-2);stroke:var(--range-edge);stroke-width:1}
svg.hist .target{stroke:var(--text);stroke-width:2}
.axis{display:block;color:var(--muted);font-size:.75rem}
ol.ranked{list-style:none;margin:8px 0 0;padding:0}
ol.ranked li{padding:6px 8px;border-top:1px solid var(--line)}ol.ranked li.sel{font-weight:700}
ol.ranked .mk svg{display:none;width:11px;height:11px;margin-right:8px;vertical-align:-1px}
ol.ranked li.will .mk .green,ol.ranked li.coin .mk .yellow,ol.ranked li.wont .mk .red{display:inline}
ol.ranked .mk .green{color:var(--green)}ol.ranked .mk .yellow{color:var(--amber)}ol.ranked .mk .red{color:var(--red)}
ol.ranked .key{font-family:ui-monospace,monospace;font-size:.8125rem}
ol.ranked .pc,ol.ranked .band{color:var(--muted);font-size:.8125rem;margin-left:6px}
.mvp{font-size:.75rem;border:1px solid var(--muted);border-radius:4px;padding:0 4px;margin-left:4px}
.chart .finish.full{fill:var(--range-1);stroke-dasharray:3 2}
.chart .finish-tick.full{stroke-width:2}
.sheet svg.burnup{overflow:visible}
details.how{background:none;border:0;padding:0;margin:var(--s1) 0}
details.how>summary{font-size:.8125rem;color:var(--muted);min-height:32px;display:flex;align-items:center}
.iso{font-size:.875rem;color:var(--muted)}
ol.ranked li.item .pc{font-variant-numeric:tabular-nums}
ol.ranked li.cut{padding:0}
ol.ranked .cut-handle{display:block;padding:6px 8px}
.rail ol li.sep{margin-top:var(--s3);padding-top:var(--s3);border-top:1px solid var(--shell-line)}
p.cut-moved{margin:var(--s2) 0}p.cut-moved[hidden]{display:none}
.key{font-weight:600}
li.cut{border:2px dashed var(--text)!important}
.cut-handle{cursor:ns-resize;touch-action:none;text-align:center;font-size:.8125rem;user-select:none}
""".rstrip()

_STALE_JS = STALE_SCRIPT.removeprefix("<script>").removesuffix("</script>")


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x:.0%}"


def _num(x: float) -> str:
    return f"{x:g}"


def _whatif_js() -> str:
    return resources.files("em.plan").joinpath("whatif.js").read_text(encoding="utf-8")


def _data_block(model: PlanningModel) -> str:
    raw = json.dumps({"sprint": model.sprint, "projects": model.projects}, sort_keys=True, ensure_ascii=False)
    safe = raw.replace("</", "<\\/").replace("<!--", "<\\u0021--")
    return f'<script type="application/json" id="plan-data">{safe}</script>'


def _banner(model: PlanningModel) -> str:
    if model.stale.stale:
        return (f'<p class="banner" role="status">Data may be out of date: {escape(model.stale.reason)}. '
                f'{STALE_REMEDY}</p>')
    if model.stale_after is not None:
        after = model.stale_after.astimezone(ZoneInfo(model.timezone)).isoformat()
        return (f'<p class="banner" id="stale-check" role="status" hidden data-stale-after="{escape(after)}" '
                f'data-built="{escape(stamp(model.built_at, model.timezone))}"></p>')
    return ""


def _out_days(label: str) -> str:
    return (f'<span>{escape(label)} <button type="button" data-out="-1" aria-label="One fewer day out">−</button> '
            f'<b data-o="out" aria-live="polite">0</b> <button type="button" data-out="1" aria-label="One more day out">+</button>'
            f'</span>')


def _counts(projects: list[dict]) -> dict[str, int]:
    return {k: sum(1 for p in projects if p["status"] == k) for k in ("off_track", "at_risk", "on_track")}


def _summary(projects: list[dict]) -> str:
    """The rail's summary sentence: projects by status, worst first."""
    if not projects:
        return "No tracked projects"
    counts = _counts(projects)
    parts = [f"{n} {STATUS_TEXT[k]}" for k, n in counts.items() if n]
    rest = len(projects) - sum(counts.values())
    if rest:
        parts.append(f"{rest} without a forecast")
    noun = "project" if len(projects) == 1 else "projects"
    return f'{len(projects)} {noun} · {" · ".join(parts)}'


def _headline(projects: list[dict]) -> str:
    """The page's verdict sentence, the worst news first."""
    if not projects:
        return "No tracked projects"
    c = _counts(projects)
    noun = lambda n: "project" if n == 1 else "projects"
    if c["off_track"] or c["at_risk"]:
        out = []
        if c["off_track"]:
            out.append(f'{c["off_track"]} {noun(c["off_track"])} off track')
        if c["at_risk"]:
            out.append(f'{c["at_risk"]} at risk' if out else f'{c["at_risk"]} {noun(c["at_risk"])} at risk')
        return ", ".join(out)
    rest = len(projects) - c["on_track"]
    if not rest:
        return "All projects on track" if len(projects) > 1 else "1 project on track"
    return f'{c["on_track"]} on track, {rest} without a forecast' if c["on_track"] else f"{rest} without a forecast"


def _worst(projects: list[dict]) -> str:
    """The worst project status as a colour: red, yellow, grey (no forecast), green."""
    c = _counts(projects)
    if not projects:
        return "grey"
    if c["off_track"]:
        return "red"
    if c["at_risk"]:
        return "yellow"
    return "green" if c["on_track"] == len(projects) else "grey"


def _tag(colour: str, word: str) -> str:
    return f'<span class="st {colour}">{status_mark(colour)} {escape(word)}</span>'


SPRINT_COLOUR = {"comfortable": "green", "stretch": "yellow", "over": "red"}


def _sprint_card(s: dict, projects: list[dict] = ()) -> str:
    cap = s["capacity"]
    label = sprint_label(s["cycle_number"], s["weeks"], s.get("days_left"))
    if cap["no_data"]:
        off = "no time-off data"
    else:
        n_out = cap["people_out"]
        srcs = ", ".join(f"{SOURCE_NAMES.get(k, k)} calendar" for k in cap["sources"])
        off = (f"time off: {n_out} {'person' if n_out == 1 else 'people'} out (from the {srcs})" if srcs
               else "time off: none in range")
    if s.get("calendars_not_read"):
        off += f" · {unreadable_text(s['calendars_not_read'])}"
    unit = s["unit"]
    action = ""
    if s["low"] is None or s["high"] is None:  # Ruling S10: no history to simulate from
        big = '<p class="big">No history yet</p>'
        rng = "no history yet"
        meta = '<p class="meta">Nothing done yet to forecast from; the range appears after the first done week.</p>'
    else:
        lo, hi = round_display(s["low"], unit), round_display(s["high"], unit)
        rng = f'{round_display(s["low"], unit)} to {round_display(s["high"], unit)}'
        meta = f'<p class="meta">85% likely to finish {lo}, 50% likely to finish {hi}</p>'
        if s["status"] == "no_candidates":  # nothing to commit to yet: say what fits and what to do
            big = f'<p class="big">Room for {lo} to {hi} {escape(unit)}</p>'
            action = (f'<p>Nothing is in cycle {escape(s["cycle_number"])} yet: add issues to it '
                      'to see whether they fit.</p>')
        else:
            big = f'<p class="big">Commit {lo} to {hi} {escape(unit)}</p>'
    n_c = len(s["candidates"])
    issues = f"{n_c} issue{'' if n_c == 1 else 's'}"
    pulled = issues if unit == "items" else f'{_num(s["pulled_in"])} {escape(unit)} ({issues})'
    cands = "".join(f'<li><span class="key">{escape(c["key"])}</span> {escape(c["title"])} ({_num(c["size"])}{"" if unit == "items" else " " + escape(unit)})</li>'
                    for c in s["candidates"])
    return (
        '<section class="sprint" id="sprint" aria-labelledby="sprint-h">'
        f'<header><h2 id="sprint-h">{icon("sprint")}Next sprint</h2>'
        f'{_tag(SPRINT_COLOUR.get(s["status"], "grey"), SPRINT_TEXT[s["status"]])}</header>'
        f'<p class="meta"><span class="nowrap">{escape(s["start"])}</span> to '
        f'<span class="nowrap">{escape(s["end"])}</span> ({escape(label)})</p>'
        '<div class="sheet">'
        f'<div>{big}{action}{meta}'
        f'{sprint_unit_line(s, projects)}'
        + ("" if s["status"] == "no_candidates" and s["low"] is not None else  # said in the line above
           f'<p>Pulled in: {pulled} · <b>{escape(SPRINT_TEXT[s["status"]])}</b></p>') +
        f'<p class="meta">Capacity: {_num(cap["person_days"])} person-days · {escape(off)}</p></div>'
        '<details class="whatif" id="wi-sprint"><summary>Sprint what-if</summary>'
        f'<div class="controls">{_out_days("Person-days out")}'
        '<button type="button" data-reset-all>Reset what-if</button></div>'
        f'<p aria-live="polite" aria-atomic="true"><span data-o="verb">{sprint_verb(s["status"])}</span> <b data-o="range">{escape(rng)}</b> {escape(unit)} · '
        f'<b data-o="status">{escape(SPRINT_TEXT[s["status"]])}</b> <span class="wi" hidden>what-if</span></p>'
        f'<ol class="ranked">{cands}</ol><p class="meta">{LINK_NOTE}</p></details>'
        '</div></section>'
    )


def sprint_verb(status: str) -> str:
    return "Room for" if status == "no_candidates" else "Commit"


def unit_sentence(unit: str, reason: str, lead: str = "Counted in") -> str:
    """Why the page counts in items or points, from em.plan.history.choose_unit's terse reason."""
    reason = (reason or "").removeprefix(f"{unit}: ")  # the reason repeats the unit; say it once
    head = f"{lead} {unit}"
    if reason == "requested":
        return f"{head} ({UNIT_REQUESTED})"
    if reason.startswith("not enough backtests"):
        return f"{head}: {UNIT_NOT_ENOUGH}"
    m = re.fullmatch(r"(points not better calibrated|better calibrated) \((\d+)% vs (\d+)%\)", reason)
    if m:  # history's terse "(points vs items)": how often the 85% forecasts came true, per unit
        pts, items = int(m.group(2)), int(m.group(3))
        came = f"forecasts in {{}} came true {{}}% of the time"
        past = f"on past projects, {came.format('items', items)} and in story points {pts}%" if unit == "items" \
            else f"on past projects, {came.format('story points', pts)} and in items {items}%"
        if m.group(1) == "better calibrated":
            return f"{head}: {past}; points sat closer to the {UNIT_AIM}% aim"
        gap = abs(pts - UNIT_AIM) - abs(items - UNIT_AIM)
        close = (f"items sat closer to the {UNIT_AIM}% aim" if gap > 0
                 else f"both sat equally close to the {UNIT_AIM}% aim" if gap == 0
                 else f"points sat only slightly closer to the {UNIT_AIM}% aim, not enough to switch")
        return f"{head}: {past}; {close}"
    return f"{head}: {reason}" if reason else head


def unit_short(unit: str, reason: str, lead: str = "Counted in") -> str:
    """The one-line version of unit_sentence: the unit and a few words on how reliable it is here."""
    reason = (reason or "").removeprefix(f"{unit}: ")
    head = f"{lead} {unit}"
    if reason == "requested":
        return f"{head} ({UNIT_REQUESTED})"
    if reason.startswith("not enough backtests"):
        return f"{head} (not enough history to compare it with the other unit)"
    m = re.fullmatch(r"(points not better calibrated|better calibrated) \((\d+)% vs (\d+)%\)", reason)
    if m:
        pts, items = int(m.group(2)), int(m.group(3))
        other = "items" if unit == "points" else "points"
        if m.group(1) == "better calibrated":
            how = f"more reliable than {other} here"
        else:
            gap = abs(pts - UNIT_AIM) - abs(items - UNIT_AIM)
            how = (f"more reliable than {other} here" if gap > 0 else f"as reliable as {other} here" if gap == 0
                   else f"nearly as reliable as {other} here")
        return f"{head} ({how})"
    return unit_sentence(unit, reason, lead)


def sprint_unit_line(s: dict, projects: list[dict]) -> str:
    """The sprint's unit and why. The sprint always picks its own unit from the backtests, while a project
    follows its own tracked `unit` setting, so the two can differ; when they do, say so. One short line, with
    the full comparison in a details element under it when there is more to say."""
    short = unit_short(s["unit"], s["unit_reason"], "Counted in")
    full = unit_sentence(s["unit"], s["unit_reason"], "The sprint is counted in")
    other = sorted({p["unit"] for p in projects if p["inputs"] and p["unit"] != s["unit"]})
    tail = ""
    for u in other:
        why = [p["unit_reason"] for p in projects if p["inputs"] and p["unit"] == u]
        by = f", as {UNIT_REQUESTED}" if all(w.removeprefix(f"{u}: ") == "requested" for w in why) else ""
        tail += f". Projects use {u}{by}" if len(other) == 1 else f". Some projects use {u}{by}"
    out = f'<p class="meta">{escape(short + tail)}</p>'
    if full + tail != short + tail and (full != short):
        out += (f'<details class="how"><summary>How the unit was chosen</summary>'
                f'<p class="meta">{escape(full + tail)}</p></details>')
    return out


def _note_text(note: str, open_items: int) -> str:
    """The plan's own notes, as said on the page. "estimate coverage N%" is hidden at 100% and below that says
    what the forecast does: an item with no estimate is counted at the team's median points (forecasts.size)."""
    m = re.fullmatch(r"estimate coverage (\d+)%", note)
    if not m:
        return note
    pct = int(m.group(1))
    if pct >= 100 or not open_items:
        return ""
    missing = open_items - round(pct / 100 * open_items)
    return (f"{missing} of {open_items} items have no estimate; "
            "the forecast counts them at the median size")


def _unit_line(d: dict) -> str:
    return f'<p class="meta">{escape(unit_sentence(d["unit"], d["unit_reason"]))}</p>'


def _backtest_lines(backtests: list[dict]) -> str:
    """The planning backtest: how often the P85 finish held on completed projects, per unit."""
    shown = [b for b in backtests if b["n"] > 0]
    if not shown:
        return '<p class="lede">Planning backtest: no completed projects to check yet.</p>'
    def held(b: dict) -> str:
        if b["growth"] == b["no_growth"]:
            return f'{"every time" if b["growth"] == 1 else _pct(b["growth"]) + " of the time"}, with or without modelled scope growth'
        return f'{_pct(b["growth"])} of the time with scope growth modelled, {_pct(b["no_growth"])} without'

    def caution(b: dict) -> str:
        return " Few finished projects so far: treat this as a rough check." if b["projects"] < BACKTEST_FEW else ""

    return "".join(
        f'<p class="lede">How well this forecast has done before ({escape(b["unit"])}): checked at '
        f'{b["n"]} moments across {b["projects"]} finished project{"" if b["projects"] == 1 else "s"}, the '
        f'“almost certainly by” date held {held(b)}.{caution(b)}</p>' for b in shown)


def _day(iso: str | None) -> date | None:
    return date.fromisoformat(iso) if iso else None


def _trend(p: dict) -> str:
    points = [v for v in p["trend"] if v is not None]  # the chance is judged weekly: one point per judgement
    return trend_chart(points, label=f"{p['name'] or p['project_id']}: tracked chance over the last 28 days",
                       status=STATUS_COLOUR.get(p["status"], "grey"), domain=(0.0, 1.0), slots=max(len(points), 2),
                       rules=True, height=56)


def _trend_block(p: dict) -> str:
    """The 4-week tracked chance: a sentence when it barely moved, else the chart."""
    vals = [v for v in p["trend"] if v is not None]
    if not vals:
        return ""
    lo, hi = min(vals), max(vals)
    if hi - lo < TREND_STEADY:
        return f'<p class="meta trend-label">Steady at {_pct(vals[-1])} over the last 4 weeks</p>'
    return (f'<p class="meta trend-label">4 weeks: {_pct(vals[0])} to {_pct(vals[-1])}</p>' + _trend(p))


def flag_text(f: dict) -> str:
    """A flag in page words: the low-chance flag names the bar, since the chance is the headline above it."""
    m = re.fullmatch(r"Chance \S+ is below (\S+)", f["text"]) if f.get("kind") == "low_chance" else None
    return f"Below the {m.group(1)} chance needed to count as on track" if m else f["text"]


def _spoken_finish(fin: dict) -> str:
    """The finish percentiles as a screen reader hears them: "50% by 2027-03-01, 85% not within 2 years"."""
    p50, p85 = fin["p50"], fin["p85"]
    if p50 is None and p85 is None:
        return "no finish within 2 years in 50% or 85% of trials"
    return ", ".join(f"{q}% by {d}" if d else f"{q}% not within 2 years" for q, d in ((50, p50), (85, p85)))


def finish_words(iso: str | None) -> str:
    return f"by {iso}" if iso else BEYOND


def _project_section(i: int, p: dict, b: dict) -> str:
    name = escape(p["name"] or p["project_id"])
    label_name = p["name"] or p["project_id"]
    colour = STATUS_COLOUR.get(p["status"], "grey")
    text = [
        f'<p class="chance"><span class="big">{_pct(p["tracked_chance"])}</span></p>',
        f'<p class="meta what">{escape(CHANCE_TEXT[p["kind"]])}</p>' if p["kind"] in CHANCE_TEXT else "",
    ]
    text.append(_trend_block(p))
    if p["flags"]:
        text.append('<ul class="flags">' + "".join(f'<li>{escape(flag_text(f))}</li>' for f in p["flags"]) + "</ul>")
    charts = []
    if p["inputs"]:
        fin = p["finish"]
        mvp = p["mvp"] if p["kind"] == "fixed_date" else None
        mfin = (mvp or {}).get("finish") if mvp and mvp.get("found") else None
        if mfin:
            # Fixed date: the headline is the MVP chance, so the MVP finish is the main range and the whole
            # scope a lighter one under it. The words say the same for anyone not reading the bar.
            full = BEYOND if fin["p50"] is None else f'likely {fin["p50"]}'
            charts.append(f'<p class="scope-note">MVP: {_pct(p["tracked_chance"])} by the target · full scope: '
                          f'{escape(full)}</p>')
            charts.append(forecast_bar(
                label=f"{label_name}: MVP finish {_spoken_finish(mfin)}; "
                      f"full scope {_spoken_finish(fin)}; target {p['target'] or 'none'}",
                today=date.fromisoformat(p["today"]), target=_day(p["target"]), p50=_day(mfin["p50"]),
                p85=_day(mfin["p85"]), name="MVP", full=(_day(fin["p50"]), _day(fin["p85"]))))
        else:
            # No MVP finish to draw (no MVP milestone): the bar is the all-scope forecast, said so and
            # never drawn "late" for a fixed-date project.
            all_scope = p["kind"] == "fixed_date"
            if all_scope:
                late = fin["p50"] is None or (p["target"] is not None and fin["p50"] > p["target"])
                charts.append(f'<p class="scope-note">{escape(SCOPE_NOTE[late])}</p>')
            charts.append(forecast_bar(
                label=f"{label_name}{': all scope' if all_scope else ''}: finish {_spoken_finish(fin)}; "
                      f"target {p['target'] or 'none'}",
                today=date.fromisoformat(p["today"]), target=_day(p["target"]), p50=_day(fin["p50"]),
                p85=_day(fin["p85"]), mark_late=not all_scope))
    if b["weeks"]:
        n = len(b["weeks"])
        charts.append(burnup_chart(
            label=f"{label_name}: burn-up over {n} closed weeks since {b['weeks'][0]}, {b['done'][-1]:g} of "
                  f"{b['scope'][-1]:g} {p['unit']} done; scope {b['scope'][0]:g} to {b['scope'][-1]:g}",
            weeks=b["weeks"], done=b["done"], scope=b["scope"], unit=p["unit"]))
        charts.append(f'<p class="meta cap">Counted in {escape(p["unit"])}. Scope reconstructed from work remaining '
                      f'now and scope added each week · last {n} closed weeks</p>')
    return (f'<section class="project {colour}" aria-labelledby="pj-{i}">'
            f'<header><h2 id="pj-{i}">{icon("project")}{name}</h2>{_tag(colour, STATUS_TEXT[p["status"]])}</header>'
            f'<p class="meta">{escape(KIND_TEXT.get(p["kind"], p["kind"]))} · Target {escape(p["target"] or "—")}</p>'
            f'<div class="sheet"><div class="pj-text">{"".join(text)}</div>'
            f'<div class="pj-charts">{"".join(charts)}</div>{_whatif(i, p)}</div></section>')


def _projects(projects: list[dict], burnups: tuple[dict, ...]) -> str:
    if not projects:
        return '<p class="lede">No tracked projects. Track one with <code>em plan track</code>.</p>'
    return "".join(_project_section(i, p, b) for i, (p, b) in enumerate(zip(projects, burnups)))


def _default_cut(p: dict) -> tuple[str, int, float | None]:
    """(mode, n, chance): the MVP milestone's issues when there is one, else the top issues that
    will make it. The chances are the server's."""
    issues = p["issues"]
    mvp_idx = [i for i, it in enumerate(issues) if it["mvp"]]
    if p["mvp"] is not None and p["mvp"]["found"] and mvp_idx:
        return "mvp", mvp_idx[-1] + 1, p["mvp"]["chance"]
    n = sum(1 for r in p["ranked"] if r["band"] == "will")
    return "will", n, (p["ranked"][n - 1]["chance"] if n else (1.0 if p["ranked"] else None))


def iso_echo(target: str | None) -> str:
    """The chosen date as year-month-day beside the locale-formatted date input; whatif.js does the same."""
    return f"ISO {target}" if target else "no date"


def cut_text(label: str, chance: float | None) -> str:
    """The cut line's spoken value; whatif.js builds the same text when the cut moves."""
    return f"{label}, chance {_pct(chance)}"


# One drawn mark per band; CSS shows the one matching the row's band class, so whatif.js only swaps the class.
BAND_MARKS = ('<span class="mk" aria-hidden="true">' + status_mark("green").replace('class="mark"', 'class="mark green"')
              + status_mark("yellow").replace('class="mark"', 'class="mark yellow"')
              + status_mark("red").replace('class="mark"', 'class="mark red"') + "</span>")


def band_key(p: dict) -> str:
    """The three band words and their ranges, in plain words, from the thresholds the page uses."""
    hi, lo = p["inputs"].get("band_high", 0.85), p["inputs"].get("band_low", 0.40)
    return (f"Will make it: {hi:.0%} or more · uncertain: {lo:.0%} to {hi:.0%} · "
            f"won’t make it: under {lo:.0%}")


def _ranked(p: dict) -> str:
    ranked = p["ranked"]
    mode, n, chance = _default_cut(p)
    lis = []
    for i, it in enumerate(p["issues"]):
        c, b = (ranked[i]["chance"], ranked[i]["band"]) if ranked else (None, "")
        sel = it["mvp"] if mode == "mvp" else i < n
        mvp = '<span class="mvp">MVP</span>' if it["mvp"] else ""
        lis.append(f'<li class="item {b}{" sel" if sel else ""}"{" data-mvp" if it["mvp"] else ""}>'
                   f'<span class="row-main">{BAND_MARKS}<span class="key">{escape(it["key"])}</span> '
                   f'<span class="ttl">{escape(it["title"])}</span>{mvp}</span>'
                   f'<span class="pc">{_pct(c)}</span><span class="band">{escape(BAND_TEXT.get(b, ""))}</span></li>')
    label = "MVP milestone" if mode == "mvp" else f"will make it (top {n})"
    # The li is a plain list item; the slider is its child, so the list keeps only list items.
    cut = (f'<li class="cut" role="presentation"><div class="cut-handle" role="slider" tabindex="0" '
           f'aria-label="Cut line" aria-orientation="vertical" aria-valuemin="0" '
           f'aria-valuemax="{len(lis)}" aria-valuenow="{n}" aria-valuetext="{escape(cut_text(label, chance))}" '
           f'data-mode="{mode}">'
           f'⇅ <span class="cut-label">{escape(label)}</span></div></li>')
    lis.insert(n, cut)
    note = "" if ranked else '<p class="meta">Set a target date to see each issue’s chance.</p>'
    return (f'<p><span aria-live="polite" aria-atomic="true"><span data-o="cut-what">{CUT_WHAT[mode]}</span>: <b data-o="cut">{_pct(chance)}</b> '
            f'<span class="wi wi-cut" hidden>what-if</span></span> '
            f'<button type="button" data-reset>{RESET_CUT}</button></p>'
            f'{note}<p class="meta key">{escape(band_key(p))}</p>'
            f'<p class="meta">{RULES}</p>'
            '<details class="how"><summary>How this is worked out</summary>'
            '<p class="meta">Items with only MVP items above them use the MVP’s own scope growth, like the MVP '
            'chance; items below the first non-MVP item use the whole project’s. Home and End move the cut line '
            f'to the top and the bottom.</p></details>'
            f'<ol class="ranked">{"".join(lis)}</ol>')


def _whatif(i: int, p: dict) -> str:
    view = "date" if p["kind"] == "fixed_date" else "scope"
    head = (f'<details class="whatif" id="wi-{i}" data-project="{i}" data-view="{view}">'
            f'<summary>What-if: {escape(p["name"] or p["project_id"])}</summary>')
    if not p["inputs"]:
        notes = "; ".join(p["notes"]) or "No forecast"
        return head + f'<p class="meta">{escape(notes)}</p></details>'
    radios = "".join(
        f'<label><input type="radio" name="view-{i}" value="{v}"{" checked" if v == view else ""}> {t}</label>'
        for v, t in (("scope", "Fixed scope"), ("date", "Fixed date")))
    controls = (
        f'<div class="controls"><span role="radiogroup" aria-label="View">{radios}</span>'
        f'<label>Target date <input type="date" value="{escape(p["target"] or "")}"></label>'
        f'<output class="iso" data-o="target-iso" aria-label="Target date as year-month-day">{escape(iso_echo(p["target"]))}</output>'
        f'{_out_days("Person-days out")}'
        '<label>Scope growth <select>'
        + "".join(f'<option value="{v}">{t}</option>' for v, t in GROWTH_OPTIONS) + '</select></label>'
        '<input type="number" min="0" step="0.1" value="1" aria-label="Growth multiplier" '
        f'aria-describedby="growth-err-{i}" hidden>'
        f'<span class="err" id="growth-err-{i}" role="alert" hidden>{escape(GROWTH_ERROR)}</span>'
        '<button type="button" data-reset-all>Reset what-if</button></div>')
    finish = dict(p["finish"])
    all_beyond = all(v is None for v in finish.values())
    wi = '<span class="wi wi-scope" hidden>what-if</span>'
    scope = (
        '<div class="out-scope">'
        f'<p aria-live="polite" aria-atomic="true">Chance by <span data-o="target">{escape(p["target"] or "no target date")}</span>: '
        f'<b data-o="chance">{_pct(p["chance"])}</b>{wi}</p>'
        f'<p aria-live="polite" aria-atomic="true"><span data-o="finish-all"{"" if all_beyond else " hidden"}>'
        f'{FINISH_ALL_BEYOND}</span><span data-o="finish-parts"{" hidden" if all_beyond else ""}>Finish: '
        f'50% <span data-o="p50">{escape(finish_words(finish["p50"]))}</span> · '
        f'85% <span data-o="p85">{escape(finish_words(finish["p85"]))}</span> · '
        f'95% <span data-o="p95">{escape(finish_words(finish["p95"]))}</span></span>{wi}</p>'
        '<div data-o="hist"><span class="axis">Drawing the finish weeks…</span></div>'
        + ('<p class="cut-moved" data-o="cut-moved" aria-live="polite" hidden>'
           '<span data-o="cut-moved-text"></span> '
           f'<button type="button" data-reset>{RESET_CUT}</button></p>' if p["issues"] else "")
        + '</div>')
    date_view = f'<div class="out-date">{_ranked(p)}</div>'
    notes = "".join(f'<p class="note">{escape(n)}</p>' for n in map(lambda n: _note_text(n, len(p["issues"])), p["notes"]) if n)
    return head + controls + scope + date_view + _unit_line(p) + notes + f'<p class="meta">{LINK_NOTE}</p></details>'


def _body(model: PlanningModel) -> str:
    """Sprint and projects, the projects first when any of them is off track or at risk."""
    sprint = f"{_sprint_card(model.sprint, model.projects)}\n"
    projects = f"{_projects(model.projects, model.burnups)}\n"
    urgent = any(p["status"] in ("off_track", "at_risk") for p in model.projects)
    return projects + sprint if urgent else sprint + projects


def _spoken(p: dict) -> str:
    """The rail score box for a screen reader: the status word and the chance it stands for."""
    word = STATUS_TEXT.get(p["status"], "unknown").capitalize()
    c = p["tracked_chance"]
    return f"{word}, {_pct(c)} chance by the target" if c is not None else f"{word}, no chance yet"


def _rail(model: PlanningModel, asof: str, page_urls: dict[str, str] | None = None) -> str:
    entries = []
    for i, p in enumerate(model.projects):
        colour = STATUS_COLOUR.get(p["status"], "grey")
        entries.append(rail_entry(
            href=f"#pj-{i}", colour=colour, mark=status_mark(colour), count=_pct(p["tracked_chance"]),
            icon_name="project", label=p["name"] or p["project_id"],
            sub=f'{KIND_TEXT.get(p["kind"], p["kind"])} · target {p["target"] or "none"}',
            spoken=_spoken(p)))
    s = model.sprint
    sc = SPRINT_COLOUR.get(s["status"], "grey")
    sprint = rail_entry(href="#sprint", colour=sc, mark=status_mark(sc), count=SPRINT_WORD.get(s["status"], "–"),
                        icon_name="sprint", label="Next sprint",
                        sub=f'{SPRINT_TEXT[s["status"]]} · cycle {s["cycle_number"]}',
                        spoken=f'{SPRINT_TEXT[s["status"]].capitalize()}, cycle {s["cycle_number"]}')
    # Projects first, the sprint last behind a rule, so the caption ("Chance by target ...") always sits over
    # projects, whatever order the page body takes.
    entries = entries + [sprint.replace("<li>", '<li class="sep">', 1) if entries else sprint]
    worst = _worst(model.projects)
    word = {"red": "off track", "yellow": "at risk", "green": "on track", "grey": "no forecast"}[worst]
    if not model.projects:
        word = "no projects"
    return rail(team=model.team, page="Planning", verdict=_tag(worst, word), summary=_summary(model.projects),
                pages=page_list("plan", page_urls),
                entries=entries, label="Projects and sprint", caption="Chance by target (MVP for fixed-date projects)",
                foot=f"{asof}<br>Built {stamp_html(model.built_at, model.timezone)}")


def render_planning_html(model: PlanningModel, page_urls: dict[str, str] | None = None) -> str:
    asof = (f"Data as of {stamp_html(model.data_as_of, model.timezone)}" if model.data_as_of
            else "Data as of: no successful sync yet")
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">' +
        FONT_LINK +
        f"<title>{escape(model.team)} · Planning</title>"
        f"<style>{CSS}</style></head><body>\n{_rail(model, asof, page_urls)}\n<main>\n"
        f"{_banner(model)}\n"
        f"<h1>{escape(_headline(model.projects))}</h1>\n"
        f'<p class="meta">{asof} · Built {stamp_html(model.built_at, model.timezone)}</p>\n'
        f"{_backtest_lines(list(model.backtests))}\n"
        f"{_body(model)}"
        f"</main>{_data_block(model)}\n<script>{_STALE_JS}\n{_whatif_js()}</script></body></html>\n"
    )
