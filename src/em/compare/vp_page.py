"""The VP comparison page: our values against the company range, nothing else.

Privacy: the model is built by allowlist from `build_report`. Only our own values (3 significant
figures), the rounded company P25-P75, the number of teams, a position word, our and the company
median's trend arrows, the company data date, a count of teams excluded for a data error and fixed
text leave this module. No other-team key, label, repo, value, minimum or maximum, and nothing
about people, signals, health checks or after-hours. A range with fewer than `min_teams` teams is
dropped here even if the report carried it."""

from __future__ import annotations

import html as html_lib
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from em.approval import is_approved
from em.compare.config import load_compare
from em.compare.display import (ARROW_WORDS, ARROWS, HINTS, LABELS, PER_CYCLE, POSITION_WORDS, excluded_text, fmt_range,
                                fmt_value, ours_value)
from em.compare.ranges import direction_of
from em.compare.report import build_report
from em.charts import range_strip, status_mark
from em.config import TeamConfig, load_catalogue
from em.dashboard_config import load_health
from em.pipeline import select_team
from em.public import Number, PublicModel
from em.render import CSS, FONT_LINK, STACK_CSS, STALE_REMEDY, STALE_SCRIPT, STRIP_KEY, better_note, escape, stamp, stamp_html
from em.staleness import stale_after, staleness
from em.runlog import last_success, read_runs
from em.store.jsonl import JsonlStore
from em.workweek import load_holidays

# Fixed text per status: report text is never passed through.
STATUS_TEXT = {"not_comparable": "not measured the same way", "no_data": "no data in the window"}
NOT_ENOUGH_TEXT = "fewer than {n} teams to compare"
FOOTER = "Company range = middle half of {n} teams measured the same way. Teams are not named."
NOT_ENABLED = "Company comparison not enabled"
FOCUS_TITLE = "What we're working on"
LEGEND = "Arrows = direction over the window, ours and the company median's"
KEY = STRIP_KEY

VP_CSS = (".tw{overflow-x:auto}.vp{width:100%;table-layout:fixed;border-collapse:collapse;margin:0 0 var(--s5)}.vp th:first-child{width:30%}"
          ".vp th,.vp td{text-align:left;padding:var(--s3) 12px;border-top:1px solid var(--line);vertical-align:top}"
          "h2.vp-area{font-size:1.125rem;margin:var(--s5) 0 var(--s2)}"
          ".summary{font-weight:600;margin:var(--s3) 0}.summary>span{white-space:nowrap;margin-right:var(--s4)}"
          ".legend{margin-bottom:var(--s1)}"
          ".vp td.rng svg.chart{display:block;width:176px;max-width:100%;margin:2px 0 var(--s1)}"
          ".vp td.rng span{display:inline-block;vertical-align:middle}"
          ".vp td.red,.vp td.green{white-space:nowrap}"
          ".focus{border-top:1px solid var(--line);padding:var(--s4) 0;margin:0 0 var(--s5)}"
          ".focus h2{margin:0 0 4px;font-family:var(--font-serif)}"
          ".key{margin-top:0}"
          ".vp .sub.worse{color:var(--amber)}.vp td.why{color:var(--muted)}.sub{color:var(--muted);font-size:.8125rem;font-weight:400}"
          ".subtitle{margin:0 0 4px;color:var(--muted)}"
          ".vp .trend{display:block;white-space:nowrap;font-size:.875rem}"
          ".vp th .hint{display:block;font-weight:400;font-size:.8125rem;color:var(--muted)}"
          "")


_ours = ours_value  # Ruling C14: 3 significant figures


class VpMetric(PublicModel):
    metric: str
    label: str
    unit: str
    ours: Number | None
    status: Literal["ok", "not_comparable", "no_data", "not_enough_teams", "ours_only"]
    range: tuple[Number, Number] | None
    n_teams: int | None
    position: str | None
    text: str
    trend: str | None
    company_trend: str | None
    better: Literal["higher_better", "lower_better"] | None = None  # which end of the strip is good


class VpArea(PublicModel):
    area: str
    metrics: list[VpMetric]


