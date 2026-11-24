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
