"""em.charts: deterministic inline-SVG status marks and charts."""

from __future__ import annotations

import math
import re
from datetime import date

import pytest

from em.charts import burnup_chart, forecast_bar, range_strip, status_mark, trend_chart

VB = re.compile(r'viewBox="0 0 ([\d.]+) ([\d.]+)"')
_X = re.compile(r'\b(?:x|x1|x2|cx)="(-?[\d.]+)"')
_Y = re.compile(r'\b(?:y|y1|y2|cy)="(-?[\d.]+)"')
_PTS = re.compile(r'points="([^"]*)"')


def _coords_inside(svg: str) -> bool:
    w, h = (float(v) for v in VB.search(svg).groups())
    xs = [float(v) for v in _X.findall(svg)]
    ys = [float(v) for v in _Y.findall(svg)]
    for pts in _PTS.findall(svg):
        for pair in pts.split():
            x, y = pair.split(",")
            xs.append(float(x))
            ys.append(float(y))
    return all(0 <= x <= w for x in xs) and all(0 <= y <= h for y in ys)


def test_status_marks_are_distinct_hidden_svgs():
    marks = {c: status_mark(c) for c in ("red", "yellow", "green", "grey")}
    assert len(set(marks.values())) == 4
    assert all('aria-hidden="true"' in m and m.startswith('<svg class="mark"') for m in marks.values())
    assert "stroke-dasharray" in marks["grey"]
    with pytest.raises(ValueError):
        status_mark("blue")


def test_trend_all_none_is_no_data():
    for vals in ([], [None, None]):
        svg = trend_chart(vals, label="x")
        assert 'aria-label="x: no data"' in svg and "<polyline" not in svg and "<circle" not in svg


def test_trend_one_point_is_one_dot():
    svg = trend_chart([3.0], label="x", status="red")
    assert svg.count("<circle") == 1 and 'class="last red"' in svg and "<polyline" not in svg


def test_trend_all_equal_is_flat_and_centred():
    svg = trend_chart([5.0] * 6, label="x")
    ys = {float(y) for y in re.findall(r",([\d.]+)", svg.split('points="')[1].split('"')[0])}
    assert len(ys) == 1 and _coords_inside(svg)


def test_trend_none_breaks_the_line():
    assert trend_chart([1.0, 2.0, None, 3.0, 4.0], label="x").count("<polyline") == 2


def test_trend_non_finite_values_are_gaps():
    svg = trend_chart([1.0, math.nan, 2.0, math.inf, 3.0], label="x")
    assert "nan" not in svg.lower() and "inf" not in svg.lower() and _coords_inside(svg)


def test_trend_negative_and_huge_values_stay_inside():
    for vals in ([-5.0, -1.0, -3.0], [1e12, 2e12, 5e11]):
        svg = trend_chart(vals, label="x", band=(None, vals[0]), threshold=vals[1])
        assert _coords_inside(svg) and "e+" not in svg


def test_trend_band_threshold_and_slots():
    svg = trend_chart([2.0, 3.0], label="x", band=(1.0, 4.0), threshold=3.5, slots=12)
    assert '<rect class="band"' in svg and '<line class="threshold"' in svg


def test_trend_fixed_domain():
    a = trend_chart([0.5], label="x", domain=(0.0, 1.0), height=56)
    assert 'cy="28.0"' in a  # 0.5 on a 0-1 domain, 6px padding top/bottom, sits mid-height


def test_trend_lone_interior_point_is_a_dot():
    svg = trend_chart([1.0, 2.0, None, 3.0, None, 4.0, 5.0], label="x")
    assert 'class="pt"' in svg and svg.count("<polyline") == 2


def test_strip_bands_ours_and_tick():
    svg = range_strip(label="Cycle time", ours=7.5, bands=[(3.1, 5.6, 1)], tick=3.1, ours_status="red")
    assert '<rect class="r1"' in svg and '<line class="tick"' in svg and 'class="ours red"' in svg
    assert '<rect class="track"' in svg and '<circle class="ours red"' in svg
    assert '<line class="link"' in svg  # ours is outside the band: a connector shows the gap
    assert _coords_inside(svg)


def test_strip_no_connector_inside_band_and_dot_for_zero_width_range():
    inside = range_strip(label="x", ours=4.0, bands=[(3.0, 5.0, 2)])
    assert 'class="link"' not in inside
    zero = range_strip(label="x", ours=0.0, bands=[(0.0, 0.0, 2)], tick=0.0)
    assert '<circle class="r2"' in zero and '<rect class="r2"' not in zero and _coords_inside(zero)


def test_strip_open_ended_bands_reach_the_edges():
    svg = range_strip(label="x", ours=3.0, bands=[(None, 0.23, 1), (0.23, 1, 2), (1, 5, 3), (5, None, 4)])
    assert svg.count('<rect class="r') == 4 and _coords_inside(svg)