class VpModel(PublicModel):
    team: str
    timezone: str
    built_at: datetime
    data_as_of: datetime | None
    stale: bool
    stale_reason: str | None
    stale_after: datetime | None
    enabled: bool
    window_weeks: int
    areas: list[VpArea]
    focus: list[str]
    footer_n: int | None
    company_data_as_of: datetime | None
    excluded_teams: int


def _entry(raw: dict, units: dict[str, str], better: str | None = None) -> VpMetric:
    """One metric, copied field by field (never the whole dict) from a report row."""
    mid = raw["metric"]
    status = raw.get("status", "ok")
    shown = (status == "ok" and raw.get("position") in POSITION_WORDS and raw.get("p25") is not None
             and raw.get("p75") is not None and (raw.get("n_teams") or 0) >= raw["min_teams"])
    if not shown and status == "ok":
        status = "not_enough_teams"
    text = "" if shown else NOT_ENOUGH_TEXT.format(n=raw["min_teams"]) if status == "not_enough_teams" \
        else STATUS_TEXT.get(status, "")
    return VpMetric(metric=mid, label=LABELS[mid], unit=units.get(mid, ""), ours=_ours(raw.get("ours")),
                    status=status, range=(raw["p25"], raw["p75"]) if shown else None,
                    n_teams=raw["n_teams"] if shown else None,
                    position=POSITION_WORDS[raw["position"]] if shown else None,
                    text=text, trend=ARROWS.get(raw.get("our_trend")),
                    company_trend=ARROWS.get(raw.get("company_trend")) if shown else None,
                    better=better if shown else None)


def build_vp(store: JsonlStore, data_dir: Path, config_dir: Path, team: TeamConfig, now: datetime,
             holidays: list[date] | None = None) -> VpModel:
    holidays = holidays or []
    config_dir, data_dir = Path(config_dir), Path(data_dir)
    cfg = load_compare(config_dir, data_dir)
    catalogue = load_catalogue(config_dir / "metrics.yaml")
    health = load_health(config_dir / "health.yaml", catalogue)
    units = {m.id: m.unit for m in catalogue.metrics}
    report = build_report(store, data_dir, config_dir, team, now, holidays)
    enabled = report["status"] == "ok" and is_approved(cfg)
    areas: list[VpArea] = []
    if enabled:
        for a in report["areas"]:
            rows = [{**m, "min_teams": cfg.min_teams} for m in a["metrics"]]
            areas.append(VpArea(area=a["area"], metrics=[_entry(r, units, direction_of(r["metric"], health))
                                                         for r in rows]))
    else:  # our values only
        by_area: dict[str, list[dict]] = {}
        for o in report["ours"]:
            by_area.setdefault(o["area"], []).append(
                {"metric": o["metric"], "ours": o["ours"], "status": "ok" if o["ours"] is not None else "no_data",
                 "min_teams": cfg.min_teams})
        for area, rows in by_area.items():
            areas.append(VpArea(area=area, metrics=[_entry(r, units).model_copy(update={"status": "ours_only"})
                                                    for r in rows]))
    succ = last_success(store)
    st = staleness(read_runs(store), now, team.timezone, health, holidays)
    after = stale_after(now, team.timezone, health, holidays)
    sizes = [m.n_teams for a in areas for m in a.metrics if m.n_teams]
    company_as_of = report.get("company_data_as_of") if enabled else None
    return VpModel(
        team=team.name, timezone=team.timezone, built_at=now,
        data_as_of=min(succ["github"], succ["linear"]) if "github" in succ and "linear" in succ else None,
        stale=st.stale, stale_reason=st.reason, stale_after=after, enabled=enabled,
        window_weeks=cfg.window_weeks, areas=areas, focus=[line.strip() for line in cfg.vp_page.focus if line.strip()],
        footer_n=max(sizes) if sizes else None,
        company_data_as_of=datetime.fromisoformat(company_as_of) if company_as_of else None,
        excluded_teams=int(report.get("excluded_teams") or 0) if enabled else 0)


