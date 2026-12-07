"""Inline-SVG charts and status marks for the HTML pages: pure functions, deterministic output."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from datetime import date, timedelta

from em.render import escape

_MARKS = {
    "red": ('<path d="M6 .5 11.5 6 6 11.5 .5 6Z" fill="currentColor"/>'
            '<path d="M6 3.2V6.6M6 8v1" stroke="var(--surface)" stroke-width="1.4" fill="none"/>'),
    "yellow": '<path d="M6 1 11.5 11H.5Z" fill="currentColor"/>',
    "green": '<circle cx="6" cy="6" r="3.5" fill="currentColor"/>',
    "grey": '<circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" stroke-width="1.25" '
            'stroke-dasharray="2 1.6"/>',
}
_STATUSES = {"red", "yellow", "green", "grey"}


def status_mark(colour: str) -> str:
    """A 12px shape for a status colour; the word beside it is the caller's job."""
    if colour not in _MARKS:
        raise ValueError(f"unknown status colour: {colour!r}")
    return ('<svg class="mark" viewBox="0 0 12 12" aria-hidden="true" focusable="false">'
            + _MARKS[colour] + "</svg>")


def _fin(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _n(v: float, lo: float, hi: float) -> str:
    return f"{min(max(v, lo), hi):.1f}"


def _domain(lo: float, hi: float) -> tuple[float, float]:
    if hi - lo <= 0:
        pad = 1.0 if lo == 0 else abs(lo) * 0.1
        return lo - pad, hi + pad
    return lo, hi


def _svg(kind: str, w: int, h: int, label: str, body: str, *, empty: bool = False) -> str:
    if empty:
        label += ": no data"
        body = f'<line class="empty" x1="0.0" y1="{h / 2:.1f}" x2="{w:.1f}" y2="{h / 2:.1f}"/>'
    return (f'<svg class="chart {kind}" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(label)}">'
            + body + "</svg>")


def trend_chart(values: Sequence[float | None], *, label: str, status: str = "grey",
                band: tuple[float | None, float | None] | None = None, threshold: float | None = None,
                domain: tuple[float, float] | None = None, slots: int | None = None,
                bridge: bool = False, rules: bool = False, width: int = 240, height: int = 56) -> str:
    """`bridge` joins the points across gaps with one dashed polyline (sparse histories); `rules`
    draws faint lines at the domain ends so a flat series reads against its scale."""
    vals = [_fin(v) for v in values]
    if not any(v is not None for v in vals):
        return _svg("trend", width, height, label, "", empty=True)
    status = status if status in _STATUSES else "grey"
    lo_b, hi_b = (_fin(band[0]), _fin(band[1])) if band else (None, None)
    thr = _fin(threshold)
    dom = None
    if domain is not None and _fin(domain[0]) is not None and _fin(domain[1]) is not None:
        dom = _domain(float(domain[0]), float(domain[1]))
    if dom is None:
        pts = [v for v in vals + [lo_b, hi_b, thr] if v is not None]
        lo, hi = _domain(min(pts), max(pts))
        pad = (hi - lo) * 0.08
        dom = (lo - pad, hi + pad)
    d0, d1 = dom
    px, py = 4, 6

    def y(v: float) -> float:
        return height - py - (v - d0) / (d1 - d0) * (height - 2 * py)

    n = max(slots or len(vals), len(vals))
    step = (width - 2 * px) / (n - 1) if n > 1 else 0.0
    off = n - len(vals)

    def x(i: int) -> float:
        return px + (off + i) * step if n > 1 else width - px

    parts = []
    if lo_b is not None or hi_b is not None:
        top = y(hi_b if hi_b is not None else d1)
        bot = y(lo_b if lo_b is not None else d0)
        top, bot = min(min(max(top, 0), height), min(max(bot, 0), height)), max(
            min(max(top, 0), height), min(max(bot, 0), height))
        parts.append(f'<rect class="band" x="0.0" y="{top:.1f}" width="{width:.1f}" height="{bot - top:.1f}"/>')
    if rules and domain is not None:
        for edge in (d0, d1):
            ey = _n(y(edge), 0, height)
            parts.append(f'<line class="rule" x1="0.0" y1="{ey}" x2="{width:.1f}" y2="{ey}"/>')
    if thr is not None:
        ty = _n(y(thr), 0, height)
        parts.append(f'<line class="threshold" x1="0.0" y1="{ty}" x2="{width:.1f}" y2="{ty}"/>')
    runs: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    for i, v in enumerate(vals):
        if v is None:
            if cur:
                runs.append(cur)
            cur = []
        else:
            cur.append((x(i), y(v)))
    if cur:
        runs.append(cur)
    if bridge and len([1 for r in runs for _ in r]) > 1 and len(runs) > 1:
        allp = " ".join(f"{_n(a, 0, width)},{_n(b, 0, height)}" for r in runs for a, b in r)
        parts.append(f'<polyline class="line bridge" points="{allp}"/>')
    for k, run in enumerate(runs):
        if len(run) > 1:
            pts_s = " ".join(f"{_n(a, 0, width)},{_n(b, 0, height)}" for a, b in run)
            parts.append(f'<polyline class="line" points="{pts_s}"/>')
        elif k < len(runs) - 1:  # the final lone point is drawn as the "last" dot below
            parts.append(f'<circle class="pt" cx="{_n(run[0][0], 0, width)}" '
                         f'cy="{_n(run[0][1], 0, height)}" r="1.5"/>')
    lx, ly = runs[-1][-1]
    parts.append(f'<circle class="last {status}" cx="{_n(lx, 0, width)}" cy="{_n(ly, 0, height)}" r="3"/>')
    return _svg("trend", width, height, label, "".join(parts))


def range_strip(*, label: str, ours: float | None, bands: Sequence[tuple[float | None, float | None, int]],
                tick: float | None = None, ours_status: str | None = None,
                width: int = 240, height: int = 20) -> str:
    o, t = _fin(ours), _fin(tick)
    edges = [e for b in bands for e in (_fin(b[0]), _fin(b[1])) if e is not None]
    nums = edges + [v for v in (o, t) if v is not None]
    if not nums:
        return _svg("strip", width, height, label, "", empty=True)
    lo, hi = _domain(min(nums), max(nums))
    pad = (hi - lo) * 0.06
    d0, d1 = lo - pad, hi + pad
    if all(v >= 0 for v in nums):
        d0 = max(d0, 0.0)

    def x(v: float) -> float:
        return (v - d0) / (d1 - d0) * width

    parts = [f'<rect class="track" x="0.0" y="8.0" width="{width:.1f}" height="4.0"/>']
    spans = []
    for b_lo, b_hi, level in bands:
        a = _fin(b_lo)
        b = _fin(b_hi)
        xa = 0.0 if a is None else min(max(x(a), 0), width)
        xb = float(width) if b is None else min(max(x(b), 0), width)
        xa, xb = min(xa, xb), max(xa, xb)
        spans.append((xa, xb))
        lvl = min(max(int(level), 1), 4)
        if a is not None and b is not None and xb - xa < 1.0:  # zero-width range: a dot, not a lone tick
            parts.append(f'<circle class="r{lvl}" cx="{min(max(xa, 3.5), width - 3.5):.1f}" cy="10.0" r="3.5"/>')
        else:
            parts.append(f'<rect class="r{lvl}" x="{xa:.1f}" y="6.0" width="{xb - xa:.1f}" height="8.0"/>')
    ox = None
    if o is not None:
        ox = min(max(x(o), 4.0), width - 4.0)
        if spans:
            near = None
            if ox < min(a for a, _ in spans):
                near = min(a for a, _ in spans)
            elif ox > max(b for _, b in spans):
                near = max(b for _, b in spans)
            if near is not None:
                parts.append(f'<line class="link" x1="{ox:.1f}" y1="10.0" x2="{near:.1f}" y2="10.0"/>')
    if t is not None:
        tx = _n(x(t), 0, width)
        parts.append(f'<line class="tick" x1="{tx}" y1="1.0" x2="{tx}" y2="19.0"/>')
    if ox is not None:
        cls = f"ours {ours_status}" if ours_status in _STATUSES else "ours"
        parts.append(f'<circle class="{cls}" cx="{ox:.1f}" cy="10.0" r="4.0"/>')
    return _svg("strip", width, height, label, "".join(parts))


def forecast_bar(*, label: str, today: date, target: date | None, p50: date | None, p85: date | None,
                 width: int = 480, height: int = 56, mark_late: bool = True, name: str = "",
                 full: tuple[date | None, date | None] | None = None) -> str:
    """Today to the finish range, with the target as a line. The finish is always drawn: a range
    (darker when the median lands after the target), a 6px marker when P50 and P85 coincide, or, when the
    forecast does not finish inside the 2-year horizon, a hatched arrow at the right edge of the axis
    ("→ no finish within 2 years"): the axis does not reach that far, so the mark never reads as a date
    just after the target. `name` prefixes the main range's label ("MVP"). `full` (P50, P85 of the whole
    scope) adds a lighter second range, its own lane on the same date axis, labelled "full scope".
    Range labels are two lines (the likely date, then the almost-certain one) centred on their own bar and
    clamped to the chart, sized for the 20-unit phone text. The target is a dashed, capped line from just
    above the first bar down through the axis, always labelled "target {date}"."""
    pad = 8
    ch = 10.8  # units a character takes at the phone size (20 units)
    lh = 22.0  # line height of a label block
    by = 50.0  # the main lane's bar top; its label block sits right above it
    bh = 14.0
    fby = by + bh + 54.0  # the full-scope lane: its label block sits between the lanes
    ay = (fby + bh + 8.0) if full is not None else (by + bh + 8.0)  # the axis sits under the last lane
    ytx = ay + 22.0  # the date row sits right under the axis
    height = int(ytx + 8)
    fp50, fp85 = full if full is not None else (None, None)
    if fp50 is None and fp85 is not None:
        fp50 = fp85
    full_beyond = full is not None and (fp50 is None or fp85 is None)
    if p50 is None and p85 is not None:  # a P85 alone is a single finish date
        p50 = p85
    beyond = p50 is None or p85 is None
    anchor = max([today] + [d for d in (target, p50, fp50) if d is not None])
    if beyond:
        end = anchor + timedelta(days=max(14, round(0.4 * (anchor - today).days)))
    else:
        end = max([today + timedelta(days=14), p85] + ([target] if target else []) + ([fp85] if fp85 else []))
        if full_beyond:
            end = max(end, anchor + timedelta(days=max(14, round(0.4 * (anchor - today).days))))
    span = max((end - today).days, 1)
    total = span if beyond else span * 1.1
    right = float(width - pad)

    def x(d: date) -> float:
        return min(max(pad + (d - today).days / total * (width - 2 * pad), pad), right)

    def text(cls_x: float, y: float, anchor_: str, body: str) -> str:
        return f'<text class="axis-label" x="{cls_x:.1f}" y="{y:.1f}" text-anchor="{anchor_}">{escape(body)}</text>'

    def block(lines: Sequence[str], x0: float, x1: float, bottom: float) -> str:
        # Centred on its own bar; pinned to an end with that end's anchor when it would run off, so the
        # rendered width never matters. The last line's baseline is `bottom`; earlier lines stack above it.
        half = ch * max(len(ln) for ln in lines) / 2
        mid = (x0 + x1) / 2
        if mid + half > right:
            cx, anc = right, "end"
        elif mid - half < pad:
            cx, anc = pad, "start"
        else:
            cx, anc = mid, "middle"
        return "".join(text(cx, bottom - (len(lines) - 1 - i) * lh, anc, ln) for i, ln in enumerate(lines))

    def lane(top: float, pre_: str, a: date | None, b: date | None, cls: str, tick_cls: str, late: bool = False):
        """One lane's bar and label block. The block's last baseline sits 8 units above the bar."""
        bottom = top - 8.0
        pf = f"{pre_} " if pre_ else ""
        if a is None:  # no finish inside the horizon: a hatched arrow at the axis end, a break before it
            ax0 = right - 40.0
            tip = (f'<path class="finish beyond" d="M{ax0:.1f} {top:.1f} H{right - 12:.1f} L{right:.1f} {top + bh / 2:.1f} '
                   f'L{right - 12:.1f} {top + bh:.1f} H{ax0:.1f} Z"/>')
            brk = (f'<path class="break" d="M{ax0 - 12:.1f} {top + bh + 2:.1f} L{ax0 - 6:.1f} {top - 2:.1f} '
                   f'M{ax0 - 7:.1f} {top + bh + 2:.1f} L{ax0 - 1:.1f} {top - 2:.1f}"/>')
            return tip + brk + block([f"{pf}→ no finish within 2 years"], right, right, bottom)
        if b is None:  # a likely date, then the zone beyond the horizon
            l = x(a)
            rect = f'<rect class="finish beyond" x="{l:.1f}" y="{top:.1f}" width="{right - l:.1f}" height="{bh:.1f}"/>'
            return rect + block([f"{pf}likely {a.isoformat()},", "maybe beyond 2 years"], l, right, bottom)
        x0, x1 = x(a), x(b)
        if x1 - x0 < 6:
            mid = min(max((x0 + x1) / 2, pad + 3), right - 3)
            tick = (f'<line class="{tick_cls}" x1="{mid:.1f}" y1="{top - 2:.1f}" x2="{mid:.1f}" '
                    f'y2="{top + bh + 4:.1f}"/>')
            return tick + block([f"{pf}likely done {a.isoformat()}"], mid, mid, bottom)
        rect = f'<rect class="{cls}" x="{x0:.1f}" y="{top:.1f}" width="{x1 - x0:.1f}" height="{bh:.1f}"/>'
        return rect + block([f"{pf}likely {a.isoformat()}", f"almost certainly {b.isoformat()}"], x0, x1, bottom)

    parts = [f'<line class="axis" x1="{pad:.1f}" y1="{ay:.1f}" x2="{right:.1f}" y2="{ay:.1f}"/>']
    late = mark_late and target is not None and p50 is not None and p50 > target
    # A P50 with no P85 is drawn as a likely date and the zone beyond; neither at all is the arrow.
    parts.append(lane(by, name, p50, p85, "finish late" if late else "finish", "finish-tick"))
    if full is not None:  # the whole scope: its own lane, lighter fill, own label, same date axis
        parts.append(lane(fby, "full scope:", fp50, fp85, "finish full", "finish-tick full"))
    # The target label sits under the target line, centred on it. When that would run into the "today" label
    # at the left origin, it moves right to start just after it. The line starts at the first bar's cap, so it
    # never runs up through the label rows above it.
    if target is not None:
        tx = x(target)
        # drawn under every range and label (second, after the axis), so the haloed labels stay legible
        parts.insert(1, f'<line class="target" x1="{tx:.1f}" y1="{by - 4:.1f}" x2="{tx:.1f}" y2="{ay + 4:.1f}" '
                        f'stroke-dasharray="4 3"/>')
        parts.insert(2, f'<path class="target" d="M{tx - 5:.1f} {by - 4:.1f} H{tx + 5:.1f}"/>')  # the cap
    parts.append(text(pad, ytx, "start", today.isoformat()))
    if target is not None:
        body = f"target {target.isoformat()}"
        clear = pad + ch * len(today.isoformat()) + 12  # first x the target label may start at
        half = ch * len(body) / 2
        if tx - half < clear:
            parts.append(text(min(clear, right - ch * len(body)), ytx, "start", body))
        elif tx + half > right:
            parts.append(text(right, ytx, "end", body))
        else:
            parts.append(text(tx, ytx, "middle", body))
    return _svg("fbar", width, height, label, "".join(parts))


def burnup_chart(*, label: str, weeks: Sequence[str], done: Sequence[float], scope: Sequence[float],
                 width: int = 480, height: int = 140, unit: str = "") -> str:
    n = min(len(weeks), len(done), len(scope))
    done = [max(float(v), 0.0) if _fin(v) is not None else v for v in done]
    scope = [max(float(v), 0.0) if _fin(v) is not None else v for v in scope]
    idx = [i for i in range(n) if _fin(done[i]) is not None and _fin(scope[i]) is not None]
    if not idx:
        return _svg("burnup", width, height, label, "", empty=True)
    left, top, bottom = 32, 8, 20
    # The end labels sit to the right of the line ends, in their own margin, so no line crosses them.
    # The labels carry the unit ("scope 117 points") and are set at about 19 units on phones, so the margin
    # is sized for that: 10 units a character.
    def said(word: str, v: float) -> str:
        u = unit[:-1] if unit.endswith("s") and float(v) == 1 else unit
        return f"{word} {float(v):g}" + (f" {u}" if u else "")

    s_txt = said("scope", scope[idx[-1]]) if len(idx) > 1 else ""
    d_txt = said("done", done[idx[-1]]) if len(idx) > 1 else ""
    right = 8 + (max(64, round(10 * max(len(s_txt), len(d_txt)))) if len(idx) > 1 else 0)
    ymax = max(max(float(done[i]), float(scope[i])) for i in idx)
    top_v = ymax * 1.05 if ymax > 0 else 1.0
    pw, ph = width - left - right, height - top - bottom

    def x(i: int) -> float:
        return left + (i / (n - 1) * pw if n > 1 else pw / 2)

    def y(v: float) -> float:
        return top + ph - min(max(v, 0), top_v) / top_v * ph

    sc = [(x(i), y(float(scope[i]))) for i in idx]
    dn = [(x(i), y(float(done[i]))) for i in idx]

    def pts(ps: list[tuple[float, float]]) -> str:
        return " ".join(f"{_n(a, 0, width)},{_n(b, 0, height)}" for a, b in ps)

    if len(idx) == 1:
        body = (f'<circle class="scope" cx="{_n(sc[0][0], 0, width)}" cy="{_n(sc[0][1], 0, height)}" r="3"/>'
                f'<circle class="done" cx="{_n(dn[0][0], 0, width)}" cy="{_n(dn[0][1], 0, height)}" r="3"/>')
    else:
        body = (f'<polygon class="gap" points="{pts(sc + dn[::-1])}"/>'
                f'<polyline class="scope" points="{pts(sc)}"/>'
                f'<polyline class="done" points="{pts(dn)}"/>')
    def wk(w: str) -> str:  # "2026-W35" reads "W35"; the year is in the caption's date range
        return escape(re.sub(r"^\d{4}-(?=W\d)", "", str(w)))

    first, last = wk(weeks[idx[0]]), wk(weeks[idx[-1]])
    by = height - 4
    body += f'<text class="axis-label" x="{left:.1f}" y="{by:.1f}" text-anchor="start">{first}</text>'
    if len(idx) > 1:
        body += f'<text class="axis-label" x="{width - right:.1f}" y="{by:.1f}" text-anchor="end">{last}</text>'
    body += (f'<text class="axis-label" x="{left - 4:.1f}" y="{_n(y(ymax) + 4, 0, height)}" '
             f'text-anchor="end">{ymax:g}</text>')
    if ymax > 0:  # the baseline, so the height of the gap reads against zero
        body += (f'<text class="axis-label" x="{left - 4:.1f}" y="{_n(y(0) + 4, 0, height)}" '
                 f'text-anchor="end">0</text>')
    if len(idx) > 1:  # direct labels at the line ends stand in for a legend
        (sx, sy), (dx, dy) = sc[-1], dn[-1]
        ly_s = max(sy + 4, top + 8)
        ly_d = min(max(dy + 4, ly_s + 22), top + ph + 2)
        ly_s = min(ly_s, ly_d - 22)  # 22 apart keeps the phone-size labels clear of each other
        body += (f'<text class="axis-label end-label" x="{sx + 4:.1f}" y="{_n(ly_s, 0, height)}" '
                 f'text-anchor="start">{escape(s_txt)}</text>'
                 f'<text class="axis-label end-label" x="{dx + 4:.1f}" y="{_n(ly_d, 0, height)}" '
                 f'text-anchor="start">{escape(d_txt)}</text>')
    return _svg("burnup", width, height, label, body)


def obs_chart(values: Sequence[float | None], *, label: str, status: str = "grey", kind: str = "",
              history: Sequence[tuple[float | None, float | None, float | None] | None] | None = None,
              bad: str | None = None, yellow_above: float | None = None, red_above: float | None = None,
              bands: Sequence[tuple[float | None, float | None, int]] | None = None,
              column_bands: Sequence[str | None] | None = None, last_is_latest: bool = True,
              overhang: float | None = None, overhang_label: str = "",
              past: Sequence[str | None] | None = None,
              slots: int = 12, width: int = 400, height: int = 64) -> str:
    """One observation-sheet row. `values` and `history` are already placed in their `slots` columns (None
    for an empty column). The shading follows the rule that judged the metric (`kind`):
    - "xmr": per column, from that period's own (centre, lower, upper): red-soft past the limit and
      amber-soft in the near zone (half-way from the centre to the limit), on the `bad` side only
      ("up", "down", or both when None); a dashed centre line marks the usual level;
    - "threshold": amber-soft above `yellow_above`, red-soft above `red_above`, each with its own dashed line;
    - "band": DORA `bands` (lo, hi, level 1=low..4=elite): low red-soft, medium amber-soft;
    - "bandcol": each column tinted by the DORA band that period was judged in (`column_bands`: "low" red-soft,
      "medium" amber-soft), for band tables whose edges can't be drawn as value zones;
    - "rating": a 0-2 health-check scale (0 red zone, 1 amber zone, 2 clear)."""
    vals = [_fin(v) for v in values][-slots:]
    vals = [None] * (slots - len(vals)) + vals
    hist = list(history or [])[-slots:]
    hist = [None] * (slots - len(hist)) + hist
    pts = [(i, v) for i, v in enumerate(vals) if v is not None]
    status = status if status in _STATUSES else "grey"
    cw = width / slots

    if kind == "rating":
        d0, d1 = -0.3, 2.3
    else:
        nums = [v for _, v in pts] + ([_fin(overhang)] if _fin(overhang) is not None else [])
        if kind == "xmr":
            lims = [x for h in hist if h for x in (_fin(h[1]), _fin(h[2])) if x is not None]
            if lims:  # an outlier far past the limits would squash the zones: clip it to the edge instead
                lo_l, hi_l = min(lims), max(lims)
                reach = (hi_l - lo_l) or abs(hi_l) or 1.0
                nums = [v for v in nums if lo_l - reach <= v <= hi_l + reach] + lims
        if kind == "threshold":
            nums += [x for x in (_fin(yellow_above), _fin(red_above)) if x is not None]
        if not nums:
            return _svg("obs", width, height, label, "", empty=True)
        a, b = min(nums), max(nums)
        span = (b - a) or max(abs(b), 1.0)
        d0, d1 = a - span * 0.15, b + span * 0.15
        if a >= 0:
            d0 = max(d0, -span * 0.05)

    def y(v: float) -> float:
        return min(max(height - 6 - (v - d0) / (d1 - d0) * (height - 12), 0.0), float(height))

    def rect(cls: str, x0: float, w: float, y0: float, y1: float) -> str:
        top, bot = min(y0, y1), max(y0, y1)
        return f'<rect class="{cls}" x="{x0:.1f}" y="{top:.1f}" width="{w:.1f}" height="{bot - top:.1f}"/>' if bot > top else ""

    body = []
    if kind == "rating":
        body.append(rect("z-trig", 0, width, y(0.5), height))
        body.append(rect("z-watch", 0, width, y(1.5), y(0.5)))
    elif kind == "threshold":
        ya, ra = _fin(yellow_above), _fin(red_above)
        if ra is not None:
            body.append(rect("z-trig", 0, width, 0, y(ra)))
        if ya is not None:
            body.append(rect("z-watch", 0, width, y(ra) if ra is not None else 0, y(ya)))
            body.append(f'<line class="lim yellow" x1="0" x2="{width}" y1="{y(ya):.1f}" y2="{y(ya):.1f}"/>')
        if ra is not None:
            body.append(f'<line class="lim red" x1="0" x2="{width}" y1="{y(ra):.1f}" y2="{y(ra):.1f}"/>')
    elif kind == "bandcol":
        for i, name in enumerate(list(column_bands or [])[:slots]):
            cls = {"low": "z-trig", "medium": "z-watch"}.get(name or "")
            if cls:
                body.append(rect(cls, i * cw, cw, 0, height))
    elif kind == "band" and bands:
        for lo, hi, level in bands:
            cls = {1: "z-trig", 2: "z-watch"}.get(level)
            if cls:
                top = y(hi) if hi is not None else 0.0
                bot = y(lo) if lo is not None else float(height)
                body.append(rect(cls, 0, width, top, bot))
    elif kind == "xmr":
        centre_pts = []
        for i, h in enumerate(hist):
            if not h:
                continue
            c, lo, up = (_fin(x) for x in h)
            x0 = i * cw
            if c is None:
                continue
            centre_pts.append((x0, y(c)))
            centre_pts.append((x0 + cw, y(c)))
            if up is not None and bad in (None, "up"):
                near = c + (up - c) / 2
                body.append(rect("z-trig", x0, cw, 0, y(up)))
                body.append(rect("z-watch", x0, cw, y(up), y(near)))
            if bad in (None, "down") and up is not None:
                near = c - (up - c) / 2
                limit = lo if lo is not None else c - (up - c)
                if near > limit:
                    body.append(rect("z-watch", x0, cw, y(near), y(limit)))
                if limit > d0 and not (lo is not None and lo <= 0):  # nothing below a 0 floor to shade
                    body.append(rect("z-trig", x0, cw, y(limit), height))
        if centre_pts:
            body.append('<polyline class="ctr" points="' + " ".join(f"{a:.1f},{b:.1f}" for a, b in centre_pts) + '"/>')
    for i in range(1, slots):
        body.append(f'<line class="col" x1="{i * cw:.1f}" x2="{i * cw:.1f}" y1="0" y2="{height}"/>')
    # the line joins neighbouring columns only: a missing period breaks it rather than implying data
    run: list[tuple[int, float]] = []
    for i, v in pts + [(slots + 1, 0.0)]:
        if run and i != run[-1][0] + 1:
            if len(run) > 1:
                body.append('<polyline class="ln" points="' + " ".join(f"{(j + 0.5) * cw:.1f},{y(w):.1f}" for j, w in run)
                            + '"/>')
            run = []
        run.append((i, v))
    for k, (i, v) in enumerate(pts):
        last = k == len(pts) - 1 and last_is_latest
        clipped = not d0 <= v <= d1  # drawn at the edge, hollow, so the clip is visible
        was = (list(past or []) + [None] * slots)[i] if not last else None
        if was in ("red", "yellow"):  # an earlier trigger: a ring in its colour, the fill stays neutral
            body.append(f'<circle class="was {was}" cx="{(i + 0.5) * cw:.1f}" cy="{y(v):.1f}" r="5.5"/>')
        cls = ("pt last " + status if last else "pt") + (" clip" if clipped else "")
        body.append(f'<circle class="{cls}" cx="{(i + 0.5) * cw:.1f}" cy="{y(v):.1f}" r="{5 if last else 3}"/>')
    oh = _fin(overhang)
    if oh is not None:  # the latest value belongs to a period after the last column: pinned at the right edge
        body.append(f'<circle class="pt last {status} over" cx="{width - 4:.1f}" cy="{y(oh):.1f}" r="5"/>')
        if overhang_label:
            ty = y(oh) - 8 if y(oh) > 14 else y(oh) + 16
            body.append(f'<text class="axis-label oh" x="{width - 12:.1f}" y="{ty:.1f}" text-anchor="end">'
                        f'{escape(overhang_label)}</text>')
    return _svg("obs", width, height, label, "".join(body))