def test_strip_without_ours_or_values():
    assert 'class="ours' not in range_strip(label="x", ours=None, bands=[(1, 2, 1)])
    assert 'aria-label="x: no data"' in range_strip(label="x", ours=None, bands=[])


def test_forecast_bar_band_and_target():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 15),
                       p50=date(2027, 1, 8), p85=date(2027, 2, 1))
    assert '<rect class="finish"' in svg and '<line class="target"' in svg
    assert "2026-11-30" in svg and "2027-01-15" in svg and _coords_inside(svg)


def test_forecast_bar_beyond_and_no_target():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=None, p50=date(2027, 3, 1), p85=None)
    assert 'class="finish beyond"' in svg and "maybe beyond 2 years" in svg and '<line class="target"' not in svg
    assert "finish beyond 2 years" in forecast_bar(label="f", today=date(2026, 11, 30), target=None, p50=None, p85=None)


def test_burnup_lines_and_gap():
    svg = burnup_chart(label="b", weeks=["2026-W40", "2026-W41", "2026-W42"], done=[1, 3, 3], scope=[4, 5, 7])
    assert all(s in svg for s in ('class="gap"', 'class="scope"', 'class="done"', ">W40<", ">W42<"))
    assert _coords_inside(svg)


def test_burnup_empty_and_single_week():
    assert 'aria-label="b: no data"' in burnup_chart(label="b", weeks=[], done=[], scope=[])
    one = burnup_chart(label="b", weeks=["2026-W40"], done=[1], scope=[4])
    assert one.count("<circle") == 2 and "<polyline" not in one


def test_labels_are_escaped():
    for svg in (trend_chart([1.0], label='A & <B> "c"'),
                range_strip(label='A & <B> "c"', ours=1.0, bands=[(0, 2, 1)])):
        assert 'aria-label="A &amp; &lt;B&gt; &quot;c&quot;"' in svg and "<B>" not in svg


def test_chart_css_keeps_svgs_inside():
    from em.render import CSS
    assert "svg.chart{display:block;max-width:100%" in CSS


def test_charts_are_deterministic():
    args = {"label": "x", "band": (1.0, 4.0)}
    assert trend_chart([1.0, 2.0, None, 3.0], **args) == trend_chart([1.0, 2.0, None, 3.0], **args)


def test_forecast_bar_target_not_after_today_has_no_colliding_labels():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2026, 11, 20),
                       p50=date(2026, 12, 10), p85=date(2026, 12, 20))
    assert svg.count("2026-11-30") == 1 and "today" not in svg and ">target 2026-11-20<" in svg and _coords_inside(svg)


def test_forecast_bar_p85_without_p50_still_draws_the_finish():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=None, p50=None, p85=date(2027, 1, 8))
    assert 'class="finish-tick"' in svg and _coords_inside(svg)


def _w(svg: str, cls: str) -> float:
    return float(re.search(rf'<rect class="{cls}"[^>]*width="([\d.]+)"', svg).group(1))


def test_forecast_bar_beyond_shows_zone_label_and_target():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 15), p50=None, p85=None)
    assert 'class="finish beyond"' in svg and "finish beyond 2 years" in svg
    assert '<line class="target"' in svg and "2027-01-15" in svg and _coords_inside(svg)
    assert _w(svg, "finish beyond") > 100


def test_forecast_bar_p50_only_label():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 15), p50=date(2027, 2, 1), p85=None)
    assert "likely 2027-02-01, maybe beyond 2 years" in svg and _coords_inside(svg)


def test_forecast_bar_zero_spread_marker():
    d = date(2027, 1, 8)
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 15), p50=d, p85=d)
    assert '<line class="finish-tick"' in svg and "likely done 2027-01-08" in svg and _coords_inside(svg)


def test_forecast_bar_finish_past_target_is_darker():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 1),
                       p50=date(2027, 1, 20), p85=date(2027, 2, 20))
    assert 'class="finish late"' in svg and _coords_inside(svg)
    ok = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 3, 1),
                      p50=date(2027, 1, 20), p85=date(2027, 2, 20))
    assert 'class="finish late"' not in ok and 'class="finish"' in ok


def test_trend_bridge_joins_sparse_points():
    vals = [0.5, None, None, 0.4, None, 0.3]
    plain = trend_chart(vals, label="x", slots=6)
    bridged = trend_chart(vals, label="x", slots=6, bridge=True, rules=True, domain=(0, 1))
    assert "<polyline" not in plain and 'class="line bridge"' in bridged and "bridge" not in plain
    pts = re.search(r'class="line bridge" points="([^"]+)"', bridged).group(1).split()
    assert len(pts) == 3 and 'class="rule"' in bridged and _coords_inside(bridged)


def test_burnup_clamps_negative_scope():
    svg = burnup_chart(label="b", weeks=["a", "b", "c"], done=[-1, 2, 3], scope=[-2, 4, 1])
    assert _coords_inside(svg) and "-" not in re.search(r'<polyline class="scope" points="([^"]+)"', svg).group(1)


