from dataclasses import asdict
from pathlib import Path

import pytest

from em.compare.ranges import (
    AREAS, MetricComparison, compare_metric, company_weekly_median, direction_of, gap_size, round2,
)
from em.compare.values import COMPARED, TeamValue
from em.config import load_catalogue
from em.dashboard_config import load_health

ROOT = Path(__file__).resolve().parent.parent

M = "flow.cycle_time"
HI, LO = "higher_better", "lower_better"


def tv(value, metric=M, eligible=True, weekly=None, reason=None):
    return TeamValue(metric=metric, value=value, weeks_with_data=12, eligible=eligible, reason=reason,
                     weekly=weekly if weekly is not None else [])


def others_of(*values, metric=M):
    return [tv(v, metric) for v in values]


def cmp(ours, others, direction=LO, min_teams=5, our_weekly=(), company=(), metric=M):
    return compare_metric(metric, ours, others, direction, min_teams, list(our_weekly), list(company))


def test_round2():
    assert round2(3.149) == 3.1
    assert round2(0.04567) == 0.046
    assert round2(1234) == 1200
    assert round2(0) == 0
    assert round2(-3.149) == -3.1


def test_areas_in_compared_order():
    assert tuple(AREAS) == COMPARED


def test_real_health_directions():
    health = load_health(ROOT / "config" / "health.yaml", load_catalogue(ROOT / "config" / "metrics.yaml"))
    assert {m: direction_of(m, health) for m in COMPARED} == {
        "team.throughput_per_engineer": HI, "flow.cycle_time": LO,
        "dora.deploy_frequency": HI, "dora.change_failure_rate": LO, "dora.recovery_time": LO,
        "commitment.say_do": HI, "velocity.cv": LO,
        "estimation.signal_strength": HI,
        "pr.time_to_first_review": LO, "pr.time_to_merge": LO,
    }


def test_direction_of_uses_health_then_fallback():
    class H:  # minimal HealthConfig stand-in
        class A:
            class M:
                def __init__(self, i, d):
                    self.id, self.direction = i, d
            metrics = [M("flow.cycle_time", "lower_better"), M("dora.deploy_frequency", "higher_better")]
        areas = [A]
    assert direction_of("flow.cycle_time", H) == "lower_better"
    assert direction_of("dora.deploy_frequency", H) == "higher_better"
    assert direction_of("estimation.signal_strength", H) == "higher_better"
    assert direction_of("team.throughput_per_engineer", H) == "higher_better"
    with pytest.raises(KeyError):
        direction_of("nope", H)


def test_range_excludes_our_team():
    # our value is not in `others`; an ineligible other and a None-valued other do not count
    others = others_of(1, 2, 3, 4, 5) + [tv(100, eligible=False), tv(None)]
    c = cmp(tv(50), others)
    assert c.status == "ok" and c.n_teams == 5
    assert (c.p25, c.median, c.p75) == (2, 3, 4)
    assert c.metric == M and c.area == AREAS[M] and c.direction == LO and c.ours == 50
    assert c.text == ""


def test_min_teams_gate():
    c = cmp(tv(3), others_of(1, 2, 3, 4) + [tv(9, eligible=False)])
    assert c.status == "not_enough_teams"
    assert c.text == "fewer than 5 teams to compare"
    assert c.p25 is None and c.median is None and c.p75 is None
    assert c.n_teams is None and c.position is None and c.ours == 3
    assert cmp(tv(3), others_of(1, 2, 3, 4, 5)).status == "ok"
    assert cmp(tv(3), others_of(1, 2, 3, 4, 5), min_teams=6).text == "fewer than 6 teams to compare"


@pytest.mark.parametrize("direction,ours,expected", [
    (LO, 2.0, "within"), (LO, 4.0, "within"), (LO, 3.0, "within"),   # bounds inclusive
    (LO, 1.9, "better"), (LO, 4.1, "worse"),
    (HI, 1.9, "worse"), (HI, 4.1, "better"),
    (HI, 2.0, "within"), (HI, 4.0, "within"),
])
def test_position_direction_and_bounds_inclusive(direction, ours, expected):
    c = cmp(tv(ours), others_of(1, 2, 3, 4, 5), direction=direction)
    assert (c.p25, c.p75) == (2, 4)
    assert c.position == expected


