from datetime import UTC, date, datetime, timedelta

from em.compute import write_snapshots
from em.health.colour import (
    AreaColour,
    MetricColour,
    address_first,
    area_colour,
    metric_colour,
    overall,
)
from em.dashboard_config import Area, HealthConfig, MetricRef
from em.health.rows import latest_rows
from em.metrics.rows import MetricRow
from em.store.jsonl import JsonlStore

TODAY = date(2026, 11, 25)
BASE = datetime(2026, 1, 5, tzinfo=UTC)  # a Monday; week n starts BASE + (n-1) weeks


def week_start(period: str) -> datetime:
    return BASE + timedelta(weeks=int(period[1:]) - 1)


def row(period, value, *, metric="flow.cycle_time", status="ok", n=20, centre=None, upper=None,
        lower=None, signals=(), band=None, open_period=False, extras=None, kind="week",
        segment=None, team="core", scope="team", method_version=1):
    ex = dict(extras or {})
    if open_period:
        ex["open_period"] = True
    return MetricRow(
        metric_id=metric, team=team, scope=scope, segment=segment, period_kind=kind, period=period,
        period_start=week_start(period), value=value, n=n, coverage=1.0,
        method_version=method_version, data_as_of=BASE, computed_at=BASE, status=status, extras=ex,
        centre=centre, upper=upper, lower=lower, signals=list(signals), band=band,
    )


def hc_row(rating, trend, rated_on, period="W47", metric="health_check.fun"):
    return row(period, rating, metric=metric, n=1, extras={"trend": trend, "rated_on": rated_on})


def ref_lower(mid):
    return MetricRef(id=mid, direction="lower_better", role="signal")


def ref_higher(mid):
    return MetricRef(id=mid, direction="higher_better", role="signal")


def ref_band(mid, direction="lower_better"):
    return MetricRef(id=mid, direction=direction, role="band")


def ref_threshold(mid="followthrough.overdue_items"):
    return MetricRef(id=mid, direction="lower_better", role="threshold", red_above=5, yellow_above=0)


def ref_hc(mid):
    return MetricRef(id=mid, direction="higher_better", role="health_check")


def cfg(areas=None):
    return HealthConfig(areas=areas or [], health_check_topics=["Fun"])


# ------------------------------------------------------------------ metric colour: signal


def test_open_week_never_coloured():
    mc = metric_colour(ref_lower("flow.cycle_time"),
                       [row("W46", 3, centre=2, upper=4),
                        row("W47", 9, open_period=True, signals=["beyond_limit"])],
                       TODAY, cfg(), "days")
    assert mc.colour == "green" and mc.period == "W46"
    assert mc.reason == "Within normal range" and mc.value == 3 and mc.unit == "days" and mc.n == 20


def test_beyond_limit_wrong_side_red_right_side_green():
    red = metric_colour(ref_lower("flow.cycle_time"),
                        [row("W46", 9, centre=2, upper=4, signals=["beyond_limit"])], TODAY, cfg(), "days")
    assert red.colour == "red" and red.reason == "Beyond the upper limit (W46)"
    assert metric_colour(ref_higher("flow.throughput"),
                         [row("W46", 30, centre=6, upper=10, signals=["beyond_limit"])],
                         TODAY, cfg(), "items").colour == "green"
    low = metric_colour(ref_higher("flow.throughput"),
                        [row("W46", 1, centre=6, lower=2, signals=["beyond_limit"])], TODAY, cfg(), "items")
    assert low.colour == "red" and low.reason == "Beyond the lower limit (W46)"


def test_run_of_8_yellow_with_reason():
    rows = [row(f"W{i}", 1, centre=2) for i in range(30, 36)]  # right side
    rows += [row(f"W{i}", 3, centre=2) for i in range(36, 45)]  # 9 on the wrong side
    rows[-1] = row("W44", 3, centre=2, signals=["run_of_8"])
    mc = metric_colour(ref_lower("flow.cycle_time"), rows, TODAY, cfg(), "days")
    assert mc.colour == "yellow"
    assert mc.reason == "9 weeks in a row on the worse side of its usual level (W44)"


