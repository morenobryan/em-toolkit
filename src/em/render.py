"""HTML helpers shared by the dashboard, planning and VP pages: styles, escaping, timestamps, charts."""

from __future__ import annotations

import html
from datetime import datetime
from zoneinfo import ZoneInfo

SPARKLINE_LEN = 12

TOKENS_LIGHT = {
    "bg": "#f7f7f5", "surface": "#ffffff", "line": "#e4e4e0", "line-strong": "#c8c8c2",
    "muted": "#5c6066", "text": "#1d1f22",
    "red": "#b3261e", "red-soft": "#fbe9e7", "amber": "#8a5300", "amber-soft": "#fbf0d9",
    "green": "#2e6b42", "green-soft": "#e3efe6", "grey": "#5c6066",
    "range-1": "#eceef1", "range-2": "#d9dde3", "range-3": "#c2c8d1", "range-4": "#a9b1bd",
    "range-edge": "#7d848d",
}
TOKENS_DARK = {
    "bg": "#121416", "surface": "#1a1d20", "line": "#2c3034", "line-strong": "#41464c",
    "muted": "#a3a8ae", "text": "#e8e9ea",
    "red": "#ff8a80", "red-soft": "#3a1f1d", "amber": "#e8b04a", "amber-soft": "#3a2f17",
    "green": "#7cc49a", "green-soft": "#1c3326", "grey": "#a3a8ae",
    "range-1": "#2a2f35", "range-2": "#2f353c", "range-3": "#4a525c", "range-4": "#4d5661",
    "range-edge": "#767e88",
}

FONT_LINK = ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600'
             '&amp;family=Source+Serif+4:wght@600;700&amp;display=swap">')


def _vars(tokens: dict[str, str]) -> str:
    return ";".join(f"--{k}:{v}" for k, v in tokens.items())


_SCALE = ";".join(f"--s{i}:{px}px" for i, px in enumerate((4, 8, 12, 16, 24, 32, 48, 64), start=1))

CSS = (
    f":root{{color-scheme:light dark;{_vars(TOKENS_LIGHT)};{_SCALE};--max:1200px;"
    '--font-serif:"Source Serif 4",Georgia,serif;'
    '--font-sans:Inter,system-ui,-apple-system,"Segoe UI",sans-serif}\n'
    f"@media (prefers-color-scheme:dark){{:root{{{_vars(TOKENS_DARK)}}}}}\n"
    """*{box-sizing:border-box}
body{margin:0;padding:var(--s7) var(--s6);background:var(--bg);color:var(--text);
font:400 16px/1.5 var(--font-sans)}
@media (max-width:600px){body{padding:var(--s6) var(--s4)}}
main{max-width:var(--max);margin:0 auto}
h1{margin:0 0 var(--s1);font:700 2rem/1.2 var(--font-serif)}
h2{margin:var(--s7) 0 var(--s3);font:600 1.375rem/1.3 var(--font-serif)}
h3{margin:var(--s5) 0 var(--s2);font:600 1.125rem/1.3 var(--font-serif)}
.meta{color:var(--muted);font-size:.875rem;margin:0 0 var(--s3)}
.val,.big,.chance,td,.num{font-variant-numeric:tabular-nums}
:focus-visible{outline:2px solid var(--text);outline-offset:2px}
::selection{background:var(--range-2);color:var(--text)}
.banner{border-top:2px solid var(--amber);color:var(--text);padding:var(--s2) 0;margin:0 0 var(--s3)}
.overall{font-size:1.25rem;font-weight:600;margin:0 0 var(--s3)}
details{background:var(--surface);border:1px solid var(--line);padding:var(--s3)}
summary{cursor:pointer;font-weight:600}
.red{color:var(--red)}.yellow{color:var(--amber)}.green{color:var(--green)}.grey{color:var(--grey)}
span.green,td.green{color:var(--muted)}span.green svg.mark,td.green svg.mark{color:var(--green)}
p,li,summary{text-wrap:pretty}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.nowrap{white-space:nowrap}
svg.mark{width:12px;height:12px;vertical-align:-1px}
.tw{overflow-x:auto}
a{color:var(--text);text-decoration-color:var(--line-strong)}
ul.metrics{list-style:none;margin:var(--s2) 0 0;padding:0}
ul.metrics li{padding:6px 0;border-top:1px solid var(--line)}
.id{font-weight:600}.reason{display:block;color:var(--muted);font-size:.875rem}
.note{display:block;color:var(--muted);font-size:.8125rem;font-style:italic}
.better,table td.rng span.better{display:block;color:var(--muted);font-size:.75rem;margin-top:2px}
svg.spark{width:120px;height:24px;vertical-align:middle;margin-left:6px}
svg.spark polyline{fill:none;stroke:currentColor;stroke-width:1.5}
svg.spark circle{fill:currentColor}
svg.chart{display:block;max-width:100%;height:auto;overflow:visible}
.chart .band{fill:var(--range-1)}
.chart .line{fill:none;stroke:var(--muted);stroke-width:1.5}
.chart .pt{fill:var(--muted)}
.chart .threshold{stroke:var(--line-strong);stroke-dasharray:3 3}
.chart .last.red{fill:var(--red)}.chart .last.yellow{fill:var(--amber)}
.chart .last.green{fill:var(--green)}.chart .last.grey{fill:var(--grey)}
.chart .r1{fill:var(--range-1)}.chart .r2{fill:var(--range-2)}
.chart .r3{fill:var(--range-3)}.chart .r4{fill:var(--range-4)}
.chart.strip .r1,.chart.strip .r2,.chart.strip .r3,.chart.strip .r4{stroke:var(--range-edge);stroke-width:1}
.chart .ours{fill:var(--text)}.chart .ours.red{fill:var(--red)}.chart .ours.yellow{fill:var(--amber)}.chart .ours.green{fill:var(--green)}
.chart .track{fill:var(--range-1)}
.chart .link{stroke:var(--muted);stroke-width:1}
.chart .tick{stroke:var(--muted);stroke-width:2;stroke-dasharray:3 2}
.chart .finish{fill:var(--range-2)}.chart .finish.beyond{fill:var(--range-1)}
.chart .finish.late,.chart .finish.marker{fill:var(--range-4)}
.chart .finish{stroke:var(--range-edge);stroke-width:1}
.chart .finish-tick{stroke:var(--text);stroke-width:3}
.chart .break{fill:none;stroke:var(--range-edge);stroke-width:1.5}
.chart .end-label{paint-order:stroke;stroke:var(--bg);stroke-width:4px;stroke-linejoin:round}
.chart .rule{stroke:var(--line);stroke-width:1}.chart .line.bridge{stroke-dasharray:3 3;stroke:var(--line-strong)}
.chart .target{stroke:var(--text);stroke-width:2}
.chart .axis{stroke:var(--line-strong)}
.chart .scope{fill:none;stroke:var(--muted);stroke-dasharray:4 3}
.chart .done{fill:none;stroke:var(--text);stroke-width:2}
.chart circle.scope{fill:var(--muted);stroke:none}.chart circle.done{fill:var(--text);stroke:none}
.chart .gap{fill:var(--range-1)}
.chart .empty{stroke:var(--line)}
.axis-label{font:11px var(--font-sans);fill:var(--muted)}
"""
).strip()


