from datetime import date
from pathlib import Path

import pytest

from em.config import Person, Ramp, load_catalogue
from em.metrics.engineers import compute_engineers
from em.team import fit_ramp_curve
from fixtures.synth import by_id, synth_config, synth_ctx

JOINER_CURVE = [2, 4, 6, 8, 10, 10]


def team_with_joiners(n: int, transfers: int = 0):
    people = [Person(id=f"vet{i}", name=f"Vet {i}", team_start=date(2020, 1, 1)) for i in range(3)]
    people += [Person(id=f"j{i}", name=f"J {i}", team_start=date(2025, 1, 1),
                      internal_transfer=i < transfers) for i in range(n)]
    return synth_config().model_copy(update={"people": people})


def completions_fixture(n_joiners: int = 4) -> list[tuple[str, date]]:
    out: list[tuple[str, date]] = [("vet0", date(2024, 12, 15))]  # earliest data
    for month in range(1, 8):
        for v in range(3):
            out += [(f"vet{v}", date(2025, month, 10))] * 10
    for i in range(n_joiners):
        for m, count in enumerate(JOINER_CURVE):
            out += [(f"j{i}", date(2025, 1 + m, 5))] * count
    out.append(("vet0", date(2025, 8, 20)))  # last completion >= 6 months after joiners start
    return out


def test_fit_ramp_curve_needs_four_joiners():
    assert fit_ramp_curve(team_with_joiners(3), completions_fixture(3)) is None


def test_fit_ramp_curve_values():
    curve = fit_ramp_curve(team_with_joiners(4), completions_fixture())
    assert curve == pytest.approx([0.2, 0.4, 0.6, 0.8, 1.0, 1.0])


def test_internal_transfers_are_not_joiners():
    assert fit_ramp_curve(team_with_joiners(4, transfers=1), completions_fixture()) is None


def test_fit_ramp_curve_no_completions():
    assert fit_ramp_curve(team_with_joiners(4), []) is None


def test_throughput_per_engineer_uses_effective_count():
    r = by_id(compute_engineers(synth_ctx()), period="2026-W45")
    assert r["team.throughput_per_engineer"].value == pytest.approx(6 / 4.475)
    assert r["team.effective_engineers"].value == pytest.approx(4.475)
    assert r["team.effective_engineers"].extras["curve"] == "assumed"


def test_fitted_curve_reported():
    ctx = synth_ctx()
    ctx.team.ramp = Ramp(curve="fitted", fitted=[0.2, 0.4, 0.6, 0.8, 1.0, 1.0])
    r = by_id(compute_engineers(ctx), period="2026-W45")
    assert r["team.effective_engineers"].extras["curve"] == "fitted"


def test_raw_points_not_cross_team_safe():
    c = load_catalogue(Path("config/metrics.yaml"))
    assert not c.get("estimation.points_completed").cross_team_safe
    assert not c.get("velocity.points").cross_team_safe
    for mid in ("team.throughput_per_engineer", "flow.cycle_time", "dora.lead_time",
                "commitment.say_do", "velocity.cv", "estimation.signal_strength"):
        assert c.get(mid).cross_team_safe


# ------------------------------------------------- discriminating fit_ramp_curve scenarios

EXPECTED = [0.2, 0.4, 0.6, 0.8, 1.0, 1.0]


def _p(pid: str, start: date, **kw) -> Person:
    return Person(id=pid, name=pid, team_start=start, **kw)


def _team(people: list[Person]):
    return synth_config().model_copy(update={"people": people})


def _monthly(pid: str, first_month: int, counts: list[int], day: int = 5) -> list[tuple[str, date]]:
    """`counts[k]` completions for `pid` in 2025 month `first_month + k`."""
    out: list[tuple[str, date]] = []
    for k, c in enumerate(counts):
        out += [(pid, date(2025, first_month + k, day))] * c
    return out


def _anchors() -> list[tuple[str, date]]:
    # earliest data before every joiner; last completion >= 6 months after them
    return [("vet0", date(2024, 12, 15)), ("vet0", date(2025, 8, 20))]


def test_fit_uses_median_across_heterogeneous_joiners():
    # Joiner counts per month are c * (m + 1) for c in 1, 2, 3, 4, 9; veterans do 60.
    # median = 3, mean = 3.8, min = 1, max = 9, so each wrong aggregate gives another curve.
    people = [_p(f"vet{i}", date(2020, 1, 1)) for i in range(3)]
    people += [_p(f"j{i}", date(2025, 1, 1)) for i in range(5)]
    comp = _anchors()
    for v in range(3):
        comp += _monthly(f"vet{v}", 1, [60] * 7, day=10)
    for i, c in enumerate([1, 2, 3, 4, 9]):
        comp += _monthly(f"j{i}", 1, [c * (m + 1) for m in range(6)])
    assert fit_ramp_curve(_team(people), comp) == pytest.approx(
        [0.05, 0.10, 0.15, 0.20, 0.25, 0.30])


