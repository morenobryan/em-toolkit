"""PR flow metrics: review latency, time to merge, review rounds, size, unreviewed share."""

from __future__ import annotations

from collections import defaultdict

from em.metrics.attribution import is_bot, same_login, team_prs
from em.metrics.rows import ComputeContext, MetricRow, make_row
from em.model import PullRequest
from em.periods import Period
from em.stats.summary import median, p85

HOUR = 3600.0


def _ratio(num: float, den: float) -> float | None:
    return num / den if den else None


def compute_pr(ctx: ComputeContext) -> list[MetricRow]:
    reviews = defaultdict(list)
    for r in ctx.reviews:
        reviews[r.pr_id].append(r)
    merged = [p for p in team_prs(ctx) if p.merged_at is not None]
    rows: list[MetricRow] = []
    for wk in ctx.area_weeks("pr"):
        if wk.start > ctx.now:
            continue
        in_week = [p for p in merged if wk.start <= p.merged_at < wk.end]
        rows += _week_rows(ctx, wk, in_week, reviews)
    return rows


def _human(p: PullRequest, reviews: dict) -> list:
    """Human reviews by someone else, submitted by the merge (a later one did not review it)."""
    return sorted((r for r in reviews.get(p.id, []) if not same_login(r.author, p.author) and not is_bot(r.author)
                   and r.submitted_at <= p.merged_at),
                  key=lambda r: r.submitted_at)


def _med_row(ctx, metric_id, wk, vals, total):
    return make_row(ctx, metric_id, wk, median(vals), len(vals), _ratio(len(vals), total),
                    extras={"p85": p85(vals)})


def _week_rows(ctx: ComputeContext, wk: Period, prs: list[PullRequest], reviews: dict) -> list[MetricRow]:
    total = len(prs)
    human = {p.id: _human(p, reviews) for p in prs}

    first = [(human[p.id][0].submitted_at - p.created_at).total_seconds() / HOUR for p in prs if human[p.id]]
    merge = [(p.merged_at - p.created_at).total_seconds() / HOUR for p in prs]
    rounds = [float(sum(1 for r in human[p.id] if r.submitted_at <= p.merged_at)) for p in prs]
    sizes = [float(p.additions + p.deletions) for p in prs]
    unreviewed = sum(1 for p in prs if not human[p.id])

    return [
        _med_row(ctx, "pr.time_to_first_review", wk, first, total),
        _med_row(ctx, "pr.time_to_merge", wk, merge, total),
        _med_row(ctx, "pr.review_rounds", wk, rounds, total),
        _med_row(ctx, "pr.size", wk, sizes, total),
        make_row(ctx, "pr.unreviewed_share", wk, _ratio(unreviewed, total), total, 1.0 if total else None),
    ]