# Comparison tables (VP page, dashboard "Learning from other teams"): a table on wide screens, one
# stacked block per metric on phones. Cells carry data-label for the phone layout; the ARIA roles keep
# the table semantics that display:block drops in some browsers.
STACK_CSS = """@media (max-width:600px){
table.stack,.stack caption,.stack thead,.stack tbody,.stack tr,.stack th,.stack td{display:block;width:auto!important}
table.stack{table-layout:auto;min-width:0}
.stack thead{position:absolute;width:1px!important;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.stack tr{border-top:1px solid var(--line);padding:var(--s3) 0}
.stack th,.stack td{border:0!important;padding:2px 0!important}
.stack th[scope=row]{font-weight:600;padding-bottom:var(--s1)!important}
.stack td[data-label]{position:relative;padding-left:7.5rem!important}
.stack td[data-label]::before{content:attr(data-label);position:absolute;left:0;top:4px;color:var(--muted);font-size:.8125rem}
.stack td.rng svg.chart{width:min(176px,100%)!important;margin:var(--s1) 0!important;display:block!important}}"""


# Status words differ by page on purpose (dashboard: Red/Yellow/Green/Grey; plan: off track/at risk/on
# track; VP: Needs attention/Within range/Better than most). Each set uses the same marks from
# charts.status_mark: diamond = red/off track/needs attention, triangle = yellow/at risk, dot =
# green/on track/better than most, dashed ring = grey/not enough data.

STRIP_KEY = "Bar = company middle half · dot = ours"
STALE_REMEDY = "Check that the scheduled sync and page build are still running."


def better_note(direction: str | None) -> str:
    """The good end of a comparison strip, in words beside it."""
    text = {"lower_better": "← lower is better", "higher_better": "higher is better →"}.get(direction or "")
    return f'<span class="better">{text}</span>' if text else ""


# Ruling Q7: the page's one inline script (no external scripts, spec §7.6). Constant text: only the
# banner's data attributes change with the build time.
STALE_SCRIPT = (
    '<script>(function(){var b=document.getElementById("stale-check");'
    'if(!b)return;var t=Date.parse(b.dataset.staleAfter);'
    'if(!isNaN(t)&&Date.now()>=t){'
    'b.textContent="Data may be out of date: the page has not refreshed since "+b.dataset.built+". "+'
    + '"' + STALE_REMEDY + '"' + ';'
    'b.hidden=false}})();</script>'
)



def escape(s: object) -> str:
    return html.escape(str(s))


def stamp(dt: datetime, tz: str) -> str:
    return dt.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M %Z")


def stamp_html(dt: datetime, tz: str) -> str:
    """A visible timestamp that never breaks at its hyphens."""
    return f'<span class="nowrap">{escape(stamp(dt, tz))}</span>'


def round_display(x: float, unit: str = "") -> str:
    """A headline number: whole for items and points, else 3 significant figures (no exponent)."""
    if unit in ("items", "points") or abs(x) >= 1000:
        return f"{x:.0f}"
    return f"{x:.3g}"


def format_value(value: float, unit: str) -> str:
    """A fraction as a whole percentage ("23%"); anything else as the number and its unit."""
    if unit == "fraction":
        return f"{value * 100:.0f}%"
    return f"{value:g}{(' ' + escape(unit)) if unit else ''}"