def test_near_limit_yellow_and_right_side_green():
    mc = metric_colour(ref_lower("flow.cycle_time"),
                       [row("W46", 3.8, centre=2, upper=4, signals=["3_of_4_near_limit"])], TODAY, cfg(), "days")
    assert mc.colour == "yellow" and mc.reason == "Close to the limit in 3 of the last 4 weeks (W46)"
    good = metric_colour(ref_lower("flow.cycle_time"),
                         [row("W46", 0.2, centre=2, lower=0.1, signals=["3_of_4_near_limit", "run_of_8"])],
                         TODAY, cfg(), "days")
    assert good.colour == "green"


def test_beyond_limit_beats_run():
    mc = metric_colour(ref_lower("flow.cycle_time"),
                       [row("W46", 9, centre=2, upper=4, signals=["run_of_8", "beyond_limit"])],
                       TODAY, cfg(), "days")
    assert mc.colour == "red"


def test_no_centre_signals_not_applicable():
    mc = metric_colour(ref_lower("flow.cycle_time"), [row("W46", 9, signals=["beyond_limit"])],
                       TODAY, cfg(), "days")
    assert mc.colour == "green"


def test_grey_statuses():
    def reason(r):
        mc = metric_colour(ref_lower("flow.cycle_time"), [r], TODAY, cfg(), "days")
        assert mc.colour == "grey"
        return mc.reason

    assert reason(row("W46", None, status="insufficient_data")) == "Too few periods yet to set a normal range"
    assert reason(row("W46", None, status="not_configured")) == "Not configured"
    assert reason(row("W46", 4, status="low_n", n=2, centre=2, signals=["beyond_limit"])) == "Too few events in the period to judge"
    assert reason(row("W46", None)) == "No data"
    empty = metric_colour(ref_lower("flow.cycle_time"), [], TODAY, cfg(), "days")
    assert (empty.colour, empty.reason, empty.period, empty.value, empty.n) == ("grey", "No data", None, None, 0)
    only_open = metric_colour(ref_lower("flow.cycle_time"), [row("W47", 3, open_period=True)], TODAY, cfg(), "days")
    assert only_open.colour == "grey" and only_open.reason == "No data"


# -------------------------------------------------------------------- band / threshold


def test_band_low_red_medium_yellow():
    ref = ref_band("dora.change_failure_rate")
    low = metric_colour(ref, [row("W46", 0.5, band="low")], TODAY, cfg(), "ratio")
    med = metric_colour(ref, [row("W46", 0.2, band="medium")], TODAY, cfg(), "ratio")
    high = metric_colour(ref, [row("W46", 0.1, band="high", centre=0.05, upper=0.08, signals=["beyond_limit"])],
                         TODAY, cfg(), "ratio")
    assert (low.colour, low.reason) == ("red", "Low DORA band")
    assert (med.colour, med.reason) == ("yellow", "Medium DORA band")
    assert high.colour == "green"


def test_band_missing_falls_back_to_signal():
    mc = metric_colour(ref_band("dora.recovery_time"),
                       [row("W46", 9, centre=2, upper=4, signals=["beyond_limit"])], TODAY, cfg(), "hours")
    assert mc.colour == "red" and mc.reason == "Beyond the upper limit (W46)"


def colours(values):
    return [metric_colour(ref_threshold(), [row("W46", v, metric="followthrough.overdue_items", n=int(v))],
                          TODAY, cfg(), "items").colour for v in values]


def test_threshold_followthrough():
    assert colours([0, 3, 6]) == ["green", "yellow", "red"]
    assert colours([1, 5]) == ["yellow", "yellow"]
    red = metric_colour(ref_threshold(), [row("W46", 6, metric="followthrough.overdue_items")], TODAY, cfg(), "items")
    assert red.reason == "6 items, above the red limit of 5"
    yel = metric_colour(ref_threshold(), [row("W46", 2, metric="followthrough.overdue_items")], TODAY, cfg(), "items")
    assert yel.reason == "2 items, above the yellow limit of 0"
    grn = metric_colour(ref_threshold(), [row("W46", 0, metric="followthrough.overdue_items")], TODAY, cfg(), "items")
    assert grn.reason == "Within normal range"


