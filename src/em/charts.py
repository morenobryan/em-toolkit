"""Inline-SVG charts and status marks for the HTML pages: pure functions, deterministic output."""

from __future__ import annotations

import math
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
                 width: int = 480, height: int = 56, mark_late: bool = True) -> str:
    """Today to the finish range, with the target as a line. The finish is always drawn: a range
    (darker when the median lands after the target), a 6px marker when P50 and P85 coincide, or a
    "beyond" zone to the right when the forecast does not finish inside the horizon."""
    pad = 8
    if p50 is None and p85 is not None:  # a P85 alone is a single finish date
        p50 = p85
    beyond = p50 is None or p85 is None
    anchor = max([today] + [d for d in (target, p50) if d is not None])
    if beyond:
        end = anchor + timedelta(days=max(14, round(0.4 * (anchor - today).days)))
    else:
        end = max([today + timedelta(days=14), p85] + ([target] if target else []))
    span = max((end - today).days, 1)
    total = span if beyond else span * 1.1
    right = float(width - pad)

    def x(d: date) -> float:
        return min(max(pad + (d - today).days / total * (width - 2 * pad), pad), right)

    def text(cls_x: float, y: float, anchor_: str, body: str) -> str:
        return f'<text class="axis-label" x="{cls_x:.1f}" y="{y:.1f}" text-anchor="{anchor_}">{escape(body)}</text>'

    def top_label(body: str, x0: float, x1: float) -> str:
        # Centred over its range; pinned to an end with that end's anchor when it would run off, so the
        # rendered width (17px on phones, smaller on desktop) never matters. 9.2 units a character is wide
        # enough for the phone size.
        half = 9.2 * len(body) / 2
        mid = (x0 + x1) / 2
        if mid + half > right:
            return text(right, 8.0, "end", body)
        if mid - half < pad:
            return text(pad, 8.0, "start", body)
        return text(mid, 8.0, "middle", body)

    parts = [f'<line class="axis" x1="{pad:.1f}" y1="36.0" x2="{right:.1f}" y2="36.0"/>']
    if beyond:
        left = x(p50) if p50 is not None else (x(target) if target is not None and target > today else pad)
        if p50 is None and target is None:
            left = pad + 0.6 * (right - pad)
        if target is not None and p50 is None:  # clear space after the target line, not butting against it
            left = min(left + 8, right - 40)
        parts.append(f'<rect class="finish beyond" x="{left:.1f}" y="16.0" width="{right - left:.1f}" '
                     f'height="14.0"/>')
        if p50 is None:  # a scale break: the zone is not a few weeks after the target but up to 2 years on
            parts.append(f'<path class="break" d="M{left + 4:.1f} 32 L{left + 10:.1f} 14 M{left + 9:.1f} 32 '
                         f'L{left + 15:.1f} 14"/>')
        if p50 is None:
            parts.append(top_label("finish beyond 2 years", left, right))
        else:
            parts.append(top_label(f"likely {p50.isoformat()}, maybe beyond 2 years", left, right))
    else:
        x0, x1 = x(p50), x(p85)
        late = mark_late and target is not None and p50 > target
        cls = "finish late" if late else "finish"
        if x1 - x0 < 6:
            mid = min(max((x0 + x1) / 2, pad + 3), right - 3)
            parts.append(f'<line class="finish-tick" x1="{mid:.1f}" y1="14.0" x2="{mid:.1f}" y2="36.0"/>')
            parts.append(top_label(f"likely done {p50.isoformat()}", mid, mid))
        else:
            parts.append(f'<rect class="{cls}" x="{x0:.1f}" y="16.0" width="{x1 - x0:.1f}" height="14.0"/>')
            parts.append(top_label(f"likely {p50.isoformat()} · almost certainly {p85.isoformat()}", x0, x1))
    near = target is not None and (target <= today or x(target) - 40 < pad + 64)
    if target is not None:
        tx = x(target)
        parts.append(f'<line class="target" x1="{tx:.1f}" y1="12.0" x2="{tx:.1f}" y2="38.0"/>')
    if near:  # target on or near today: one label so the two dates cannot overlap
        parts.append(text(pad, 52.0, "start", f"{today.isoformat()} · target {target.isoformat()}"))
    else:
        parts.append(text(pad, 52.0, "start", today.isoformat()))
        if target is not None:
            parts.append(text(min(max(x(target), 40), width - 40), 52.0, "middle", target.isoformat()))
    return _svg("fbar", width, height, label, "".join(parts))