def test_fit_caps_ratio_at_one():
    # Joiners out-produce veterans (20 vs 10) in months 4 and 5: ratio 2.0 is capped to 1.0.
    people = [_p(f"vet{i}", date(2020, 1, 1)) for i in range(3)]
    people += [_p(f"j{i}", date(2025, 1, 1)) for i in range(4)]
    comp = _anchors()
    for v in range(3):
        comp += _monthly(f"vet{v}", 1, [10] * 7, day=10)
    for i in range(4):
        comp += _monthly(f"j{i}", 1, [2, 4, 6, 8, 20, 20])
    assert fit_ramp_curve(_team(people), comp) == pytest.approx(EXPECTED)


def test_fit_skips_months_where_established_median_is_zero():
    # Veterans complete nothing in April 2025. January joiners' month 3 (April) and February
    # joiners' month 2 (April) are skipped; each curve month still has the other cohort.
    people = [_p(f"vet{i}", date(2020, 1, 1)) for i in range(3)]
    people += [_p(f"jan{i}", date(2025, 1, 1)) for i in range(2)]
    people += [_p(f"feb{i}", date(2025, 2, 1)) for i in range(2)]
    comp = _anchors()
    for v in range(3):
        comp += _monthly(f"vet{v}", 1, [10, 10, 10, 0, 10, 10, 10], day=10)
    for i in range(2):
        comp += _monthly(f"jan{i}", 1, [2, 4, 6, 8, 10, 10])
        comp += _monthly(f"feb{i}", 2, [2, 4, 6, 8, 10, 10])
    assert fit_ramp_curve(_team(people), comp) == pytest.approx(EXPECTED)


def test_fit_returns_none_when_every_month_has_zero_baseline():
    people = [_p("vet0", date(2020, 1, 1))] + [_p(f"j{i}", date(2025, 1, 1)) for i in range(4)]
    comp = _anchors()
    for i in range(4):
        comp += _monthly(f"j{i}", 1, [2, 4, 6, 8, 10, 10])
    assert fit_ramp_curve(_team(people), comp) is None


def test_fit_excludes_non_established_members_from_baseline():
    # Six internal transfers (not joiners) joined in January and do 100 a month; they are not
    # established until July. Established baseline is the two veterans at 10.
    people = [_p(f"vet{i}", date(2020, 1, 1)) for i in range(2)]
    people += [_p(f"tr{i}", date(2025, 1, 1), internal_transfer=True) for i in range(6)]
    people += [_p(f"j{i}", date(2025, 1, 1)) for i in range(4)]
    comp = _anchors()
    for v in range(2):
        comp += _monthly(f"vet{v}", 1, [10] * 7, day=10)
    for i in range(6):
        comp += _monthly(f"tr{i}", 1, [100] * 6, day=12)
    for i in range(4):
        comp += _monthly(f"j{i}", 1, [2, 4, 6, 8, 10, 10])
    assert fit_ramp_curve(_team(people), comp) == pytest.approx(EXPECTED)


def test_fit_baseline_is_median_not_mean():
    # Established completions per month: 1, 10, 10, 10, 69 -> median 10, mean 20.
    people = [_p(f"vet{i}", date(2020, 1, 1)) for i in range(5)]
    people += [_p(f"j{i}", date(2025, 1, 1)) for i in range(4)]
    comp = _anchors()
    for v, c in enumerate([1, 10, 10, 10, 69]):
        comp += _monthly(f"vet{v}", 1, [c] * 7, day=10)
    for i in range(4):
        comp += _monthly(f"j{i}", 1, [2, 4, 6, 8, 10, 10])
    assert fit_ramp_curve(_team(people), comp) == pytest.approx(EXPECTED)


def test_fit_ignores_departed_veterans_after_team_end():
    # Two veterans leave on 2025-02-01 and complete nothing afterwards; from February the only
    # established member is vet0. Counting leavers would make the baseline median 0.
    people = [_p("vet0", date(2020, 1, 1))]
    people += [_p(f"gone{i}", date(2020, 1, 1), team_end=date(2025, 2, 1)) for i in range(2)]
    people += [_p(f"j{i}", date(2025, 1, 1)) for i in range(4)]
    comp = _anchors()
    comp += _monthly("vet0", 1, [10] * 7, day=10)
    for i in range(2):
        comp += _monthly(f"gone{i}", 1, [10], day=10)
    for i in range(4):
        comp += _monthly(f"j{i}", 1, [2, 4, 6, 8, 10, 10])
    assert fit_ramp_curve(_team(people), comp) == pytest.approx(EXPECTED)


def test_zero_effective_engineers_gives_none_throughput():
    ctx = synth_ctx()
    ctx.team.people = []
    r = by_id(compute_engineers(ctx), period="2026-W45")
    assert r["team.effective_engineers"].value == 0
    assert r["team.throughput_per_engineer"].value is None
