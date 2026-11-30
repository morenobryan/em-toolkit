"""HTML helpers shared by the dashboard, planning and VP pages: styles, escaping, timestamps, sparklines."""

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
}
TOKENS_DARK = {
    "bg": "#121416", "surface": "#1a1d20", "line": "#2c3034", "line-strong": "#41464c",
    "muted": "#a3a8ae", "text": "#e8e9ea",
    "red": "#ff8a80", "red-soft": "#3a1f1d", "amber": "#e8b04a", "amber-soft": "#3a2f17",
    "green": "#7cc49a", "green-soft": "#1c3326", "grey": "#a3a8ae",
    "range-1": "#23272c", "range-2": "#2f353c", "range-3": "#3d444d", "range-4": "#4d5661",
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
.banner{background:var(--amber-soft);border-left:3px solid var(--amber);color:var(--text);
padding:var(--s2) var(--s3);margin:0 0 var(--s3)}
.overall{font-size:1.25rem;font-weight:600;margin:0 0 var(--s3)}
.ribbon{list-style:none;margin:0 0 var(--s4);padding:0;display:flex;flex-wrap:wrap;gap:var(--s2)}
.ribbon li{background:var(--surface);border:1px solid var(--line);padding:6px var(--s3)}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:var(--s3)}
@media (max-width:900px){.grid{grid-template-columns:repeat(2,1fr)}}
@media (max-width:600px){.grid{grid-template-columns:1fr}}
details{background:var(--surface);border:1px solid var(--line);padding:var(--s3)}
summary{cursor:pointer;font-weight:600}
.red{color:var(--red)}.yellow{color:var(--amber)}.green{color:var(--green)}.grey{color:var(--grey)}
svg.mark{width:12px;height:12px;vertical-align:-1px}
.tw{overflow-x:auto}
a{color:var(--text);text-decoration-color:var(--line-strong)}
ul.metrics{list-style:none;margin:var(--s2) 0 0;padding:0}
ul.metrics li{padding:6px 0;border-top:1px solid var(--line)}
.id{font-weight:600}.reason{display:block;color:var(--muted);font-size:.875rem}
.note{display:block;color:var(--muted);font-size:.8125rem;font-style:italic}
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
.chart .ours{fill:var(--text)}.chart .ours.red{fill:var(--red)}.chart .ours.yellow{fill:var(--amber)}
.chart .tick{stroke:var(--text);stroke-width:1.5}
.chart .finish{fill:var(--range-2)}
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


# Ruling Q7: the page's one inline script (no external scripts, spec §7.6). Constant text: only the
# banner's data attributes change with the build time.
STALE_SCRIPT = (
    '<script>(function(){var b=document.getElementById("stale-check");'
    'if(!b)return;var t=Date.parse(b.dataset.staleAfter);'
    'if(!isNaN(t)&&Date.now()>=t){b.textContent="Data may be out of date: the page has not refreshed since "'
    '+b.dataset.built;b.hidden=false}})();</script>'
)



def escape(s: object) -> str:
    return html.escape(str(s))


def stamp(dt: datetime, tz: str) -> str:
    return dt.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M %Z")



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


def format_value(value: float, unit: str) -> str:
    """A fraction as a whole percentage ("23%"); anything else as the number and its unit."""
    if unit == "fraction":
        return f"{value * 100:.0f}%"
    return f"{value:g}{(' ' + escape(unit)) if unit else ''}"