# ---------------------------------------------------------------------- health check


def test_health_check_green_down_is_yellow_and_old_is_grey():
    down = metric_colour(ref_hc("health_check.fun"), [hc_row(2, "down", rated_on="2026-11-20")],
                         date(2026, 11, 25), cfg(), "")
    assert down.colour == "yellow"
    assert down.reason == "Team rated green at the 2026-11-20 retro, trend ↓"
    old = metric_colour(ref_hc("health_check.fun"), [hc_row(2, "up", rated_on="2026-10-01")],
                        date(2026, 11, 25), cfg(), "")
    assert old.colour == "grey" and old.reason == "Not rated in the last 45 days"


def test_health_check_ratings_and_age_boundary():
    def mc(rating, trend, rated_on="2026-11-20"):
        return metric_colour(ref_hc("health_check.fun"), [hc_row(rating, trend, rated_on)], TODAY, cfg(), "")

    assert (mc(2, "up").colour, mc(2, "up").reason) == ("green", "Team rated green at the 2026-11-20 retro, trend ↑")
    assert (mc(1, "flat").colour, mc(1, "flat").reason) == ("yellow", "Team rated yellow at the 2026-11-20 retro, trend →")
    assert (mc(0, "up").colour, mc(0, "up").reason) == ("red", "Team rated red at the 2026-11-20 retro, trend ↑")
    assert mc(2, "flat", rated_on="2026-10-11").colour == "green"  # exactly 45 days
    assert mc(2, "flat", rated_on="2026-10-10").colour == "grey"  # 46 days


# --------------------------------------------------------------- first_seen / sparkline


def test_first_seen_is_start_of_current_colour_run():
    rows = [row("W40", 3, centre=2, upper=4),
            row("W41", 9, centre=2, upper=4, signals=["beyond_limit"]),
            row("W42", 3.5, centre=2, upper=4, signals=["3_of_4_near_limit"]),
            row("W43", 9, centre=2, upper=4, signals=["beyond_limit"]),
            row("W44", 10, centre=2, upper=4, signals=["beyond_limit"]),
            row("W45", 11, open_period=True, centre=2, upper=4, signals=["beyond_limit"])]
    mc = metric_colour(ref_lower("flow.cycle_time"), rows, TODAY, cfg(), "days")
    assert mc.colour == "red" and mc.period == "W44" and mc.first_seen == "W43"
    green = metric_colour(ref_lower("flow.cycle_time"), rows[:1], TODAY, cfg(), "days")
    assert green.first_seen is None


def test_health_check_walk_back_uses_each_rows_own_rated_on():
    # A2 failure 4: the October red is not "old" relative to its own retro, so the run started there.
    rows = [hc_row(2, "flat", "2026-09-01", period="W36"), hc_row(0, "flat", "2026-10-01", period="W40"),
            hc_row(0, "flat", "2026-11-20", period="W47")]
    mc = metric_colour(ref_hc("health_check.fun"), rows, TODAY, cfg(), "")
    assert (mc.colour, mc.period, mc.first_seen) == ("red", "W47", "W40")


def test_sparkline_last_12_closed_values():
    rows = [row(f"W{i}", float(i), centre=20) for i in range(1, 16)]
    rows[13] = row("W14", None)
    rows.append(row("W16", 99.0, open_period=True))
    mc = metric_colour(ref_lower("flow.cycle_time"), rows, TODAY, cfg(), "days")
    assert mc.sparkline == [4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, None, 15.0]