def test_burnup_labels_its_line_ends_and_zero():
    svg = burnup_chart(label="b", weeks=["2026-W40", "2026-W41", "2026-W42"], done=[1, 3, 3], scope=[4, 5, 7])
    assert ">scope 7<" in svg and ">done 3<" in svg and ">0<" in svg and _coords_inside(svg)


def test_forecast_bar_full_scope_is_a_lighter_second_range_under_the_main_one():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 15), name="MVP",
                       p50=date(2027, 1, 8), p85=date(2027, 1, 20),
                       full=(date(2027, 2, 22), date(2027, 3, 20)))
    assert 'class="finish"' in svg and 'class="finish full"' in svg and ">MVP likely 2027-01-08" in svg
    assert ">full scope: likely 2027-02-22 · almost certainly 2027-03-20<" in svg and _coords_inside(svg)
    assert 'viewBox="0 0 480 96"' in svg
    assert "full" not in forecast_bar(label="f", today=date(2026, 11, 30), target=None,
                                      p50=date(2027, 1, 8), p85=date(2027, 1, 20)).replace("finish", "")


def test_forecast_bar_full_scope_beyond_and_tick():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 15), name="MVP",
                       p50=date(2027, 1, 8), p85=date(2027, 1, 8), full=(None, None))
    assert "full scope: beyond 2 years" in svg and 'class="finish-tick"' in svg and _coords_inside(svg)


def test_burnup_end_labels_sit_right_of_the_lines_and_apart():
    svg = burnup_chart(label="b", weeks=["2026-W40", "2026-W41", "2026-W42"], done=[1, 3, 3], scope=[4, 5, 7])
    line_end = float(re.search(r'<polyline class="done" points="[^"]*?([\d.]+),[\d.]+"/>', svg).group(1))
    labels = re.findall(r'class="axis-label end-label" x="([\d.]+)" y="([\d.]+)" text-anchor="start">(\w+)', svg)
    assert len(labels) == 2 and all(float(x) > line_end for x, _, _ in labels)
    ys = {w: float(y) for _, y, w in labels}
    assert ys["done"] - ys["scope"] >= 12


def test_forecast_bar_target_is_always_labelled_and_drawn_apart_from_the_finish_ticks():
    far = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 4, 15),
                       p50=date(2027, 4, 1), p85=date(2027, 4, 20))
    assert ">target 2027-04-15<" in far and 'stroke-dasharray="4 3"' in far and "target-cap" not in far
    assert re.search(r'<path class="target" d="M[\d.]+ 12.0 H', far)  # the cap above the bar
    near = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2026, 12, 10),
                        p50=date(2027, 1, 8), p85=date(2027, 1, 20))
    assert ">target 2026-12-10<" in near and "· target" not in near and _coords_inside(far) and _coords_inside(near)


def test_forecast_bar_full_scope_has_its_own_lane_on_the_same_axis():
    svg = forecast_bar(label="f", today=date(2026, 11, 30), target=date(2027, 1, 15), name="MVP",
                       p50=date(2027, 1, 8), p85=date(2027, 1, 20), full=(date(2027, 2, 22), date(2027, 3, 20)))
    axis_y = float(re.search(r'<line class="axis"[^>]* y1="([\d.]+)"', svg).group(1))
    full = re.search(r'<rect class="finish full"[^>]* y="([\d.]+)" [^>]*height="([\d.]+)"', svg)
    main = re.search(r'<rect class="finish"[^>]* y="([\d.]+)" [^>]*height="([\d.]+)"', svg)
    assert full.group(2) == main.group(2) == "14.0"  # same bar height
    assert float(main.group(1)) < float(full.group(1)) < axis_y  # both lanes above the one axis


def test_burnup_end_labels_carry_the_unit():
    svg = burnup_chart(label="b", weeks=["w1", "w2", "w3"], done=[1, 3, 71], scope=[4, 5, 117], unit="points")
    assert ">scope 117 points<" in svg and ">done 71 points<" in svg and _coords_inside(svg)
    assert ">done 1 point<" in burnup_chart(label="b", weeks=["w1", "w2"], done=[0, 1], scope=[4, 5], unit="points")
    ys = [float(y) for y in re.findall(r'class="axis-label end-label" x="[\d.]+" y="([\d.]+)"', svg)]
    assert abs(ys[0] - ys[1]) >= 22


def test_forecast_bar_near_target_label_clears_today_and_sits_by_its_tick():
    svg = forecast_bar(label="f", today=date(2026, 12, 7), target=date(2026, 12, 21),
                       p50=date(2027, 1, 8), p85=date(2027, 1, 20))
    xs = {m[1]: float(m[0]) for m in re.findall(r'<text class="axis-label" x="([\d.]+)"[^>]*>([^<]*)</text>', svg)}
    assert xs["2026-12-07"] == 8.0 and xs["target 2026-12-21"] > 8 + 9.2 * 10  # clear of today's label
    assert "· target" not in svg and _coords_inside(svg)
