"""HTML helpers shared by the dashboard, planning and VP pages: styles, escaping, timestamps, charts."""

from __future__ import annotations

import html
from datetime import datetime
from zoneinfo import ZoneInfo

SPARKLINE_LEN = 12

# Track and Trigger (spec: .impeccable/surfaces): chart-paper sheets on a warm ground, an aubergine
# shell rail, zone tints (amber-soft outside normal, red-soft past a limit) behind every observation row.
TOKENS_LIGHT = {
    "bg": "#f5f2ea", "surface": "#fffefb", "line": "#e3ded2", "line-strong": "#cfc8b8",
    "muted": "#535b58", "text": "#1c2422",
    "red": "#a8231b", "red-soft": "#f6dbd3", "amber": "#7d4b00", "amber-soft": "#f7ebcc",
    "green": "#2e6b42", "green-soft": "#e3efe6", "grey": "#535b58",
    "range-1": "#eeeae0", "range-2": "#ddd7ca", "range-3": "#c9c1b1", "range-4": "#ada493",
    "range-edge": "#847b6b",
    "shell": "#3b2340", "shell-ink": "#f7f1f6", "shell-muted": "#d6c6d3", "shell-line": "#57395d",
}
TOKENS_DARK = {
    "bg": "#121412", "surface": "#1a1d1b", "line": "#2b302d", "line-strong": "#3c423e",
    "muted": "#a7aeaa", "text": "#e9ebe7",
    "red": "#ff8a80", "red-soft": "#4a1d19", "amber": "#e8b04a", "amber-soft": "#4a3d14",
    "green": "#7cc49a", "green-soft": "#1c3326", "grey": "#a7aeaa",
    "range-1": "#232825", "range-2": "#2f3531", "range-3": "#3e4540", "range-4": "#515953",
    "range-edge": "#79817c",
    "shell": "#2a1830", "shell-ink": "#f3eaf1", "shell-muted": "#cdb9ca", "shell-line": "#45294c",
}

FONT_LINK = ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible+Next'
             ':wght@400;700;800&amp;display=swap">')


def _vars(tokens: dict[str, str]) -> str:
    return ";".join(f"--{k}:{v}" for k, v in tokens.items())


_SCALE = ";".join(f"--s{i}:{px}px" for i, px in enumerate((4, 8, 12, 16, 24, 32, 48, 64), start=1))