def test_metric_colour_carries_latest_limits_and_threshold():
    rows = [row("W40", 3, centre=5, upper=7, lower=1), row("W41", 4, centre=5, upper=8, lower=2)]
    mc = metric_colour(ref_lower("flow.cycle_time"), rows, TODAY, cfg(), "days")
    assert mc.limits == (2.0, 8.0) and mc.threshold is None
    t = metric_colour(ref_threshold(), [row("W47", 1, metric="followthrough.overdue_items")],
                      TODAY, cfg(), "items")
    assert t.threshold == 0
    only_red = MetricRef(id="followthrough.overdue_items", direction="lower_better", role="threshold", red_above=5)
    t2 = metric_colour(only_red, [row("W47", 1, metric="followthrough.overdue_items")], TODAY, cfg(), "items")
    assert t2.threshold == 5
    empty = metric_colour(ref_lower("flow.cycle_time"), [], TODAY, cfg(), "days")
    assert empty.limits == (None, None) and empty.threshold is None


# ---------------------------------------------------------------- area / overall / ranking


def m(colour, mid="x", first_seen=None, reason="r", period="W47"):
    return MetricColour(metric_id=mid, colour=colour, reason=reason, value=None, unit="", n=0,
                        period=period, first_seen=first_seen, sparkline=[])


def area(aid, order=1, weight=1.0):
    return Area(id=aid, name=aid.title(), order=order, weight=weight,
                metrics=[MetricRef(id="x", direction="lower_better", role="signal")])


def test_all_grey_area_is_grey_not_green():
    assert area_colour(area("a"), [m("grey"), m("grey")]).colour == "grey"
    assert area_colour(area("a"), [m("grey"), m("green")]).colour == "green"
    ac = area_colour(area("a", order=3), [m("green"), m("red"), m("yellow")])
    assert isinstance(ac, AreaColour)
    assert (ac.area_id, ac.name, ac.order, ac.colour, len(ac.metrics)) == ("a", "A", 3, "red", 3)


def a(colour, weight=1.0, first_seen_latest=False, order=None):
    aid = colour if colour != "red" else f"red_w{weight:g}" + ("_new" if first_seen_latest else "")
    if colour == "yellow":
        aid = f"yellow_w{weight:g}"
    fs = "W47" if first_seen_latest else "W40"
    return AreaColour(area_id=aid, name=aid, order=order or 0, colour=colour,
                      metrics=[m("green", "g"), m(colour, "worst", first_seen=fs, reason=f"{aid} reason")])


def test_overall_worst_of_with_counts():
    assert overall([a("red"), a("yellow"), a("green")]) == ("red", 1, 1)
    assert overall([a("yellow"), a("yellow"), a("green")]) == ("yellow", 0, 2)
    assert overall([a("green"), a("grey")]) == ("green", 0, 0)


def ranking_cfg(areas):
    return cfg([area(x.area_id, order=x.order, weight=w) for x, w in areas])


def test_address_first_ranking():
    entries = [a("yellow", weight=3, order=1), a("red", weight=1, order=2),
               a("red", weight=2, first_seen_latest=True, order=4), a("red", weight=2, order=3)]
    c = ranking_cfg(zip(entries, [3, 1, 2, 2]))
    ranked = address_first(entries, c)
    assert [x[1].area_id for x in ranked] == ["red_w2_new", "red_w2", "red_w1"] and len(ranked) == 3
    assert [x[0] for x in ranked] == [1, 2, 3]
    assert ranked[0][2].metric_id == "worst" and ranked[0][2].reason == "red_w2_new reason"


def test_address_first_ties_go_to_area_order_and_skips_green_grey():
    entries = [a("green", order=1), a("yellow", order=3), a("grey", order=2)]
    entries.append(AreaColour(area_id="y2", name="y2", order=2, colour="yellow",
                              metrics=[m("yellow", "first", first_seen="W40"),
                                       m("yellow", "second", first_seen="W40")]))
    c = cfg([area("green", 1), area("yellow_w1", 3), area("grey", 5), area("y2", 2)])
    ranked = address_first(entries, c)
    assert [x[1].area_id for x in ranked] == ["y2", "yellow_w1"]
    assert ranked[0][2].metric_id == "first"  # worst-metric ties go to health.yaml order


# -------------------------------------------------------------------------- latest_rows