def vp_model(config_dir: Path, data_dir: Path, team: str | None,
             now: datetime | Callable[[], datetime]) -> VpModel:
    """The VP page model for the one configured team, as `em compare build-vp` builds it. Raises
    `TeamSelectionError`, `ValueError` or `OSError`; the CLI turns them into its fixed error text. `now` may
    be a callable, called after the team loads, so a bad team is reported before a bad --now."""
    team_cfg = select_team(config_dir, data_dir, team)
    when = now() if callable(now) else now
    return build_vp(JsonlStore(data_dir), data_dir, config_dir, team_cfg, when, load_holidays(config_dir, data_dir))


# --------------------------------------------------------------------------- html


def _ours_text(m: dict) -> str:
    return fmt_value(m["ours"], m["metric"], m["unit"])


def _arrow(symbol: str | None, whose: str) -> str:
    if not symbol:
        return ""
    return f'<span class="arrow" role="img" aria-label="{whose} trend: {ARROW_WORDS[symbol]}">{escape(symbol)}</span>'


def _verdict(m: dict) -> str:
    """Whether our direction is good, in a word: a rising cycle time is worse, rising throughput better."""
    better = m.get("better")
    if m["trend"] not in ("↑", "↓") or better not in ("lower_better", "higher_better"):
        return ""
    good = (m["trend"] == "↑") == (better == "higher_better")
    return f' <span class="{"sub" if good else "sub worse"}">({"better" if good else "worse"})</span>'


def _row(m: dict, show_teams: bool = True) -> str:
    ours = _ours_text(m)
    arrow = (f' <span class="trend"><span class="sub">ours</span> {_arrow(m["trend"], "Our")}{_verdict(m)}'
             if m["trend"] else "")
    if m.get("company_trend"):  # spec §7.3: the company median's direction next to ours
        arrow += f' <span class="sub">· company</span> {_arrow(m["company_trend"], "Company")}'
    if arrow:
        arrow += "</span>"
    elif m["metric"] in PER_CYCLE:
        arrow = ' <span class="trend sub">no trend: measured per cycle</span>'
    cycle = ' <span class="sub">per cycle</span>' if m["metric"] in PER_CYCLE else ""
    if m["metric"] in HINTS:
        cycle += f'<span class="hint">{escape(HINTS[m["metric"]])}</span>'
    head = (f'<tr role="row"><th scope="row" role="rowheader">{escape(m["label"])}{cycle}</th>'
            f'<td role="cell" data-label="Ours">{ours}{arrow}</td>')
    if m["status"] == "ours_only":
        return head + "</tr>"
    if m["range"] is None:
        span = 3 if show_teams else 2
        return head + f'<td role="cell" colspan="{span}" class="why" data-label="Company">{escape(m["text"])}</td></tr>'
    cls = {"Better than most": ' class="green"', "Needs attention": ' class="red"'}.get(m["position"], "")
    rng = fmt_range(*m["range"], m["metric"], m["unit"])
    mark = {"Needs attention": "red", "Better than most": "green"}.get(m["position"])
    mark = status_mark(mark) + " " if mark else ""
    label = f'{m["label"]}: ours {html_lib.unescape(ours)}; company middle half {html_lib.unescape(rng)}'
    strip = range_strip(label=label, ours=m["ours"], bands=[(m["range"][0], m["range"][1], 3)],
                        ours_status={"Needs attention": "red", "Better than most": "green"}.get(m["position"]))
    teams = f'<td role="cell" data-label="Teams">{m["n_teams"]}</td>' if show_teams else ""
    return (head + f'<td role="cell" class="rng" data-label="Company range">{strip}<span>{rng}</span>'
            f'{better_note(m.get("better"))}</td>{teams}'
            f'<td role="cell"{cls} data-label="Position">{mark}{escape(m["position"])}</td></tr>')