CSS = (
    f":root{{color-scheme:light dark;{_vars(TOKENS_LIGHT)};{_SCALE};--max:1200px;"
    '--font-sans:"Atkinson Hyperlegible Next","Atkinson Hyperlegible",system-ui,-apple-system,"Segoe UI",sans-serif}\n'
    f"@media (prefers-color-scheme:dark){{:root{{{_vars(TOKENS_DARK)}}}}}\n"
    """*{box-sizing:border-box}
html{scrollbar-color:var(--range-4) var(--bg)}
body{margin:0;background:var(--bg);color:var(--text);font:400 16px/1.5 var(--font-sans);
display:grid;grid-template-columns:300px minmax(0,1fr);min-height:100vh}
main{max-width:1240px;width:100%;padding:56px 72px 120px}
h1{margin:0 0 var(--s3);font:800 3rem/1.08 var(--font-sans);letter-spacing:-.025em;max-width:26ch;text-wrap:balance}
h2{margin:var(--s8) 0 var(--s4);font:800 2.25rem/1.1 var(--font-sans);letter-spacing:-.02em}
h3{margin:var(--s6) 0 var(--s2);font:700 1.375rem/1.25 var(--font-sans);letter-spacing:-.01em}
@media (max-width:900px){body{display:block}main{padding:32px 16px 80px}h1{font-size:2rem}
h2{font-size:1.625rem;margin-top:var(--s7)}h3{font-size:1.1875rem}}
.meta{color:var(--muted);font-size:.875rem;margin:0 0 var(--s3)}
.val,.big,.chance,td,.num{font-variant-numeric:tabular-nums}
:focus-visible{outline:2px solid var(--text);outline-offset:2px}
::selection{background:var(--range-2);color:var(--text)}
.banner{border-top:2px solid var(--amber);color:var(--text);padding:var(--s2) 0;margin:0 0 var(--s3)}
.overall{font-size:1.25rem;font-weight:700;margin:0 0 var(--s3)}
details{background:var(--surface);border:1px solid var(--line);padding:var(--s3)}
summary{cursor:pointer;font-weight:700}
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
.id{font-weight:700}.reason{display:block;color:var(--muted);font-size:.875rem}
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
.chart .rule{stroke:var(--line);stroke-width:1}.chart .line.bridge{stroke-dasharray:3 3;stroke:var(--line-strong)}
.chart .target{stroke:var(--text);stroke-width:2}
.chart .axis{stroke:var(--line-strong)}
.chart .scope{fill:none;stroke:var(--muted);stroke-dasharray:4 3}
.chart .done{fill:none;stroke:var(--text);stroke-width:2}
.chart circle.scope{fill:var(--muted);stroke:none}.chart circle.done{fill:var(--text);stroke:none}
.chart .gap{fill:var(--range-1)}
.chart .empty{stroke:var(--line)}
.axis-label{font:12px var(--font-sans);fill:var(--muted)}
.chart .end-label{paint-order:stroke;stroke:var(--surface);stroke-width:4px;stroke-linejoin:round}
.chart.fbar .axis-label{paint-order:stroke;stroke:var(--surface);stroke-width:4px;stroke-linejoin:round}
svg.ic{width:18px;height:18px;flex:0 0 auto}
.st{display:inline-flex;align-items:center;gap:6px;font-weight:700;white-space:nowrap}
.st.green{color:var(--muted)}.st.green svg.mark{color:var(--green)}
nav.rail{position:sticky;top:0;height:100vh;overflow:auto;background:var(--shell);color:var(--shell-ink);
padding:40px 24px 32px;display:flex;flex-direction:column;gap:var(--s5)}
.rail .team{margin:0;font:800 2.25rem/1 var(--font-sans);letter-spacing:-.02em;overflow-wrap:anywhere}
.rail .page{margin:var(--s2) 0 0;color:var(--shell-muted);font-size:.9375rem}
.rail ul.pages{list-style:none;margin:var(--s3) 0 0;padding:0;display:flex;flex-direction:column;gap:2px}
.rail ul.pages a,.rail ul.pages span{display:block;padding:6px 8px;border-radius:4px;font-size:.9375rem;color:var(--shell-muted)}
.rail ul.pages a{text-decoration:none}
.rail ul.pages a:hover{background:rgba(255,255,255,.08);color:var(--shell-ink)}
.rail ul.pages span{background:rgba(255,255,255,.14);color:var(--shell-ink);font-weight:700}
.rail .verdict{display:flex;flex-direction:column;gap:2px;margin:0}
.rail .verdict b{font-size:1.125rem;display:flex;align-items:center;gap:var(--s2)}
.rail .verdict small{color:var(--shell-muted);font-size:.875rem}
.rail .verdict svg.mark{width:12px;height:12px}
.rail .verdict span{color:var(--shell-ink)}
.rail .verdict .red svg.mark{color:#ff9b8f}.rail .verdict .yellow svg.mark{color:#f2c25c}
.rail .verdict .green svg.mark{color:#8fd3a9}
.rail ol{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:2px}
.rail ol a{display:grid;grid-template-columns:auto 18px minmax(0,1fr) auto;align-items:center;gap:12px;padding:8px;
border-radius:6px;text-decoration:none;color:var(--shell-ink);min-height:48px}
.rail ol a:hover{background:rgba(255,255,255,.08)}
.rail ol a[aria-current]{background:rgba(255,255,255,.14)}
.rail .lbl{font-weight:700;line-height:1.25}
.rail .lbl small{display:block;font-weight:400;color:var(--shell-muted);font-size:.8125rem}
.rail svg.ic{color:var(--shell-muted)}
.rail .new{font-size:.75rem;font-weight:700;padding:2px 6px;border-radius:3px;background:rgba(255,255,255,.16)}
.score{display:inline-flex;align-items:center;justify-content:center;gap:5px;min-width:52px;height:36px;padding:0 8px;white-space:nowrap;
border-radius:4px;font-weight:800;font-size:1.125rem;font-variant-numeric:tabular-nums;background:var(--surface);color:var(--text)}
.score svg.mark{width:11px;height:11px}
.score.red{background:#f6dbd3;color:#8a1c15}.score.yellow{background:#f7ebcc;color:#5e3800}
.score.green,.score.grey{background:transparent;color:var(--shell-muted);box-shadow:inset 0 0 0 1px var(--shell-line)}
.score.red svg.mark{color:#a8231b}.score.yellow svg.mark{color:#7d4b00}
.rail .cap{margin:0 0 -12px;color:var(--shell-muted);font-size:.8125rem}
.rail a.more{color:var(--shell-muted);font-size:.9375rem;padding:6px 8px;text-decoration:none;border-radius:4px}
.rail a.more:hover{background:rgba(255,255,255,.08);color:var(--shell-ink)}
.rail .foot{margin-top:auto;color:var(--shell-muted);font-size:.8125rem}
.rail a:focus-visible{outline-color:var(--shell-ink)}
@media (max-width:900px){nav.rail{height:auto;padding:12px 16px;gap:10px;z-index:5}
.rail .team{font-size:1.375rem}.rail .page,.rail .verdict,.rail .foot,.rail .cap,.rail a.more{display:none}
.rail>div{display:flex;align-items:center;justify-content:space-between;gap:12px}
.rail ul.pages{flex-direction:row;margin:0;overflow-x:auto}.rail ul.pages a,.rail ul.pages span{display:flex;align-items:center;min-height:40px;padding:0 10px;font-size:.8125rem;white-space:nowrap}
.rail ol{flex-direction:row;overflow-x:auto;gap:4px;scrollbar-width:none;scroll-snap-type:x proximity;
-webkit-mask-image:linear-gradient(90deg,currentColor 85%,transparent);mask-image:linear-gradient(90deg,currentColor 85%,transparent)}
.rail ol li{scroll-snap-align:start}
.rail ol a{display:flex;gap:8px;white-space:nowrap;min-height:40px;padding:4px 8px}
.rail ol a>span:last-child:empty{display:none}
.rail ol svg.ic,.rail .new,.rail .lbl small{display:none}.score{flex:none;min-width:44px;padding:0 6px;height:30px;font-size:1rem}}
"""
).strip()


