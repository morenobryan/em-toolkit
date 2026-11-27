import pytest

from em.plan.rng import Mulberry32
from em.plan.sim import (
    ByDateSim,
    amount_percentiles,
    band,
    chance_within,
    cut_chance,
    finish_percentiles,
    item_chances,
    simulate_by_date,
    simulate_scope,
)


def test_mulberry32_known_sequence():
    r = Mulberry32(1)
    assert [r.next_float() for _ in range(3)] == [
        0.6270739405881613,
        0.002735721180215478,
        0.5274470399599522,
    ]


def test_randint_is_floor_of_float():
    a, b = Mulberry32(7), Mulberry32(7)
    for _ in range(20):
        assert a.randint(5) == int(b.next_float() * 5)


def test_scope_no_growth_constant_throughput():
    sim = simulate_scope(10, [2], [], [], trials=50, seed=1, horizon=104)
    assert sim.finish_weeks == [5] * 50
    assert chance_within(sim, 4) == 0.0
    assert chance_within(sim, 5) == 1.0
    assert sim.added_mean == 0.0


def test_scope_growth_delays_finish():
    sim = simulate_scope(10, [2], [1], [], trials=20, seed=1, horizon=104)
    assert sim.finish_weeks == [10] * 20
    assert sim.added_mean == 10.0


def test_growth_mult_scales_adds():
    sim = simulate_scope(10, [2], [1], [], trials=5, seed=1, horizon=104, growth_mult=0.0)
    assert sim.finish_weeks == [5] * 5


def test_stalled_team_hits_horizon():
    sim = simulate_scope(10, [0], [], [], trials=10, seed=1, horizon=20)
    assert sim.finish_weeks == [None] * 10
    assert finish_percentiles(sim) == (None, None, None)
    assert chance_within(sim, 20) == 0.0


def test_zero_remaining_finishes_now():
    sim = simulate_scope(0, [2], [1], [], trials=5, seed=1, horizon=20)
    assert sim.finish_weeks == [0] * 5
    assert chance_within(sim, 0) == 1.0


def test_empty_done_samples_raises():
    with pytest.raises(ValueError):
        simulate_scope(10, [], [], [], trials=5, seed=1, horizon=20)


def test_ratios_scale_done():
    sim = simulate_scope(4, [2], [], [0.5] * 3, trials=10, seed=1, horizon=20)
    assert sim.finish_weeks == [4] * 10


def test_draw_order_done_then_add_one_stream():
    # Reproduce by hand: one stream, done index first, then add index, per week.
    done_s, add_s = [1.0, 3.0], [0.0, 2.0]
    r = Mulberry32(42)
    expected = []
    for _ in range(30):
        rem, finish = 6.0, None
        for w in range(15):
            d = done_s[r.randint(2)]
            a = add_s[r.randint(2)]
            rem = rem - d + a
            if rem <= 0:
                finish = w + 1
                break
        expected.append(finish)
    sim = simulate_scope(6, done_s, add_s, [], trials=30, seed=42, horizon=15)
    assert sim.finish_weeks == expected


def test_percentiles_nearest_rank_none_last():
    from em.plan.sim import ScopeSim

    sim = ScopeSim(finish_weeks=[1, 2, 3, 4, 5, 6, 7, 8, 9, None], added_mean=0.0)
    assert finish_percentiles(sim) == (5, 9, None)
    sim = ScopeSim(finish_weeks=list(range(100, 0, -1)), added_mean=0.0)
    assert finish_percentiles(sim) == (50, 85, 95)


def test_by_date_sums_and_growth():
    sim = simulate_by_date(10, [2], [1], [], weeks=3, trials=4, seed=1)
    assert sim.done == [6.0] * 4
    assert sim.growth == [0.3] * 4
    zero = simulate_by_date(0, [2], [1], [], weeks=3, trials=2, seed=1)
    assert zero.growth == [0.0, 0.0]


def test_by_date_ratios_and_growth_mult():
    sim = simulate_by_date(
        10, [2], [1], [0.5], weeks=2, trials=1, seed=1, growth_mult=2.0
    )
    assert sim.done == [3.0]
    assert sim.growth == [0.4]


def test_item_chances_and_cut_with_growth():
    sim = ByDateSim(done=[10, 10], growth=[0.0, 1.0])
    assert item_chances(sim, [3, 3, 3]) == [1.0, 0.5, 0.5]
    assert cut_chance(sim, [3, 3, 3], 2) == 0.5
    assert cut_chance(sim, [3, 3, 3], 0) == 1.0


def test_amount_percentiles():
    sim = ByDateSim(done=[float(i) for i in range(100, 0, -1)], growth=[0.0] * 100)
    assert amount_percentiles(sim) == (15.0, 50.0)


def test_band():
    assert band(0.85, 0.85, 0.40) == "will"
    assert band(0.84, 0.85, 0.40) == "coin"
    assert band(0.40, 0.85, 0.40) == "coin"
    assert band(0.39, 0.85, 0.40) == "wont"


def test_same_seed_same_result():
    a = simulate_scope(30, [1, 3, 5], [0, 1], [], trials=200, seed=9, horizon=52)
    b = simulate_scope(30, [1, 3, 5], [0, 1], [], trials=200, seed=9, horizon=52)
    assert a == b
    c = simulate_scope(30, [1, 3, 5], [0, 1], [], trials=200, seed=10, horizon=52)
    assert a != c
