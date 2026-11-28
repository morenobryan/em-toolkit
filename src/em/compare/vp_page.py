"""The VP comparison page: our values against the company range, nothing else.

Privacy: the model is built by allowlist from `build_report`. Only our own values (3 significant
figures), the rounded company P25-P75, the number of teams, a position word, our trend arrow and
fixed text leave this module. No other-team key, label, repo, value, minimum or maximum, and nothing
about people, signals, health checks or after-hours. A range with fewer than `min_teams` teams is
dropped here even if the report carried it."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from em.compare.config import is_approved, load_compare
from em.compare.report import build_report
from em.config import TeamConfig, load_catalogue
from em.health.config import load_health
from em.health.page import CSS, STALE_SCRIPT, _e, _stamp, _value
from em.health.stale import stale_after, staleness
from em.runlog import last_success, read_runs
from em.store.jsonl import JsonlStore

POSITION_WORDS = {"within": "Within range", "better": "Better than most", "worse": "Needs attention"}
ARROWS = {"up": "↑", "down": "↓", "flat": "→"}
ARROW_WORDS = {"↑": "rising", "↓": "falling", "→": "flat"}
LABELS = {
    "team.throughput_per_engineer": "Throughput per engineer", "flow.cycle_time": "Cycle time",
    "dora.deploy_frequency": "Deploy frequency", "dora.change_failure_rate": "Change failure rate",
    "dora.recovery_time": "Recovery time", "commitment.say_do": "Say-do ratio",
    "velocity.cv": "Velocity variability (stdev ÷ mean)",
    "estimation.signal_strength": "Estimation signal strength (rank correlation, −1 to 1)",
    "pr.time_to_first_review": "PR time to first review", "pr.time_to_merge": "PR time to merge",
}
# Per-metric display units (catalogue units such as "count" or "ratio" are not shown as words).
METRIC_UNIT_WORDS = {"dora.deploy_frequency": "deploys/week", "team.throughput_per_engineer": "items/engineer/week"}
PER_CYCLE = frozenset({"commitment.say_do", "velocity.cv"})
# Fixed text per status: report text is never passed through.
STATUS_TEXT = {"not_comparable": "not measured the same way", "no_data": "no data in the window"}
NOT_ENOUGH_TEXT = "fewer than {n} teams to compare"
MAX_EXTRA_DIGITS = 3
FOOTER = "Company range = middle half of {n} teams measured the same way. Teams are not named."
NOT_ENABLED = "Company comparison not enabled"
FOCUS_TITLE = "What we're working on"
OURS_SIGNIFICANT = 3  # Ruling C14

VP_CSS = (".tw{overflow-x:auto}.vp{width:100%;table-layout:fixed;border-collapse:collapse;margin:0 0 16px}.vp th:first-child{width:36%}"
          ".vp th,.vp td{text-align:left;padding:6px 8px;border-top:1px solid var(--line);vertical-align:top}"
          ".vp caption{text-align:left;font-weight:600;padding:8px 0 4px}"
          ".focus{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 16px;margin:0 0 16px}"
          ".focus h2{margin:0 0 4px;font-size:1.125rem}"
          ".vp td.why{color:var(--muted)}.sub{color:var(--muted);font-size:.8125rem;font-weight:400}"
          ".subtitle{margin:0 0 4px;color:var(--muted)}"
          "@media (max-width:600px){.vp{table-layout:auto;min-width:30rem}}")


def _ours(x: float | None) -> float | None:
    return None if x is None else float(f"{x:.{OURS_SIGNIFICANT}g}")


def _ours_at_bound(raw: dict, unit: str) -> tuple[float | None, int | None]:
    """Our value for display, and the percentage decimals for fractions. 3 significant figures
    (Ruling C14); when that equals a shown bound while the position is not "within", more digits
    until the two differ, so the page never says "80% vs 80%, needs attention". If even the extra
    digits cannot tell them apart, the default precision stays."""
    x = raw.get("ours")
    if x is None:
        return None, None
    fraction = unit == "fraction"
    default = (_ours(x), 0)
    if raw.get("position") in (None, "within"):
        return default
    if fraction:  # shown as whole percentages; extra digits are decimals of the percentage
        bounds = {round(raw["p25"] * 100), round(raw["p75"] * 100)}
        candidates = [default, *((round(x, d + 2), d) for d in range(1, MAX_EXTRA_DIGITS + 1))]
        shown = lambda v, d: round(v * 100, d)  # noqa: E731
    else:
        bounds = {raw["p25"], raw["p75"]}
        candidates = [(float(f"{x:.{sig}g}"), None)
                      for sig in range(OURS_SIGNIFICANT, OURS_SIGNIFICANT + MAX_EXTRA_DIGITS + 1)]
        shown = lambda v, d: v  # noqa: E731
    for value, decimals in candidates:
        if shown(value, decimals or 0) not in bounds:
            return value, decimals
    return default[0], default[1] if fraction else None


def _entry(raw: dict, units: dict[str, str]) -> dict:
    """One metric, copied field by field (never the whole dict) from a report row."""
    mid = raw["metric"]
    status = raw.get("status", "ok")
    shown = (status == "ok" and raw.get("position") in POSITION_WORDS and raw.get("p25") is not None
             and raw.get("p75") is not None and (raw.get("n_teams") or 0) >= raw["min_teams"])
    if not shown and status == "ok":
        status = "not_enough_teams"
    text = "" if shown else NOT_ENOUGH_TEXT.format(n=raw["min_teams"]) if status == "not_enough_teams" \
        else STATUS_TEXT.get(status, "")
    ours, decimals = _ours_at_bound(raw, units.get(mid, "")) if shown else (_ours(raw.get("ours")), 0)
    return {"metric": mid, "label": LABELS[mid], "unit": units.get(mid, ""), "ours": ours,
            "ours_decimals": decimals, "status": status, "range": (raw["p25"], raw["p75"]) if shown else None,
            "n_teams": raw["n_teams"] if shown else None,
            "position": POSITION_WORDS[raw["position"]] if shown else None,
            "text": text, "trend": ARROWS.get(raw.get("our_trend"))}


def build_vp_model(store: JsonlStore, data_dir: Path, config_dir: Path, team: TeamConfig, now: datetime,
                   holidays: list[date] | None = None) -> dict:
    holidays = holidays or []
    config_dir, data_dir = Path(config_dir), Path(data_dir)
    cfg = load_compare(config_dir, data_dir)
    catalogue = load_catalogue(config_dir / "metrics.yaml")
    health = load_health(config_dir / "health.yaml", catalogue)
    units = {m.id: m.unit for m in catalogue.metrics}
    report = build_report(store, data_dir, config_dir, team, now, holidays)
    enabled = report["status"] == "ok" and is_approved(cfg)
    areas: list[dict] = []
    if enabled:
        for a in report["areas"]:
            rows = [{**m, "min_teams": cfg.min_teams} for m in a["metrics"]]
            areas.append({"area": a["area"], "metrics": [_entry(r, units) for r in rows]})
    else:  # our values only
        by_area: dict[str, list[dict]] = {}
        for o in report["ours"]:
            by_area.setdefault(o["area"], []).append(
                {"metric": o["metric"], "ours": o["ours"], "status": "ok" if o["ours"] is not None else "no_data",
                 "min_teams": cfg.min_teams})
        for area, rows in by_area.items():
            areas.append({"area": area, "metrics": [{**_entry(r, units), "status": "ours_only"} for r in rows]})
    succ = last_success(store)
    st = staleness(read_runs(store), now, team.timezone, health, holidays)
    after = stale_after(now, team.timezone, health, holidays)
    sizes = [m["n_teams"] for a in areas for m in a["metrics"] if m["n_teams"]]
    return {"team": team.name, "timezone": team.timezone, "built_at": now,
            "data_as_of": min(succ["github"], succ["linear"]) if "github" in succ and "linear" in succ else None,
            "stale": st.stale, "stale_reason": st.reason, "stale_after": after, "enabled": enabled,
            "window_weeks": cfg.window_weeks, "areas": areas, "focus": [line.strip() for line in cfg.vp_page.focus if line.strip()],
            "footer_n": max(sizes) if sizes else None}


# --------------------------------------------------------------------------- html


def _unit_text(m: dict) -> str:
    if m["metric"] in METRIC_UNIT_WORDS:
        return METRIC_UNIT_WORDS[m["metric"]]
    return m["unit"] if m["unit"] in ("fraction", "days", "hours") else ""


def _ours_text(m: dict) -> str:
    if m["ours"] is None:
        return "–"
    u = _unit_text(m)
    if u == "fraction":
        return f"{m['ours'] * 100:.{m.get('ours_decimals') or 0}f}%"
    return _value(m["ours"], u)


def _range(lo: float, hi: float, m: dict) -> str:
    u = _unit_text(m)
    if u == "fraction":
        return f"{_value(lo, u)}–{_value(hi, u)}"
    return f"{lo:g}–{hi:g}{(' ' + _e(u)) if u else ''}"


def _row(m: dict) -> str:
    ours = _ours_text(m)
    arrow = ""
    if m["trend"]:
        arrow = (f' <span class="arrow" role="img" aria-label="Our trend: {ARROW_WORDS[m["trend"]]}">'
                 f'{_e(m["trend"])}</span>')
    cycle = ' <span class="sub">per cycle</span>' if m["metric"] in PER_CYCLE else ""
    head = f'<tr><th scope="row">{_e(m["label"])}{cycle}</th><td>{ours}{arrow}</td>'
    if m["status"] == "ours_only":
        return head + "</tr>"
    if m["range"] is None:
        return head + f'<td colspan="3" class="why">{_e(m["text"])}</td></tr>'
    cls = {"Better than most": ' class="green"', "Needs attention": ' class="red"'}.get(m["position"], "")
    return (head + f'<td>{_range(*m["range"], m)}</td><td>{m["n_teams"]}</td>'
            f'<td{cls}>{_e(m["position"])}</td></tr>')


def _table(a: dict, ours_only: bool) -> str:
    cols = "<th>Metric</th><th>Ours</th>" + ("" if ours_only else "<th>Company range</th><th>Teams</th><th>Position</th>")
    rows = "".join(_row(m) for m in a["metrics"])
    return (f'<div class="tw"><table class="vp"><caption>{_e(a["area"])}</caption><thead><tr>{cols}</tr></thead>'
            f"<tbody>{rows}</tbody></table></div>")


def render_html(model: dict) -> str:
    tz = model["timezone"]
    asof = (f"Data as of {_stamp(model['data_as_of'], tz)}" if model["data_as_of"]
            else "Data as of: no successful sync yet")
    banner = ""
    if model["stale"]:
        banner = f'<p class="banner" role="alert">Data may be out of date: {_e(model["stale_reason"])}</p>'
    elif model["stale_after"] is not None:
        after = model["stale_after"].astimezone(ZoneInfo(tz)).isoformat()
        banner = (f'<p class="banner" id="stale-check" role="alert" hidden data-stale-after="{_e(after)}" '
                  f'data-built="{_e(_stamp(model["built_at"], tz))}"></p>')
    ours_only = not model["enabled"]
    note = f'<p class="meta">{NOT_ENABLED}</p>\n' if ours_only else '<p class="meta">Arrow = our recent trend</p>\n'
    focus = ""
    if model["focus"]:
        items = "".join(f"<li>{_e(line)}</li>" for line in model["focus"])
        focus = f'<section class="focus"><h2>{_e(FOCUS_TITLE)}</h2><ul>{items}</ul></section>\n'
    tables = "\n".join(_table(a, ours_only) for a in model["areas"])
    footer = (f'<p class="meta">{_e(FOOTER.format(n=model["footer_n"]))}</p>\n'
              if model["footer_n"] and not ours_only else "")
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Team comparison</title>"
        f"<style>{CSS}\n{VP_CSS}</style></head><body><main>\n"
        f"<h1>{_e(model['team'])}</h1>\n"
        '<p class="subtitle">Team comparison</p>\n'
        f'<p class="meta">{_e(asof)} · Last {model["window_weeks"]} weeks · '
        f"Built {_e(_stamp(model['built_at'], tz))}</p>\n"
        f"{banner}\n{note}{focus}{tables}\n{footer}"
        f"</main>{STALE_SCRIPT}</body></html>\n"
    )
