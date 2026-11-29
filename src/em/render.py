"""HTML helpers shared by the dashboard, planning and VP pages: styles, escaping, timestamps, sparklines."""

from __future__ import annotations

import html
from datetime import datetime
from zoneinfo import ZoneInfo

SPARKLINE_LEN = 12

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
