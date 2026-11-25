"""Per-person facts (Task 5), hand-computed from the synth docstring table.

Synth people (the brief's guesses map to real ids as follows): "ada" = ada (veteran),
"ed" = ed (joiner, team_start 2026-10-09), "bo" = bo (veteran; left via the opt-in
`synth_ctx(left_person="bo")`).

Rules used for the derivations (tests/fixtures/synth.py):
- Assignee of EXA-n is VETERANS[(n - 101) % 4] (n % 4: 1 ada, 2 bo, 3 cy, 0 di), except
  that from W42 the last item done each week is ed's.
- A PR's author is its issue's assignee (revert #48 and no-ticket #40: di); its reviewer
  is the next veteran after the author (di -> ada; ed -> ada). Background PR of week w is
  linked to the week's first item, merged 1 h before it is done, reviewed 3 h before merge.
- NOW = Tue 2026-W48, so the last 4 closed weeks are W44..W47 and the 8 before them W36..W43.
"""

import json

import pytest

from em.metrics.person import person_facts
from em.model import PrReview
from fixtures.synth import at, synth_ctx


def facts_by_id(pf):
    return {f.id: f for f in pf.facts}


CURRENT = ["2026-W44", "2026-W45", "2026-W46", "2026-W47"]
PREVIOUS = [f"2026-W{w}" for w in range(36, 44)]

# ada items done, current W44..W47:
#   W44 171 cy, 172 di, 173 (last -> ed)            -> 0
#   W45 174 bo, 175 cy, 176 di, 177 ada, 178 bo, 179 (last -> ed) -> 1 (EXA-177 ct 3)
#   W46 180 di, 181 ada, 182 bo, 183 (last -> ed)   -> 1 (EXA-181 ct 2)
#   W47 184 di, 185 (last -> ed)                    -> 0
#   mean(0, 1, 1, 0) = 0.5
EXPECTED_ADA_CURRENT = 0.5
# previous W36..W43: W36 145, W37 149, W38 153, W39 157, W40 none (158 bo, 159 cy, 160 di),
#   W41 161, W42 165, W43 169 -> [1, 1, 1, 1, 0, 1, 1, 1] -> median 1
EXPECTED_ADA_PREV_ITEMS = 1.0
# ada cycle times: current EXA-177 3, EXA-181 2 -> median 2.5 (n 2);
#   previous 145 1.5, 149 4, 153 1, 157 4, 161 2, 165 2, 169 1
#   -> sorted [1, 1, 1.5, 2, 2, 4, 4] -> median 2 (n 7)
EXPECTED_ADA_CT = (2.5, 2, 2.0, 7)
# ada PRs merged: current #44 (EXA-177, W45), #46 (EXA-181, W46) -> [0, 1, 1, 0] mean 0.5;
#   previous background PRs W36 #32 (EXA-145 ada), W41 #37 (EXA-161 ada); others link to
#   di/bo items -> [1, 0, 0, 0, 0, 1, 0, 0] -> median 0
EXPECTED_ADA_PRS = (0.5, 0.0)
# ada reviews (reviewer of di's and ed's PRs, plus the revert #48 by di):
#   W44: #40 (di, review Tue 10:00Z) is not a team PR (no ticket) -> 0
#   W45: #43 (di) -> 1; W46: #45 (di) -> 1; W47: #48 (di, revert) and #49 (di) -> 2
#   -> mean(0, 1, 1, 2) = 1.0. The bot review on #42 is not ada's, and the added
#   self-review by ada on her own #44 (W45) is excluded, so the value is unchanged.
EXPECTED_ADA_REVIEWS = 1.0
# previous: background reviews by ada on di's PRs W37 #33, W38 #34, W42 #38, W43 #39
#   -> [0, 1, 1, 0, 0, 0, 1, 1] -> median 0.5
EXPECTED_ADA_PREV_REVIEWS = 0.5