def _table(i: int, a: dict, ours_only: bool, show_teams: bool = True) -> str:
    names = ["Metric", "Ours"] + ([] if ours_only else
                                  ["Company range"] + (["Teams"] if show_teams else []) + ["Position"])
    cols = "".join(f'<th scope="col" role="columnheader">{n}</th>' for n in names)
    rows = "".join(_row(m, show_teams) for m in a["metrics"])
    return (f'<h2 class="vp-area" id="area-{i}">{escape(a["area"])}</h2>'
            f'<div class="tw"><table class="vp stack" role="table" aria-labelledby="area-{i}">'
            f'<thead role="rowgroup"><tr role="row">{cols}</tr></thead>'
            f'<tbody role="rowgroup">{rows}</tbody></table></div>')


def _summary(model: dict) -> str:
    """The page's headline: how many compared metrics sit in each position, worst first."""
    counts = {"Needs attention": 0, "Within range": 0, "Better than most": 0}
    for a in model["areas"]:
        for m in a["metrics"]:
            if m["position"] in counts:
                counts[m["position"]] += 1
    if not any(counts.values()):
        return ""
    marks = {"Needs attention": "red", "Better than most": "green"}
    parts = []
    for word, n in counts.items():
        mark = marks.get(word) if n else None  # a zero count needs no alarm colour
        word_html = f'<span class="{mark}">{status_mark(mark)} {escape(word)}</span>' if mark else escape(word)
        parts.append(f"<span>{word_html}: {n}</span>")
    return f'<p class="summary">{"".join(parts)}</p>\n'


def render_html(model: dict) -> str:
    tz = model["timezone"]
    asof = (f"Data as of {stamp_html(model['data_as_of'], tz)}" if model["data_as_of"]
            else "Data as of: no successful sync yet")
    banner = ""
    if model["stale"]:
        banner = (f'<p class="banner" role="status">Data may be out of date: {escape(model["stale_reason"])}. '
                  f'{STALE_REMEDY}</p>')
    elif model["stale_after"] is not None:
        after = model["stale_after"].astimezone(ZoneInfo(tz)).isoformat()
        banner = (f'<p class="banner" id="stale-check" role="status" hidden data-stale-after="{escape(after)}" '
                  f'data-built="{escape(stamp(model["built_at"], tz))}"></p>')
    ours_only = not model["enabled"]
    note = (f'<p class="meta">{NOT_ENABLED}</p>\n' if ours_only
            else f'<p class="meta legend">{escape(LEGEND)}</p>\n<p class="meta key">{escape(KEY)}</p>\n')
    if not ours_only and model.get("excluded_teams"):
        note += f'<p class="meta">{escape(excluded_text(model["excluded_teams"]))}</p>\n'
    company = ""
    if not ours_only and model.get("company_data_as_of"):
        company = f" · Company data as of {stamp_html(model['company_data_as_of'], tz)}"
    focus = ""
    if model["focus"]:
        items = "".join(f"<li>{escape(line)}</li>" for line in model["focus"])
        focus = f'<section class="focus"><h2>{escape(FOCUS_TITLE)}</h2><ul>{items}</ul></section>\n'
    sizes = {m["n_teams"] for a in model["areas"] for m in a["metrics"] if m["range"] is not None}
    show_teams = len(sizes) > 1  # one size for every row is said once, in the footer
    tables = "\n".join(_table(i, a, ours_only, show_teams) for i, a in enumerate(model["areas"]))
    summary = "" if ours_only else _summary(model)
    footer = (f'<p class="meta">{escape(FOOTER.format(n=model["footer_n"]))}</p>\n'
              if model["footer_n"] and not ours_only else "")
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">' +
        FONT_LINK +
        f"<title>{escape(model['team'])} · Team comparison</title>"
        f"<style>{CSS}\n{VP_CSS}\n{STACK_CSS}</style></head><body><main>\n"
        f"<h1>{escape(model['team'])}</h1>\n"
        '<p class="subtitle">Team comparison</p>\n'
        f'<p class="meta">{asof}{company} · Last {model["window_weeks"]} weeks · '
        f"Built {stamp_html(model['built_at'], tz)}</p>\n"
        f"{banner}\n{summary}{note}{focus}{tables}\n{footer}"
        f"</main>{STALE_SCRIPT}</body></html>\n"
    )
