"""Seeded Monte Carlo planning simulation.

Pure functions. The draw order is a contract the JavaScript copy on the planning
page must reproduce: per week, the done index first, then the add index, from one
Mulberry32 stream shared by all trials in order. No numpy, no ``random``.
"""

from dataclasses import dataclass
from typing import Literal

from em.plan.rng import Mulberry32


@dataclass(frozen=True)
class ScopeSim:
    finish_weeks: list[int | None]  # None: did not finish within the horizon
    added_mean: float


@dataclass(frozen=True)
class ByDateSim:
    done: list[float]
    growth: list[float]


def _week(r, done_samples, add_samples, ratios, w, growth_mult):
    ratio = ratios[w] if w < len(ratios) else 1.0
    done = done_samples[r.randint(len(done_samples))] * ratio
    add = add_samples[r.randint(len(add_samples))] * growth_mult
    return done, add


def simulate_scope(
    remaining: float,
    done_samples: list[float],
    add_samples: list[float],
    ratios: list[float],
    trials: int,
    seed: int,
    horizon: int,
    growth_mult: float = 1.0,
) -> ScopeSim:
    if not done_samples:
        raise ValueError("done_samples must not be empty")
    adds = add_samples or [0.0]
    r = Mulberry32(seed)
    finishes: list[int | None] = []
    added_total = 0.0
    for _ in range(trials):
        if remaining <= 0:
            finishes.append(0)
            continue
        rem = remaining
        finish: int | None = None
        for w in range(horizon):
            done, add = _week(r, done_samples, adds, ratios, w, growth_mult)
            added_total += add
            rem = rem - done + add
            if rem <= 0:
                finish = w + 1
                break
        finishes.append(finish)
    return ScopeSim(finishes, added_total / trials if trials else 0.0)


def chance_within(sim: ScopeSim, weeks: int) -> float:
    if not sim.finish_weeks:
        return 0.0
    hit = sum(1 for f in sim.finish_weeks if f is not None and f <= weeks)
    return hit / len(sim.finish_weeks)


def _rank(n: int, pct: int) -> int:
    """Nearest-rank index for an integer percentile (integer maths, no float error)."""
    return min(max((pct * n + 99) // 100, 1), n) - 1


def finish_percentiles(sim: ScopeSim) -> tuple[int | None, int | None, int | None]:
    if not sim.finish_weeks:
        return (None, None, None)
    ordered = sorted(
        sim.finish_weeks, key=lambda f: (f is None, 0 if f is None else f)
    )
    n = len(ordered)
    return (
        ordered[_rank(n, 50)],
        ordered[_rank(n, 85)],
        ordered[_rank(n, 95)],
    )


def simulate_by_date(
    initial_remaining: float,
    done_samples: list[float],
    add_samples: list[float],
    ratios: list[float],
    weeks: int,
    trials: int,
    seed: int,
    growth_mult: float = 1.0,
) -> ByDateSim:
    if not done_samples:
        raise ValueError("done_samples must not be empty")
    adds = add_samples or [0.0]
    r = Mulberry32(seed)
    dones: list[float] = []
    growths: list[float] = []
    for _ in range(trials):
        done_sum = 0.0
        added_sum = 0.0
        for w in range(weeks):
            done, add = _week(r, done_samples, adds, ratios, w, growth_mult)
            done_sum += done
            added_sum += add
        dones.append(done_sum)
        growths.append(added_sum / initial_remaining if initial_remaining > 0 else 0.0)
    return ByDateSim(dones, growths)


def _cumulative(sizes: list[float]) -> list[float]:
    out, total = [], 0.0
    for s in sizes:
        total += s
        out.append(total)
    return out


def _chance_at(sim: ByDateSim, cum: float) -> float:
    if not sim.done:
        return 0.0
    hit = sum(1 for d, g in zip(sim.done, sim.growth) if d >= cum * (1 + g))
    return hit / len(sim.done)


def item_chances(sim: ByDateSim, sizes: list[float]) -> list[float]:
    return [_chance_at(sim, c) for c in _cumulative(sizes)]


def cut_chance(sim: ByDateSim, sizes: list[float], n: int) -> float:
    if n <= 0:
        return 1.0
    return _chance_at(sim, _cumulative(sizes)[n - 1])


def amount_percentiles(sim: ByDateSim) -> tuple[float, float]:
    """(p85_amount, p50_amount): the 15th and 50th percentile of done."""
    if not sim.done:
        return (0.0, 0.0)
    ordered = sorted(sim.done)
    n = len(ordered)
    return (ordered[_rank(n, 15)], ordered[_rank(n, 50)])


def band(chance: float, high: float, low: float) -> Literal["will", "coin", "wont"]:
    if chance >= high:
        return "will"
    if chance >= low:
        return "coin"
    return "wont"