def test_items_completed_current_vs_previous():
    pf = person_facts(synth_ctx(), "ada")
    assert pf.status == "ok" and not pf.ramping
    assert pf.current_weeks == CURRENT and pf.previous_weeks == PREVIOUS
    f = facts_by_id(pf)
    assert [x.id for x in pf.facts] == ["items_completed", "prs_merged", "reviews_given", "cycle_time_days"]
    it = f["items_completed"]
    assert it.current == pytest.approx(EXPECTED_ADA_CURRENT) and it.n_current == 4
    assert it.previous_median == pytest.approx(EXPECTED_ADA_PREV_ITEMS) and it.n_previous == 8


def test_cycle_time_and_prs():
    f = facts_by_id(person_facts(synth_ctx(), "ada"))
    ct = f["cycle_time_days"]
    assert (ct.current, ct.n_current, ct.previous_median, ct.n_previous) == pytest.approx(EXPECTED_ADA_CT)
    pr = f["prs_merged"]
    assert (pr.current, pr.previous_median) == pytest.approx(EXPECTED_ADA_PRS)
    assert (pr.n_current, pr.n_previous) == (4, 8)


def test_reviews_exclude_self_and_bots():
    self_review = PrReview(id="example-org/app#44:rev-self", pr_id="example-org/app#44",
                           author="Ada-Synth", state="APPROVED", submitted_at=at(45, 3, 13))
    ctx = synth_ctx(bot_review_on=42, extra_reviews=[self_review])
    rv = facts_by_id(person_facts(ctx, "ada"))["reviews_given"]
    assert rv.current == pytest.approx(EXPECTED_ADA_REVIEWS)
    assert rv.previous_median == pytest.approx(EXPECTED_ADA_PREV_REVIEWS)


def test_bot_person_reviews_excluded():
    # A bot never counts as a reviewer: the bot review on #42 (W45) is not counted even
    # for a person whose login is the bot's.
    ctx = synth_ctx(bot_review_on=42)
    ctx.team.people[0].github = "ci-bot[bot]"
    assert facts_by_id(person_facts(ctx, "ada"))["reviews_given"].current == 0.0


# ed (team_start Fri 2026-10-09, in W41): previous weeks are W42, W43 only (W41 starts
# Mon 10-05, before team_start). ed items: last item of each week from W42:
#   W42 167 ct 1, W43 170 ct 3, W44 173 ct 1, W45 179 ct 5, W46 183 ct 4, W47 185 ct 3.
#   items current [1, 1, 1, 1] mean 1.0; previous [1, 1] median 1.0 (n 2)
#   cycle time current [1, 5, 4, 3] -> median 3.5 (n 4); previous [1, 3] -> 2.0 (n 2)
# Ramp on the window's last day 2026-11-22: 44 days in < 90 -> 0.25 + 0.75 * 44/90 < 1.
def test_new_joiner_flags_ramping_and_trims_previous():
    pf = person_facts(synth_ctx(), "ed")
    assert pf.status == "ok" and pf.ramping and all(f.n_previous < 8 for f in pf.facts)
    assert pf.previous_weeks == ["2026-W42", "2026-W43"]
    f = facts_by_id(pf)
    assert (f["items_completed"].current, f["items_completed"].previous_median) == pytest.approx((1.0, 1.0))
    ct = f["cycle_time_days"]
    assert (ct.current, ct.n_current, ct.previous_median, ct.n_previous) == pytest.approx((3.5, 4, 2.0, 2))


def test_no_previous_weeks_gives_none():
    ctx = synth_ctx()
    ctx.team.people[4].team_start = ctx.team.people[4].team_start.replace(month=11, day=2)  # Mon W45
    pf = person_facts(ctx, "ed")
    assert pf.previous_weeks == [] and pf.current_weeks == ["2026-W45", "2026-W46", "2026-W47"]
    f = facts_by_id(pf)
    assert f["items_completed"].previous_median is None and f["items_completed"].n_previous == 0
    assert f["items_completed"].n_current == 3 and f["items_completed"].current == pytest.approx(1.0)


def test_people_needs_review_is_not_configured():
    ctx = synth_ctx(); ctx.team.people[0].review.status = "needs_review"
    assert person_facts(ctx, ctx.team.people[0].id).status == "not_configured"