def test_all_equal_values_within():
    c = cmp(tv(7.0), others_of(7, 7, 7, 7, 7))
    assert c.p25 == c.p75 == c.median == 7
    assert c.position == "within"
    assert cmp(tv(7.1), others_of(7, 7, 7, 7, 7)).position == "worse"
    assert cmp(tv(6.9), others_of(7, 7, 7, 7, 7)).position == "better"


def test_position_uses_displayed_bounds():
    # p75 = 3.16 is shown as 3.2: ours 3.18 is inside what the reader sees
    c = cmp(tv(3.18), others_of(1, 2, 3, 3.16, 3.16))
    assert c.p75 == 3.2 and c.position == "within"
    # Ruling C11 (revised): ours is judged at the same 2 s.f. grain as the bounds.
    # p75 = 3.14 is shown as 3.1: ours 3.12 also rounds to 3.1, so it is within
    c = cmp(tv(3.12), others_of(1, 2, 3, 3.14, 3.14))
    assert c.p75 == 3.1 and c.position == "within" and gap_size(c) == 0
    # ours 3.16 rounds to 3.2, above the shown 3.1
    c = cmp(tv(3.16), others_of(1, 2, 3, 3.14, 3.14))
    assert c.position == "worse" and gap_size(c) > 0


@pytest.mark.parametrize("value", [2.25, 0.1313, 0.93996, 12345.678, 0.0049951])
@pytest.mark.parametrize("direction", [LO, HI])
def test_identical_teams_within_at_values_not_representable_in_2sf(value, direction):
    c = cmp(tv(value), others_of(*[value] * 6), direction=direction)
    assert c.status == "ok" and c.position == "within" and gap_size(c) == 0
    assert c.ours == value  # the unrounded value is kept for display (C14)


def test_gap_size_uses_rounded_ours():
    c = cmp(tv(8.04), others_of(1, 2, 3, 4, 5), direction=LO)  # round2(8.04) = 8.0: 4 over iqr 2
    assert gap_size(c) == pytest.approx(2.0)


def test_min_teams_hard_floor_of_five():
    # a call with a lower min_teams still needs 5 teams (Ruling C18)
    c = cmp(tv(3), others_of(1, 2, 3, 4), min_teams=3)
    assert c.status == "not_enough_teams" and c.text == "fewer than 5 teams to compare"
    assert c.p25 is None and c.n_teams is None
    assert cmp(tv(3), others_of(1, 2, 3, 4, 5), min_teams=2).status == "ok"
    assert company_weekly_median([tv(1, weekly=[1.0] * 8) for _ in range(4)], 3, M) == [None] * 8


def test_gap_positive_exactly_when_worse():
    for direction in (LO, HI):
        for ours in (-5, 0, 1.9, 2, 3, 4, 4.1, 5, 9, 50):
            c = cmp(tv(ours), others_of(1, 2, 3, 4, 5), direction=direction)
            assert (gap_size(c) > 0) == (c.position == "worse"), (direction, ours)
    for ours in (3.18, 3.12, 3.2, 3.1, 3.14, 3.15, 3.16, 3.049, 3.051, 0.0, -3.16):  # around rounding edges
        c = cmp(tv(ours), others_of(1, 2, 3, 3.14, 3.14))
        assert (gap_size(c) > 0) == (c.position == "worse")


def test_not_comparable_when_ours_ineligible():
    c = cmp(tv(9.0, eligible=False, reason="no cycles"), others_of(1, 2, 3, 4, 5), our_weekly=[1, 2, 3, 4, 5, 6, 7, 8])
    assert c.status == "not_comparable"
    assert c.text == "not measured the same way"
    assert c.position is None and c.p25 is None and c.n_teams is None
    assert c.ours == 9.0


def test_no_data_when_ours_has_no_value():
    c = cmp(tv(None), others_of(1, 2, 3, 4, 5))
    assert c.status == "no_data" and c.position is None and c.ours is None