# Comparison tables (VP page, dashboard "Learning from other teams"): a table on wide screens, one
# stacked block per metric on phones. Cells carry data-label for the phone layout; the ARIA roles keep
# the table semantics that display:block drops in some browsers.
STACK_CSS = """@media (max-width:600px){
table.stack,.stack caption,.stack thead,.stack tbody,.stack tr,.stack th,.stack td{display:block;width:auto!important}
table.stack{table-layout:auto;min-width:0}
.stack thead{position:absolute;width:1px!important;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.stack tr{border-top:1px solid var(--line);padding:var(--s3) var(--s4)}
.stack th,.stack td{border:0!important;padding:2px 0!important}
.stack th[scope=row]{font-weight:700;padding-bottom:var(--s1)!important}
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



# Area icons: one drawn line glyph per known area (a configured area without one gets the plain dot).
ICONS = {
    "delivery": '<path d="M2 8h8.5M7.5 4.5 11 8l-3.5 3.5M13.5 2.5v11"/>',
    "reliability": ('<path d="M8 1.75 13.25 3.75V7.5c0 3-2.2 5.35-5.25 6.75C4.95 12.85 2.75 10.5 2.75 7.5V3.75Z"/>'
                    '<path d="m5.75 8 1.6 1.6 3-3.2"/>'),
    "planning": '<rect x="2.25" y="3.25" width="11.5" height="10.5" rx="1"/><path d="M2.25 6.75h11.5M5.25 1.75v3M10.75 1.75v3"/>',
    "follow_through": '<path d="m2 4.25 1.5 1.5L6 3.25M2 10.25l1.5 1.5L6 9.25M8.75 4.5h5.25M8.75 10.5h5.25"/>',
    "wellbeing": ('<path d="M8 13.5S2.25 10.25 2.25 6.25A2.75 2.75 0 0 1 8 4.75a2.75 2.75 0 0 1 5.75 1.5'
                  'C13.75 10.25 8 13.5 8 13.5Z"/>'),
    "developer_experience": '<rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1"/><path d="m4.5 6.25 2 1.75-2 1.75M8.25 10h3.25"/>',
    "culture": ('<circle cx="5.75" cy="5.25" r="2"/><circle cx="11.25" cy="6" r="1.5"/>'
                '<path d="M1.75 13.25c0-2.4 1.8-3.9 4-3.9s4 1.5 4 3.9M10.25 9.6c1.9 0 3.5 1.2 3.5 3.4"/>'),
    "estimation": '<path d="M2 11.5 11.5 2l2.5 2.5L4.5 14Z"/><path d="m5 8.5 1.5 1.5M7 6.5l1.5 1.5M9 4.5l1.5 1.5"/>',
    "project": '<path d="M2.5 13.5V2.5M2.5 3h8.5l-2 2.75 2 2.75H2.5"/>',
    "sprint": '<path d="M2 8a6 6 0 1 0 1.8-4.3M2 2.5v3.25h3.25"/>',
}
_DEFAULT_ICON = '<circle cx="8" cy="8" r="5.5"/>'


def icon(name: str, cls: str = "ic") -> str:
    """A decorative line icon; the text beside it always names the thing."""
    return (f'<svg class="{cls}" viewBox="0 0 16 16" aria-hidden="true" focusable="false" fill="none" '
            f'stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">'
            f'{ICONS.get(name, _DEFAULT_ICON)}</svg>')


def rail(*, team: str, page: str, verdict: str, summary: str, entries: list[str], label: str, foot: str,
         pages: list[tuple[str, str | None, bool]] | None = None, caption: str = "",
         extra: list[tuple[str, str]] | None = None) -> str:
    """The aubergine shell rail every page shares: team, page name (or links to the sibling pages that
    have a published URL), the verdict and the jump list. `entries` are ready-made <li> items
    (rail_entry); verdict/foot are HTML; `pages` is em.pagelinks.page_list."""
    if pages and any(url for _, url, current in pages if not current):
        items = "".join(
            f'<li><span aria-current="page">{escape(name)}</span></li>' if current
            else f'<li><a href="{escape(url)}">{escape(name)}</a></li>'
            for name, url, current in pages if current or url)
        where = f'<ul class="pages" aria-label="Pages">{items}</ul>'
    else:
        where = f'<p class="page">{escape(page)}</p>'
    return (f'<nav class="rail" aria-label="{escape(label)}"><div><p class="team">{escape(team)}</p>'
            f'{where}</div>'
            f'<p class="verdict"><b>{verdict}</b><small>{escape(summary)}</small></p>'
            + (f'<p class="cap">{escape(caption)}</p>' if caption else "")
            + f'<ol>{"".join(entries)}</ol>'
            + ("".join(f'<a class="more" href="{escape(h)}">{escape(t)}</a>' for h, t in (extra or [])))
            + f'<p class="foot">{foot}</p></nav>')


def rail_entry(*, href: str, colour: str, mark: str, count: str, icon_name: str, label: str,
               sub: str = "", new: bool = False, spoken: str = "") -> str:
    """One jump-list row: a score box (status mark and a count), an icon, the label. `spoken` is what a
    screen reader hears for the score box (the mark is hidden), e.g. "Red, 2 flagged metrics"."""
    sub_html = f"<small>{escape(sub)}</small>" if sub else ""
    said = f'<span class="sr">{escape(spoken)}, </span>' if spoken else ""
    return (f'<li><a href="{escape(href)}">{said}<span class="score {escape(colour)}" aria-hidden="{"true" if spoken else "false"}">'
            f'{mark}<b>{escape(count)}</b></span>'
            f'{icon(icon_name)}<span class="lbl">{escape(label)}{sub_html}</span>'
            f'{"<span class=new>new<span class=sr> this period</span></span>" if new else "<span></span>"}</a></li>')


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
