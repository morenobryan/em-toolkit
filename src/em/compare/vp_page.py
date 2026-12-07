"""The VP comparison page: our values against the company range, nothing else.

Privacy: the model is built by allowlist from `build_report`. Only our own values (3 significant
figures), the rounded company P25-P75, the number of teams, a position word, our and the company
median's trend arrows, the company data date, a count of teams excluded for a data error and fixed
text leave this module. No other-team key, label, repo, value, minimum or maximum, and nothing
about people, signals, health checks or after-hours. A range with fewer than `min_teams` teams is
dropped here even if the report carried it."""

from __future__ import annotations

import html as html_lib
import re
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
from em.pagelinks import page_list
from em.render import (CSS, FONT_LINK, STACK_CSS, STALE_REMEDY, STALE_SCRIPT, STRIP_KEY, better_note, escape, icon, rail,
                       rail_entry, stamp, stamp_html)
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
KEY = STRIP_KEY + " · each bar is scaled to its own row"
OURS_KEY = "Ours = our median over the last {n} weeks"

VP_CSS = """.vp{width:100%;table-layout:fixed;border-collapse:collapse;margin:0}.vp th:first-child{width:30%}
.vp th,.vp td{text-align:left;padding:var(--s4) 16px;border-top:1px solid var(--line);vertical-align:top}
.vp thead th{border-top:0;background:var(--bg);color:var(--muted);font-size:.75rem;font-weight:700;border-bottom:1px solid var(--line-strong);padding:10px 16px}
.vp tbody th{font-size:1.0625rem}
.vp tbody tr:first-child>*{border-top:0}
.vp tr.worse{background:var(--red-soft)}
.vp td.val{font-size:1.125rem;font-weight:800;line-height:1.3}
.vp td.val .trend{font-size:.875rem;font-weight:400;line-height:1.5;margin-top:2px}
.vp td.rng svg.chart{display:block;width:176px;max-width:100%;margin:2px 0 var(--s1)}
.vp td.rng span{display:inline-block;vertical-align:middle}
.vp td[data-label=Position]{font-weight:700;white-space:nowrap}
.vp td.none,.vp .dash{color:var(--muted);font-weight:400}.vp .dash{margin-right:2px}
.vp .sub.worse{color:var(--amber)}.vp td.why{color:var(--muted)}
.vp tr.worse .sub.worse{color:var(--red)}
.sub{color:var(--muted);font-size:.8125rem;font-weight:400}
.vp .trend{display:block;white-space:nowrap}
.vp th .hint{display:block;font-weight:400;font-size:.8125rem;color:var(--muted);margin-top:2px}
.summary{display:flex;flex-wrap:wrap;gap:var(--s2) var(--s5);margin:var(--s4) 0 var(--s5);font-size:1.0625rem}
.summary>span{white-space:nowrap;font-weight:700}.summary>span .n{font-weight:800;font-variant-numeric:tabular-nums}
.key,.legend{margin:0 0 var(--s1)}
.key{margin-bottom:var(--s7)}
section.area{margin:0 0 var(--s8);scroll-margin-top:var(--s5)}
section.area h2{display:flex;align-items:center;gap:14px;margin:0 0 var(--s4);scroll-margin-top:var(--s5)}
section.area h2 svg.ic{width:30px;height:30px;color:var(--muted)}
.sheet{background:var(--surface);border:1px solid var(--line-strong);border-radius:6px;overflow:hidden}
.focus{margin:0 0 var(--s8)}.focus h2{margin:0 0 var(--s4)}
.focus ul{margin:0;padding:var(--s4) var(--s5) var(--s4) 40px;font-size:1.0625rem}.focus li+li{margin-top:var(--s2)}
@media (max-width:600px){.vp td.val{font-size:1.25rem}.vp tr{padding:var(--s3) 16px!important}.vp td[data-label=Position]{white-space:normal}
section.area h2 svg.ic{width:24px;height:24px}}"""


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
    uncompared_areas: int = 0  # a count only: area names (wellbeing, culture) never leave the team page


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
        excluded_teams=int(report.get("excluded_teams") or 0) if enabled else 0,
        uncompared_areas=sum(1 for a in health.areas if a.name not in {x.area for x in areas}) if enabled else 0)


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
    worse = ' class="worse"' if m.get("position") == "Behind most" else ""
    head = (f'<tr role="row"{worse}><th scope="row" role="rowheader">{escape(m["label"])}{cycle}</th>'
            f'<td role="cell" class="val" data-label="Ours">{ours}{arrow}</td>')
    if m["status"] == "ours_only":
        return head + "</tr>"
    if m["range"] is None:
        span = 2 if show_teams else 1
        return (head + f'<td role="cell" colspan="{span}" class="why" data-label="Company">{escape(m["text"])}</td>'
                '<td role="cell" class="none" data-label="Position">Not compared</td></tr>')
    cls = {"Better than most": ' class="green"', "Behind most": ' class="red"'}.get(m["position"], "")
    rng = fmt_range(*m["range"], m["metric"], m["unit"])
    # Within range is the quiet middle: its word alone, so the green dot means "better than most" only
    mark = ({"Behind most": status_mark("red"), "Better than most": status_mark("green")}.get(m["position"])
            or '<span class="dash" aria-hidden="true">–</span>') + " "
    label = f'{m["label"]}: ours {html_lib.unescape(ours)}; company middle half {html_lib.unescape(rng)}'
    strip = range_strip(label=label, ours=m["ours"], bands=[(m["range"][0], m["range"][1], 3)],
                        ours_status={"Behind most": "red", "Better than most": "green"}.get(m["position"]))
    teams = f'<td role="cell" data-label="Teams">{m["n_teams"]}</td>' if show_teams else ""
    return (head + f'<td role="cell" class="rng" data-label="Company range">{strip}<span>{rng}</span>'
            f'{better_note(m.get("better"))}</td>{teams}'
            f'<td role="cell"{cls} data-label="Position">{mark}{escape(m["position"])}</td></tr>')