def test_latest_rows_reads_snapshots_sorted_and_filtered(tmp_path):
    store = JsonlStore(tmp_path)
    rows = [
        row("W10", 3, metric="flow.cycle_time"),
        row("W2", 1, metric="flow.cycle_time"),  # earlier month partition
        row("W5", 2, metric="flow.cycle_time", team="other"),
        row("W5", 2, metric="flow.cycle_time", scope="person:x"),
        row("W6", 0.3, metric="flow.distribution", segment="feature"),
        row("W6", 0.9, metric="forecast.backtest_calibration", kind="window", segment="items"),
        row("W6", 0.7, metric="forecast.backtest_calibration", kind="window", segment="points"),
        row("W6", 0.1, metric="forecast.backtest_error", kind="window", segment="items"),
        row("W7", 2, metric="health_check.fun", extras={"trend": "up", "rated_on": "2026-02-16"}),
        row("W7", 4, metric="followthrough.overdue_items"),
    ]
    write_snapshots(store, rows)
    ids = ["flow.cycle_time", "flow.distribution", "forecast.backtest_calibration",
           "forecast.backtest_error", "health_check.fun", "followthrough.overdue_items", "missing"]
    got = latest_rows(store, "core", ids)
    assert set(got) == set(ids)
    assert [r.period for r in got["flow.cycle_time"]] == ["W2", "W10"]
    assert got["flow.distribution"] == []
    assert [(r.segment, r.value) for r in got["forecast.backtest_calibration"]] == [("items", 0.9)]
    assert got["forecast.backtest_error"] == []
    assert got["health_check.fun"][0].extras["rated_on"] == "2026-02-16"
    assert got["followthrough.overdue_items"][0].value == 4
    assert got["missing"] == []
    assert all(isinstance(r, MetricRow) for v in got.values() for r in v)


def test_latest_rows_keeps_only_current_method_version(tmp_path):
    store = JsonlStore(tmp_path)
    write_snapshots(store, [row("W3", 1, method_version=1), row("W3", 2, method_version=2),
                            row("W4", 5, method_version=2)])
    got = latest_rows(store, "core", ["flow.cycle_time"])["flow.cycle_time"]
    assert [(r.period, r.value) for r in got] == [("W3", 2), ("W4", 5)]


def test_latest_rows_empty_store(tmp_path):
    assert latest_rows(JsonlStore(tmp_path), "core", ["flow.cycle_time"]) == {"flow.cycle_time": []}


def test_address_first_recency_only_counts_metrics_of_the_area_colour():
    # Q8: a new yellow does not make a red area recent; a new red in a cycle metric does.
    old_red_new_yellow = AreaColour("a1", "A1", 1, "red", [m("red", "old", first_seen="W40"),
                                                         m("yellow", "new", first_seen="W47")])
    # same red and flagged counts as a1, so recency decides
    new_cycle_red = AreaColour("a2", "A2", 2, "red", [m("red", "cv", first_seen="cycle-9", period="cycle-9"),
                                                      m("yellow", "y", first_seen="W40")])
    ranked = address_first([old_red_new_yellow, new_cycle_red], cfg([area("a1", 1), area("a2", 2)]))
    assert [(x[1].area_id, x[2].metric_id) for x in ranked] == [("a2", "cv"), ("a1", "old")]


def test_followthrough_greys_when_not_updated_since_before_last_week():
    # A3(b): TODAY is in W47. A W46 row (last week) still colours; a W45 row is too old.
    def mc(period, mid="followthrough.overdue_items"):
        return metric_colour(ref_threshold(mid), [row(period, 3, metric=mid, n=3)], TODAY, cfg(), "items")

    assert mc("W46").colour == "yellow" and mc("W47").colour == "yellow"
    old = mc("W45")
    assert (old.colour, old.reason, old.first_seen) == ("grey", "Not updated since W45", None)
    assert mc("W45", "followthrough.stale_retro_tickets").colour == "grey"
    # Week-local boundary: a Berlin week starting Sunday 23:00 UTC is still that week.
    berlin = row("W46", 3, metric="followthrough.overdue_items", n=3)
    berlin = berlin.model_copy(update={"period_start": berlin.period_start - timedelta(hours=1)})
    assert metric_colour(ref_threshold(), [berlin], TODAY, cfg(), "items").colour == "yellow"
    # Other metrics never age out this way.
    sig = metric_colour(ref_lower("flow.cycle_time"), [row("W30", 3, centre=5)], TODAY, cfg(), "days")
    assert sig.colour == "green"


