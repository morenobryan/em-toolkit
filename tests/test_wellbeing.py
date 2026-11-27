from datetime import UTC, date, datetime, time

import pytest

from em.compute import build_context, compute_team
from em.metrics.wellbeing import compute_wellbeing
from em.model import PrReview, PullRequest
from fixtures.synth import CATALOGUE, DATA_AS_OF, NOW, REPO, TEAM_ID, synth_ctx, synth_store

MID = "wellbeing.after_hours_share"


def utc(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


def mk_pr(n: int, author: str, created: str, merged: str | None = None) -> PullRequest:
    c = utc(created)
    return PullRequest(id=f"{REPO}#{n}", repo=REPO, number=n, author=author, title="t", body="", head_ref="h",
                       created_at=c, merged_at=utc(merged) if merged else None, additions=1, deletions=1,
                       linear_keys=["EXA-1"], updated_at=c, files=["a.py"])


def ctx_with_events(stamps, authors=None, holidays=(), reviews=()):
    """One PR per timestamp (created event only), by `authors[i]` (default a team member)."""
    ctx = synth_ctx()
    authors = authors or ["ada-synth"] * len(stamps)
    ctx.prs = [mk_pr(900 + i, a, s) for i, (s, a) in enumerate(zip(stamps, authors, strict=True))]
    ctx.reviews = list(reviews)
    ctx.holidays = tuple(holidays)
    return ctx


def row(rows, week):
    (r,) = [r for r in rows if r.period == week]
    return r


def test_after_hours_boundaries_local_time():
    # Berlin (CET): 07:59 local is after-hours, 08:00 is working, 19:00 is after-hours
    rows = compute_wellbeing(ctx_with_events(["2026-11-03T06:59:00Z", "2026-11-03T07:00:00Z",
                                              "2026-11-03T18:00:00Z"]))
    r = row(rows, "2026-W45")
    assert r.extras["after_hours"] == 2 and r.n == 3 and r.value == pytest.approx(2 / 3)
    assert r.coverage == 1.0 and r.metric_id == MID


@pytest.mark.parametrize("stamp,after", [("2026-11-03T06:59:00Z", 1), ("2026-11-03T07:00:00Z", 0),
                                         ("2026-11-03T17:59:00Z", 0), ("2026-11-03T18:00:00Z", 1)])
def test_each_boundary(stamp, after):
    assert row(compute_wellbeing(ctx_with_events([stamp])), "2026-W45").extras["after_hours"] == after


def test_weekend_and_holiday_count_as_after_hours():
    sat, hol = "2026-11-07T11:00:00Z", "2026-11-04T11:00:00Z"
    assert row(compute_wellbeing(ctx_with_events([sat, hol], holidays=[date(2026, 11, 4)])), "2026-W45").value == 1.0
    assert row(compute_wellbeing(ctx_with_events([sat, hol])), "2026-W45").value == 0.5


def test_dst_boundary():
    # 2026-10-25 switches CEST -> CET. Mon 10-26: 06:30Z = 07:30 CET (after-hours; it would be
    # 08:30 under CEST), 07:30Z = 08:30 CET (working). The week before, 06:30Z = 08:30 CEST (working).
    rows = compute_wellbeing(ctx_with_events(["2026-10-26T06:30:00Z", "2026-10-26T07:30:00Z",
                                              "2026-10-19T06:30:00Z"]))
    assert row(rows, "2026-W44").extras["after_hours"] == 1
    assert row(rows, "2026-W43").extras["after_hours"] == 0


def test_non_member_and_bot_excluded():
    rows = compute_wellbeing(ctx_with_events(
        ["2026-11-03T10:00:00Z"] * 3, authors=["outsider", "ci-bot[bot]", "ada-synth"]))
    assert row(rows, "2026-W45").n == 1


def test_reviews_counted_for_members_only():
    pr = mk_pr(1, "outsider", "2026-11-03T10:00:00Z")  # outsider's own PR events do not count
    def rv(i, who, ts):
        return PrReview(id=f"r{i}", pr_id=pr.id, author=who, state="APPROVED", submitted_at=utc(ts))
    ctx = ctx_with_events([], reviews=[rv(1, "Bo-Synth", "2026-11-03T20:00:00Z"), rv(2, "ci-bot[bot]", "2026-11-03T20:00:00Z"),
                                       rv(3, "outsider", "2026-11-03T20:00:00Z")])
    ctx.prs = [pr]
    r = row(compute_wellbeing(ctx), "2026-W45")
    assert (r.n, r.extras["after_hours"]) == (1, 1)


def test_events_bucketed_by_own_timestamp():
    ctx = synth_ctx()
    ctx.prs = [mk_pr(1, "ada-synth", "2026-11-06T18:00:00Z", merged="2026-11-09T09:00:00Z")]  # Fri 19:00 -> Mon 10:00
    ctx.reviews = []
    rows = compute_wellbeing(ctx)
    assert (row(rows, "2026-W45").n, row(rows, "2026-W45").value) == (1, 1.0)
    assert (row(rows, "2026-W46").n, row(rows, "2026-W46").value) == (1, 0.0)


def test_empty_week_emits_none_row():
    r = row(compute_wellbeing(ctx_with_events(["2026-11-03T10:00:00Z"])), "2026-W44")
    assert r.value is None and r.n == 0


def test_low_n_below_10():
    stamps = ["2026-11-03T10:00:00Z"] * 9
    assert row(compute_wellbeing(ctx_with_events(stamps)), "2026-W45").status == "low_n"
    assert row(compute_wellbeing(ctx_with_events(stamps + stamps[:1])), "2026-W45").status == "ok"


def test_in_compute_team_and_catalogued(tmp_path):
    ctx = build_context(synth_store(tmp_path), synth_ctx().team, synth_ctx().catalogue, NOW, DATA_AS_OF)
    assert any(r.metric_id == MID for r in compute_team(ctx))


def test_build_context_carries_holidays(tmp_path):
    ctx = build_context(synth_store(tmp_path), synth_ctx().team, synth_ctx().catalogue, NOW, DATA_AS_OF,
                        [date(2026, 11, 4)])
    assert ctx.holidays == (date(2026, 11, 4),)


# ------------------------------------------------- A4: configured after-hours window


def test_configured_hours_change_the_result():
    # Berlin (CET): 07:30 and 18:30 local. Default 08:00-19:00: only 07:30 is after hours.
    stamps = ["2026-11-03T06:30:00Z", "2026-11-03T17:30:00Z", "2026-11-03T12:00:00Z"]
    default = row(compute_wellbeing(ctx_with_events(stamps)), "2026-W45")
    assert default.extras["after_hours"] == 1
    ctx = ctx_with_events(stamps)
    ctx.day_start, ctx.day_end = time(7, 0), time(18, 0)
    early = row(compute_wellbeing(ctx), "2026-W45")
    assert early.extras["after_hours"] == 1 and early.value == pytest.approx(1 / 3)
    ctx.day_start, ctx.day_end = time(9, 0), time(17, 0)
    assert row(compute_wellbeing(ctx), "2026-W45").extras["after_hours"] == 2


def test_compute_all_passes_holidays_and_hours_to_ctx(tmp_path, monkeypatch):
    import em.compute as compute_mod
    from em.compute import compute_all
    from em.config import load_catalogue
    from fixtures.synth import synth_team

    seen = []
    monkeypatch.setattr(compute_mod, "compute_team", lambda ctx, *a, **k: seen.append(ctx) or [])
    store = synth_store(tmp_path)
    compute_all(store, [synth_team().config], load_catalogue(CATALOGUE), NOW, DATA_AS_OF, set(), DATA_AS_OF,
                holidays=[date(2026, 11, 4)], after_hours=(time(7, 30), time(18, 15)))
    (ctx,) = seen
    assert ctx.holidays == (date(2026, 11, 4),)
    assert (ctx.day_start, ctx.day_end) == (time(7, 30), time(18, 15))
    seen.clear()
    compute_all(store, [synth_team().config], load_catalogue(CATALOGUE), NOW, DATA_AS_OF, set(), DATA_AS_OF)
    assert (seen[0].day_start, seen[0].day_end, seen[0].holidays) == (time(8), time(19), ())


def test_build_context_defaults_to_eight_to_seven(tmp_path):
    ctx = build_context(synth_store(tmp_path), synth_ctx().team, synth_ctx().catalogue, NOW, DATA_AS_OF)
    assert (ctx.day_start, ctx.day_end) == (time(8), time(19))