def area_id(name: str) -> str:
    """The icon key for an area name: "Developer experience" is developer_experience; unknown ones get the plain dot."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _table(i: int, a: dict, ours_only: bool, show_teams: bool = True) -> str:
    names = ["Metric", "Ours"] + ([] if ours_only else
                                  ["Company range"] + (["Teams"] if show_teams else []) + ["Position"])
    cols = "".join(f'<th scope="col" role="columnheader">{n}</th>' for n in names)
    rows = "".join(_row(m, show_teams) for m in a["metrics"])
    return (f'<section class="area"><h2 class="vp-area" id="area-{i}">{icon(area_id(a["area"]))}{escape(a["area"])}</h2>'
            f'<div class="sheet"><div class="tw"><table class="vp stack" role="table" aria-labelledby="area-{i}">'
            f'<thead role="rowgroup"><tr role="row">{cols}</tr></thead>'
            f'<tbody role="rowgroup">{rows}</tbody></table></div></div></section>')


POSITIONS = ("Behind most", "Within range", "Better than most")


def _counts(model: dict) -> dict[str, int]:
    counts = dict.fromkeys(POSITIONS, 0)
    for a in model["areas"]:
        for m in a["metrics"]:
            if m["position"] in counts:
                counts[m["position"]] += 1
    return counts


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _headline(counts: dict[str, int]) -> str:
    """The page's verdict in a sentence, worst first."""
    n, better = counts["Behind most"], counts["Better than most"]
    if n:
        return f'{_plural(n, "metric", "metrics")} behind most teams'
    if better:
        return f'Nothing behind most teams; {_plural(better, "metric", "metrics")} better than most'
    return "Nothing behind most teams"


def _attention(a: dict) -> int:
    return sum(1 for m in a["metrics"] if m["position"] == "Behind most")


def _better(a: dict) -> int:
    return sum(1 for m in a["metrics"] if m["position"] == "Better than most")


def _spoken(behind: int, better: int) -> str:
    """What a screen reader hears for an area's score box."""
    if behind:
        return f"{behind} {'metric' if behind == 1 else 'metrics'} behind most" + (f", {better} better than most" if better else "")
    return f"none behind most, {better} better than most" if better else "none behind most"


def _short_summary(counts: dict[str, int]) -> str:
    return f'{counts["Better than most"]} better · {counts["Within range"]} within · {counts["Behind most"]} behind'


def _summary(counts: dict[str, int]) -> str:
    """The status words with their marks and counts, worst first."""
    marks = {"Behind most": "red", "Better than most": "green"}
    parts = []
    for word, n in counts.items():
        mark = marks.get(word) if n else None  # a zero count needs no alarm colour
        word_html = f'<span class="{mark}">{status_mark(mark)} {escape(word)}</span>' if mark else escape(word)
        parts.append(f'<span>{word_html}: <span class="n">{n}</span></span>')
    return f'<p class="summary">{"".join(parts)}</p>\n'