# ------------------------------------------------------------------- B: polish and Q4 pins


def test_signal_reasons_use_the_period_kind():
    def cyc(rows):
        return [r.model_copy(update={"period_kind": "cycle", "period": f"cycle-{r.period[1:]}"}) for r in rows]

    run = cyc([row(f"W{i}", 6, centre=5, signals=["run_of_8"]) for i in range(1, 10)])
    mc = metric_colour(ref_lower("velocity.cv"), run, TODAY, cfg(), "ratio")
    assert mc.reason == "9 cycles in a row on the worse side of its usual level (cycle-9)"
    near = cyc([row("W1", 6, centre=5, upper=7, signals=["3_of_4_near_limit"])])
    assert metric_colour(ref_lower("velocity.cv"), near, TODAY, cfg(), "ratio").reason == \
        "Close to the limit in 3 of the last 4 cycles (cycle-1)"
    weeks = [row(f"W{i}", 6, centre=5, signals=["run_of_8"]) for i in range(1, 9)]
    assert metric_colour(ref_lower("flow.cycle_time"), weeks, TODAY, cfg(), "days").reason == \
        "8 weeks in a row on the worse side of its usual level (W8)"


def test_threshold_reasons_are_plural_aware():
    def reason(v, unit="items", mid="followthrough.overdue_items"):
        return metric_colour(ref_threshold(mid), [row("W46", v, metric=mid, n=int(v))], TODAY, cfg(), unit).reason

    assert reason(1) == "1 item, above the yellow limit of 0"
    assert reason(3) == "3 items, above the yellow limit of 0"
    assert reason(6) == "6 items, above the red limit of 5"
    assert reason(1, "tickets", "followthrough.stale_retro_tickets") == "1 ticket, above the yellow limit of 0"
    assert "1 items" not in reason(1)


def test_q4_source_stale_is_grey_with_reason():
    mc = metric_colour(ref_lower("flow.cycle_time"), [row("W46", 4, status="source_stale", centre=2,
                                                           signals=["beyond_limit"])], TODAY, cfg(), "days")
    assert (mc.colour, mc.reason) == ("grey", "Source data is stale")


def test_non_ok_row_reason_from_extras():
    ref = MetricRef(id="plan.projects_at_risk", direction="lower_better", role="threshold",
                    red_above=1, yellow_above=0)
    r = row("W46", None, metric="plan.projects_at_risk", status="not_configured", n=0,
            extras={"reason": "No tracked projects"})
    mc = metric_colour(ref, [r], TODAY, cfg(), "projects")
    assert (mc.colour, mc.reason) == ("grey", "No tracked projects")
    # A non-string reason falls back to the status reason; an ok row ignores it.
    odd = row("W46", None, status="not_configured", extras={"reason": 3})
    assert metric_colour(ref_lower("flow.cycle_time"), [odd], TODAY, cfg(), "days").reason == "Not configured"
    ok = row("W46", 0, metric="plan.projects_at_risk", extras={"reason": "ignored"})
    assert metric_colour(ref, [ok], TODAY, cfg(), "projects").reason == "Within normal range"


def test_q4_overall_grey_when_every_area_is_grey_or_none():
    assert overall([a("grey"), a("grey")]) == ("grey", 0, 0)
    assert overall([]) == ("grey", 0, 0)



def test_address_first_puts_areas_with_more_wrong_before_recency_and_order():
    few = AreaColour("a1", "A1", 1, "red", [m("red", "one", first_seen="W47")])
    many = AreaColour("a2", "A2", 2, "red", [m("red", "r1", first_seen="W40"), m("red", "r2", first_seen="W41"),
                                             m("yellow", "y1", first_seen="W42")])
    ranked = address_first([few, many], cfg([area("a1", 1), area("a2", 2)]))
    assert [x[1].area_id for x in ranked] == ["a2", "a1"]
