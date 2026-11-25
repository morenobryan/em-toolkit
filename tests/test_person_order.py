"""Ruling P11: each Fact carries an `order` rank by relative change against the person's own history."""

from em.metrics.person import Fact, person_facts, rank_facts
from fixtures.synth import synth_ctx


def test_fact_order_ranks_by_relative_change_then_id():
    # ada: reviews 1.0 vs 0.5 -> 1.0; items 0.5 vs 1.0 -> 0.5; cycle 2.5 vs 2.0 -> 0.25;
    # prs 0.5 vs previous median 0 -> ranks last.
    pf = person_facts(synth_ctx(), "ada")
    by_order = [f.id for f in sorted(pf.facts, key=lambda f: f.order)]
    assert by_order == ["reviews_given", "items_completed", "cycle_time_days", "prs_merged"]
    assert sorted(f.order for f in pf.facts) == [1, 2, 3, 4]


def test_fact_order_missing_values_rank_last_ties_by_id():
    facts = [Fact(id="prs_merged", current=None, previous_median=1.0, n_current=0, n_previous=1),
             Fact(id="reviews_given", current=2.0, previous_median=2.0, n_current=1, n_previous=1),
             Fact(id="items_completed", current=2.0, previous_median=2.0, n_current=1, n_previous=1),
             Fact(id="cycle_time_days", current=3.0, previous_median=None, n_current=1, n_previous=0)]
    assert {f.id: f.order for f in rank_facts(facts)} == {
        "items_completed": 1, "reviews_given": 2, "cycle_time_days": 3, "prs_merged": 4}


def test_order_in_json_dump():
    assert all("order" in f for f in person_facts(synth_ctx(), "ada").model_dump(mode="json")["facts"])