def _tag(colour: str, word: str) -> str:
    return f'<span class="st {colour}">{status_mark(colour)} {escape(word)}</span>'


def render_html(model: dict, page_urls: dict[str, str] | None = None) -> str:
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
            else f'<p class="meta legend">{escape(LEGEND)}</p>\n<p class="meta key">{escape(OURS_KEY.format(n=model["window_weeks"]))} · {escape(KEY)}</p>\n')
    if not ours_only and model.get("excluded_teams"):
        note += f'<p class="meta">{escape(excluded_text(model["excluded_teams"]))}</p>\n'
    company = ""
    if not ours_only and model.get("company_data_as_of"):
        company = f" · Company data as of {stamp_html(model['company_data_as_of'], tz)}"
    focus = ""
    if model["focus"]:
        items = "".join(f"<li>{escape(line)}</li>" for line in model["focus"])
        focus = (f'<section class="focus"><h2>{escape(FOCUS_TITLE)}</h2><div class="sheet"><ul>{items}</ul></div></section>\n')
    sizes = {m["n_teams"] for a in model["areas"] for m in a["metrics"] if m["range"] is not None}
    show_teams = len(sizes) > 1  # one size for every row is said once, in the footer
    tables = "\n".join(_table(i, a, ours_only, show_teams) for i, a in enumerate(model["areas"]))
    counts = _counts(model)
    if ours_only:
        title, verdict = "Our values, without a company comparison", _tag("grey", "Not compared")
        entries = [rail_entry(href=f"#area-{i}", colour="grey", mark=status_mark("grey"), count="–",
                              icon_name=area_id(a["area"]), label=a["area"], spoken="not compared")
                   for i, a in enumerate(model["areas"])]
        summary_html = ""
    else:
        title = _headline(counts)
        better_all = counts["Better than most"]
        # the green dot means "better than most" only; "Within range" is the quiet word with no mark
        verdict = (_tag("red", "Behind most") if counts["Behind most"]
                   else _tag("green", f"{better_all} better than most") if better_all
                   else '<span class="st">Within range</span>')
        entries = []
        for i, a in enumerate(model["areas"]):
            n, b = _attention(a), _better(a)
            w = sum(1 for m in a["metrics"] if m["position"] == "Within range")
            # the box counts metrics behind most teams, like every other page's box counts problems
            sub = " · ".join(x for x in (f"{b} better" if b else "", f"{w} within" if w else "") if x) or "none behind"
            entries.append(rail_entry(href=f"#area-{i}", colour="red" if n else "grey",
                                      mark=status_mark("red") if n else "", count=str(n), sub=sub,
                                      icon_name=area_id(a["area"]), label=a["area"], spoken=_spoken(n, b)))
        summary_html = _summary(counts)
    skipped = model.get("uncompared_areas") or 0
    skip_html = (f'<p class="meta">{_plural(skipped, "more area", "more areas")} on the team dashboard '
                 f'{"is" if skipped == 1 else "are"} not compared with other teams.</p>\n'
                 if skipped and not ours_only else "")
    footer = skip_html + (f'<p class="meta">{escape(FOOTER.format(n=model["footer_n"]))}</p>\n'
              if model["footer_n"] and not ours_only else "")
    foot = f"{asof}{('<br>' + company.removeprefix(' · ')) if company else ''}<br>Built {stamp_html(model['built_at'], tz)}"
    nav = rail(team=model["team"], page="Team comparison", verdict=verdict, summary=_short_summary(counts) if not ours_only else title, entries=entries,
               pages=page_list("vp", page_urls), caption=("Metrics behind most teams, per area" if not ours_only else ""),
               label="Areas", foot=foot)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">' +
        FONT_LINK +
        f"<title>{escape(model['team'])} · Team comparison</title>"
        f"<style>{CSS}\n{VP_CSS}\n{STACK_CSS}</style></head><body>\n{nav}\n<main>\n"
        f"{banner}\n<h1>{escape(title)}</h1>\n{summary_html}"
        f'<p class="meta">{asof}{company} · Last {model["window_weeks"]} weeks · '
        f"Built {stamp_html(model['built_at'], tz)}</p>\n"
        f"{note}{focus}{tables}\n{footer}"
        f"</main>{STALE_SCRIPT}</body></html>\n"
    )