@pytest.mark.parametrize("series,expected", [
    ([10, 10, 10, 10, 11, 11, 11, 11], "flat"),     # +10% exactly is inside the band
    ([10, 10, 10, 10, 9, 9, 9, 9], "flat"),         # -10% exactly
    ([10, 10, 10, 10, 11.1, 11.1, 11.1, 11.1], "up"),
    ([10, 10, 10, 10, 8.9, 8.9, 8.9, 8.9], "down"),
    ([1, 2, 3, 4, 5, 6, 7, 8], "up"),              # mean(5..8) vs mean(1..4)
    ([5, 5, 5, 5, 5, 5, 5, 5, 5, 1, 1, 1], "down"),  # only the last 8 count
])
def test_trends_flat_band(series, expected):
    c = cmp(tv(5), others_of(1, 2, 3, 4, 5), our_weekly=series, company=series)
    assert c.our_trend == expected
    assert c.company_trend == expected


def test_trend_edge_cases():
    base = dict(ours=tv(5), others=others_of(1, 2, 3, 4, 5))
    # fewer than 8 entries: no trend, however clear the movement
    for n in (0, 4, 5, 6, 7):
        assert cmp(**base, our_weekly=[1] * (n - n // 2) + [9] * (n // 2)).our_trend is None
    # each half needs at least 2 non-null values
    assert cmp(**base, our_weekly=[None] * 4 + [1, 2, 3, 4]).our_trend is None
    assert cmp(**base, our_weekly=[1, None, None, None, 4, 4, 4, 4]).our_trend is None
    assert cmp(**base, our_weekly=[1, 1, 1, 1, 4, None, None, None]).our_trend is None
    assert cmp(**base, our_weekly=[1, 2, None, None, 4, 4, None, None]).our_trend == "up"
    # prior mean 0: no division; 0 -> 0 is flat, 0 -> nonzero follows the sign
    assert cmp(**base, our_weekly=[0] * 8).our_trend == "flat"
    assert cmp(**base, our_weekly=[0] * 4 + [1] * 4).our_trend == "up"
    assert cmp(**base, our_weekly=[0] * 4 + [-1] * 4).our_trend == "down"
    assert cmp(**base, our_weekly=[1] * 4 + [0] * 4).our_trend == "down"


def test_company_trend_only_when_ok_and_not_for_cycle_metrics():
    series = [1, 1, 1, 1, 5, 5, 5, 5]
    few = cmp(tv(3), others_of(1, 2), our_weekly=series, company=series)
    assert few.status == "not_enough_teams" and few.company_trend is None and few.our_trend == "up"
    cyc = "commitment.say_do"
    c = cmp(tv(0.8, cyc), others_of(0.5, 0.6, 0.7, 0.8, 0.9, metric=cyc), direction=HI, metric=cyc,
            our_weekly=series, company=series)
    assert c.status == "ok" and c.our_trend == "up" and c.company_trend is None


def test_company_weekly_median_index_wise_with_min_teams():
    others = [tv(1, weekly=[1, 2, None]), tv(1, weekly=[3, 4, 9]), tv(1, weekly=[5, 6, 9]),
              tv(1, weekly=[7, 8, 9]), tv(1, weekly=[9, 10, 9]), tv(1, weekly=[11, 12, 9]),
              tv(1, weekly=[100, 100, 100], eligible=False)]
    # index 2 has only five non-null values from eligible teams -> None at 6; ineligible team ignored
    assert company_weekly_median(others, 6, M) == [6, 7, None]
    assert company_weekly_median(others, 5, M) == [pytest.approx(6), pytest.approx(7), 9]
    assert company_weekly_median(others, 3, M) == company_weekly_median(others, 5, M)  # floor of 5 (C18)
    assert company_weekly_median([], 5, M) == []


def test_company_weekly_median_skips_valueless_others():
    others = [tv(1, weekly=[1, 1]) for _ in range(5)] + [tv(None, weekly=[9, 9])]
    assert company_weekly_median(others, 6, M) == [None, None]
    assert company_weekly_median(others, 5, M) == [1, 1]


def test_company_weekly_median_right_aligns_unequal_lengths():
    others = [tv(1, weekly=[1, 2]), tv(1, weekly=[2]), tv(1, weekly=[3, 4]), tv(1, weekly=[5, 6]),
              tv(1, weekly=[7, 8]), tv(1, weekly=[9, 10])]
    assert company_weekly_median(others, 6, M) == [None, 5]
    assert company_weekly_median(others, 5, M) == [5, 5]


def test_company_weekly_median_is_empty_for_cycle_metrics():
    cyc = [tv(0.8, "commitment.say_do", weekly=[0.7, 0.8, 0.9, 1.0] * 2) for _ in range(6)]
    assert company_weekly_median(cyc, 5, "commitment.say_do") == []
    vel = [tv(0.3, "velocity.cv", weekly=[0.3] * 8) for _ in range(6)]
    assert company_weekly_median(vel, 5, "velocity.cv") == []


def test_gap_size():
    c = cmp(tv(8), others_of(1, 2, 3, 4, 5), direction=LO)          # worse by 4 over iqr 2
    assert c.position == "worse" and gap_size(c) == pytest.approx(2.0)
    assert gap_size(cmp(tv(0), others_of(1, 2, 3, 4, 5), direction=LO)) == 0   # better
    assert gap_size(cmp(tv(3), others_of(1, 2, 3, 4, 5))) == 0                  # within
    low = cmp(tv(-2), others_of(1, 2, 3, 4, 5), direction=HI)       # worse below p25
    assert gap_size(low) == pytest.approx(2.0)
    eq = cmp(tv(8), others_of(5, 5, 5, 5, 5))                       # iqr 0 -> median*0.1 scale
    assert gap_size(eq) == pytest.approx(3 / 0.5)
    zero = cmp(tv(1), others_of(0, 0, 0, 0, 0))                     # scale floor 1e-9, no ZeroDivision
    assert gap_size(zero) == 10.0                                   # capped (Ruling C12)
    assert gap_size(cmp(tv(1), others_of(1, 2))) == 0               # no range


def _numbers(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _numbers(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _numbers(v)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        yield obj


def test_no_individual_team_value_in_output():
    planted = [1.2345, 2.3456, 3.4567, 4.5678, 5.6789, 6.7891, 7.8912]
    weekly = [[v + i * 0.001234 for i in range(8)] for v in planted]
    others = [tv(v, weekly=w) for v, w in zip(planted, weekly)]
    company = company_weekly_median(others, 5, M)
    c = cmp(tv(99.99), others, our_weekly=[9.87654] * 8, company=company)
    assert c.status == "ok" and c.n_teams == 7
    nums = set(_numbers(asdict(c)))
    leaked = [v for v in planted + [x for w in weekly for x in w] if v in nums]
    assert leaked == []
    assert isinstance(c, MetricComparison)
    assert c.company_trend in ("up", "down", "flat")  # only a direction leaves, not the series


def test_exactly_min_teams_exposes_only_rounded_quartiles_no_min_max():
    planted = [1.1111, 2.2222, 3.3333, 4.4444, 5.5555]   # min 1.1111 and max 5.5555
    c = cmp(tv(99.0), others_of(*planted))
    assert c.n_teams == 5
    nums = set(_numbers(asdict(c)))
    assert nums == {99.0, 5, c.p25, c.median, c.p75}
    assert (c.p25, c.median, c.p75) == (2.2, 3.3, 4.4)
    for extreme in (1.1111, 1.1, 5.5555, 5.6, 5.5):
        assert extreme not in nums
    assert not any(k in asdict(c) for k in ("min", "max", "values"))


def test_no_data_when_ours_has_no_value_and_is_not_eligible_for_lack_of_weeks():
    """Sweep M3: team_values marks a no-value metric "not enough weeks"; that is no data, not a config gap."""
    from em.compare.values import NOT_ENOUGH_WEEKS

    c = cmp(tv(None, eligible=False, reason=NOT_ENOUGH_WEEKS), others_of(1, 2, 3, 4, 5))
    assert c.status == "no_data"
    c = cmp(tv(None, eligible=False, reason="no cycles"), others_of(1, 2, 3, 4, 5))
    assert c.status == "not_comparable"  # a real config gap stays "not measured the same way"