def test_missing_ids_is_not_configured():
    ctx = synth_ctx(); ctx.team.people[1].linear_id = None
    assert person_facts(ctx, "bo").status == "not_configured"


def test_left_member_is_not_member():
    assert person_facts(synth_ctx(left_person="bo"), "bo").status == "not_member"


def test_unknown_person_raises():
    with pytest.raises(KeyError):
        person_facts(synth_ctx(), "nobody")


MID_WEEK = at(47, 2, 12)  # Wed 2026-W47 12:00Z: W47 is open
MID_WEEK_ID = "2026-W47"


def test_open_week_excluded():
    pf = person_facts(synth_ctx(now=MID_WEEK), "ada")
    assert MID_WEEK_ID not in pf.current_weeks
    assert pf.current_weeks == ["2026-W43", "2026-W44", "2026-W45", "2026-W46"]
    assert pf.previous_weeks == [f"2026-W{w}" for w in range(35, 43)]


# ---------------------------------------------------------------------- CLI


def test_cli_person_facts_json(tmp_path):
    from test_cli import args, runner, setup
    from conftest import NOW
    from em.cli import app

    config, data = setup(tmp_path)
    r = runner.invoke(app, args(config, data, "person", "facts", "--person", "ada", "--now",
                                NOW.isoformat(), "--json"))
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["status"] == "ok" and out["current_weeks"] == CURRENT
    f = {x["id"]: x for x in out["facts"]}
    assert f["items_completed"]["current"] == pytest.approx(EXPECTED_ADA_CURRENT)
    assert r.stdout.index('"current_weeks"') < r.stdout.index('"facts"') < r.stdout.index('"person_id"')
    bad = runner.invoke(app, args(config, data, "person", "facts", "--person", "nobody",
                                  "--now", NOW.isoformat(), "--json"))
    assert bad.exit_code != 0 and "unknown person" in bad.output
    human = runner.invoke(app, args(config, data, "person", "facts", "--person", "ada", "--team", "EXA",
                                    "--now", NOW.isoformat()))
    assert human.exit_code == 0 and "items_completed" in human.stdout


# Final finding 7: reviews are counted per (PR, reviewer), keeping the earliest submission.
# Both tests use the opt-in `extra_reviews` synth param, so no existing value changes.
def _ada_rev(pr: int, when, suffix: str) -> PrReview:
    return PrReview(id=f"example-org/app#{pr}:rev-{suffix}", pr_id=f"example-org/app#{pr}",
                    author="Ada-Synth", state="COMMENTED", submitted_at=when)


def test_second_submission_on_same_pr_counts_once():
    # ada already reviewed #43 on Wed W45 (2026-11-04). A second submission on #43 in W46
    # would make W46 [#45, #43] = 2 and the mean (0, 1, 2, 2) / 4 = 1.25 if counted per
    # submission. Deduped by (pr, reviewer) keeping the earliest, W45 keeps it: mean stays 1.0.
    ctx = synth_ctx(extra_reviews=[_ada_rev(43, at(46, 3, 10), "again")])
    rv = facts_by_id(person_facts(ctx, "ada"))["reviews_given"]
    assert rv.current == pytest.approx(EXPECTED_ADA_REVIEWS)
    assert rv.previous_median == pytest.approx(EXPECTED_ADA_PREV_REVIEWS)


def test_dedupe_keeps_earliest_submission():
    # An EARLIER submission by ada on #43, in W40 (previous window), becomes the one kept:
    #   current W44..W47 -> [0, 0 (#43 moved out), 1, 2] -> mean 0.75;
    #   previous W36..W43 -> [0, 1, 1, 0, 1 (#43), 0, 1, 1] -> median 1.0.
    ctx = synth_ctx(extra_reviews=[_ada_rev(43, at(40, 2, 10), "early")])
    rv = facts_by_id(person_facts(ctx, "ada"))["reviews_given"]
    assert rv.current == pytest.approx(0.75)
    assert rv.previous_median == pytest.approx(1.0)
