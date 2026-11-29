import pytest

from em.metrics.pr import compute_pr
from fixtures.synth import by_id, synth_ctx


def test_bot_reviews_ignored():
    r = by_id(compute_pr(synth_ctx(bot_review_on=42)), period="2026-W45")
    assert r["pr.time_to_first_review"].value == pytest.approx(5.0)


def test_first_review_median_w45():
    r = by_id(compute_pr(synth_ctx()), period="2026-W45")["pr.time_to_first_review"]
    assert r.value == pytest.approx(5.0) and r.n == 3


def test_unreviewed_share():
    assert by_id(compute_pr(synth_ctx()), period="2026-W45")["pr.unreviewed_share"].value == pytest.approx(0.25)


def test_empty_week_emits_none():
    rows = by_id(compute_pr(synth_ctx()), period="2026-W44")
    assert rows["pr.unreviewed_share"].value is None
    assert rows["pr.time_to_merge"].value is None


def test_time_to_merge_and_size_w45():
    r = by_id(compute_pr(synth_ctx()), period="2026-W45")
    assert r["pr.time_to_merge"].n == 4 and r["pr.time_to_merge"].value > 0
    assert r["pr.size"].n == 4 and "p85" in r["pr.size"].extras
    assert r["pr.review_rounds"].n == 4


def test_self_review_case_insensitive():
    ctx = synth_ctx()
    pr44 = next(p for p in ctx.prs if p.number == 44)
    rev = next(r for r in ctx.reviews if r.pr_id == next(p for p in ctx.prs if p.number == 43).id)
    ctx.reviews.append(rev.model_copy(update={"id": "self", "pr_id": pr44.id, "author": pr44.author.upper()}))
    r = by_id(compute_pr(ctx), period="2026-W45")
    assert r["pr.unreviewed_share"].value == pytest.approx(0.25)


def test_review_after_the_merge_does_not_count():
    """Sweep M2: a PR whose only review comes after the merge is unreviewed."""
    from datetime import timedelta

    ctx = synth_ctx()
    reviewed = {r.pr_id for r in ctx.reviews}
    bare = next(p for p in ctx.prs if p.merged_at is not None and p.id not in reviewed
                and p.merged_at >= ctx.weeks[0].start)
    base = ctx.reviews[0]
    ctx.reviews.append(base.model_copy(update={"id": "late", "pr_id": bare.id, "author": "someone-else",
                                               "submitted_at": bare.merged_at + timedelta(hours=3)}))
    r = by_id(compute_pr(ctx), period="2026-W45")
    assert r["pr.unreviewed_share"].value == pytest.approx(0.25)
    assert r["pr.time_to_first_review"].n == 3