def burnup_chart(*, label: str, weeks: Sequence[str], done: Sequence[float], scope: Sequence[float],
                 width: int = 480, height: int = 140) -> str:
    n = min(len(weeks), len(done), len(scope))
    done = [max(float(v), 0.0) if _fin(v) is not None else v for v in done]
    scope = [max(float(v), 0.0) if _fin(v) is not None else v for v in scope]
    idx = [i for i in range(n) if _fin(done[i]) is not None and _fin(scope[i]) is not None]
    if not idx:
        return _svg("burnup", width, height, label, "", empty=True)
    left, right, top, bottom = 32, 8, 8, 20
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
    first, last = escape(weeks[idx[0]]), escape(weeks[idx[-1]])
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
        ly_s = max(sy - 6, top + 4)
        ly_d = max(dy + 14, ly_s + 12)
        body += (f'<text class="axis-label end-label" x="{sx - 4:.1f}" y="{_n(ly_s, 0, height)}" '
                 f'text-anchor="end">scope {float(scope[idx[-1]]):g}</text>'
                 f'<text class="axis-label end-label" x="{dx - 4:.1f}" y="{_n(min(ly_d, top + ph - 2), 0, height)}" '
                 f'text-anchor="end">done {float(done[idx[-1]]):g}</text>')
    return _svg("burnup", width, height, label, body)


def obs_chart(values: Sequence[float | None], *, label: str, status: str = "grey",
              band: tuple[float | None, float | None] | None = None, threshold: float | None = None,
              rating: bool = False, slots: int = 12, width: int = 400, height: int = 64) -> str:
    """One observation-sheet row: the last `slots` periods in fixed columns, over zone tints. Inside the
    normal range (`band`) the sheet stays clear; outside it is tinted amber-soft; past `threshold` red-soft.
    `rating` draws a 0-2 health-check scale (0 red zone, 1 amber zone, 2 clear)."""
    vals = [_fin(v) for v in values][-slots:]
    vals = [None] * (slots - len(vals)) + vals
    pts = [(i, v) for i, v in enumerate(vals) if v is not None]
    status = status if status in _STATUSES else "grey"
    lo, hi = (_fin(band[0]), _fin(band[1])) if band else (None, None)
    thr = _fin(threshold)
    if rating:
        d0, d1 = -0.3, 2.3
    else:
        nums = [v for _, v in pts] + [x for x in (lo, hi, thr) if x is not None]
        if not nums:
            return _svg("obs", width, height, label, "", empty=True)
        a, b = min(nums), max(nums)
        span = (b - a) or max(abs(b), 1.0)
        d0, d1 = a - span * 0.15, b + span * 0.15
        if a >= 0:
            d0 = max(d0, -span * 0.05)

    def y(v: float) -> float:
        return height - 6 - (v - d0) / (d1 - d0) * (height - 12)

    def x(i: int) -> float:
        return (i + 0.5) * width / slots

    body = []
    if rating:
        body.append(f'<rect class="z-trig" x="0" y="{y(0.5):.1f}" width="{width}" height="{height - y(0.5):.1f}"/>')
        body.append(f'<rect class="z-watch" x="0" y="{y(1.5):.1f}" width="{width}" height="{y(0.5) - y(1.5):.1f}"/>')
    else:
        if hi is not None and y(hi) > 0:
            body.append(f'<rect class="z-watch" x="0" y="0" width="{width}" height="{y(hi):.1f}"/>')
        if lo is not None and y(lo) < height:
            body.append(f'<rect class="z-watch" x="0" y="{y(lo):.1f}" width="{width}" height="{height - y(lo):.1f}"/>')
        if thr is not None:
            ty = min(max(y(thr), 0.0), float(height))
            body.append(f'<rect class="z-trig" x="0" y="0" width="{width}" height="{ty:.1f}"/>')
            body.append(f'<line class="thr" x1="0" x2="{width}" y1="{ty:.1f}" y2="{ty:.1f}"/>')
    for i in range(1, slots):
        body.append(f'<line class="col" x1="{i * width / slots:.1f}" x2="{i * width / slots:.1f}" y1="0" y2="{height}"/>')
    if len(pts) > 1:
        body.append('<polyline class="ln" points="' + " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in pts) + '"/>')
    for k, (i, v) in enumerate(pts):
        last = k == len(pts) - 1
        body.append(f'<circle class="{"pt last " + status if last else "pt"}" cx="{x(i):.1f}" cy="{y(v):.1f}" '
                    f'r="{5 if last else 3}"/>')
    return _svg("obs", width, height, label, "".join(body))
