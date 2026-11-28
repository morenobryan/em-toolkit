"""Per-team values of the compared metrics, and whether each team may enter a company range.

A team's value is the median of its non-null period values over the last `window_weeks` closed
weeks. A metric is excluded for a team (not eligible) when it depends on a config section still
marked `needs_review`, or on cycles, estimates, a confirmed incident label, a confirmed deploy
source or Linear that the team lacks, or when too few weeks have data. In a shared repo, PRs and
deploys count only through Linear-key attribution, so a team without Linear gets no PR or DORA
metrics there; repo-level DORA never enters a value."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import timedelta
from statistics import median

from em.compute import compute_team
from em.config import SECTIONS, TeamConfig
from em.metrics.attribution import is_bot, team_prs
from em.metrics.rows import ComputeContext, MetricRow
from em.periods import Period

COMPARED: tuple[str, ...] = (
    "team.throughput_per_engineer", "flow.cycle_time",
    "dora.deploy_frequency", "dora.change_failure_rate", "dora.recovery_time",
    "commitment.say_do", "velocity.cv",
    "estimation.signal_strength",
    "pr.time_to_first_review", "pr.time_to_merge",
)

REQUIRES: dict[str, set[str]] = {
    "team.throughput_per_engineer": {"linear", "workflow"},
    "flow.cycle_time": {"linear", "workflow"},
    "dora.deploy_frequency": {"github", "repos", "deploy_source"},
    "dora.change_failure_rate": {"linear", "github", "repos", "deploy_source", "incident_label", "incidents"},
    "dora.recovery_time": {"linear", "github", "repos", "deploy_source", "incident_label", "incidents"},
    "commitment.say_do": {"linear", "workflow", "estimates", "cycles"},
    "velocity.cv": {"linear", "workflow", "estimates", "cycles"},
    "estimation.signal_strength": {"linear", "workflow", "estimates"},
    "pr.time_to_first_review": {"github", "repos"},
    "pr.time_to_merge": {"github", "repos"},
}
SHARED_ATTRIBUTED = ("pr.", "dora.")  # metrics that read a repo's PRs or deploys
HEADCOUNT_SMOOTHING = 4
NOT_ENOUGH_WEEKS = "not enough weeks"
SHARED_REASON = "shared repo needs Linear-key attribution"
RECOVERY_SHARED_REASON = "shared repo: recovery not attributable"
CHECK_ORDER = ("linear", "github", "estimates", "cycles", "incident_label", "deploy_source",
               *SECTIONS)


@dataclass
class TeamValue:
    metric: str
    value: float | None
    weeks_with_data: int
    eligible: bool
    reason: str | None = None
    # Per-period values over the window, oldest first (Ruling C1): one entry per closed week for
    # weekly metrics (None where a week has no value), one per closed cycle for cycle metrics.
    weekly: list[float | None] = field(default_factory=list)


# ------------------------------------------------------------------ window and headcount


def window_periods(ctx: ComputeContext, window_weeks: int) -> list[Period]:
    """The last `window_weeks` closed weeks."""
    return [w for w in ctx.weeks if w.end <= ctx.now][-window_weeks:]


def _headcount_sets(ctx: ComputeContext) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Distinct Linear completers and distinct attributed PR authors per week id (one pass each)."""
    def week_of(at) -> str | None:
        return next((w.id for w in ctx.weeks if w.start <= at < w.end), None)

    completers: dict[str, set[str]] = {}
    for t in ctx.timelines.values():
        if t.done_at is not None and t.assignee_id and (w := week_of(t.done_at)):
            completers.setdefault(w, set()).add(t.assignee_id)
    authors: dict[str, set[str]] = {}
    for p in team_prs(ctx):
        if p.merged_at is not None and not is_bot(p.author) and (w := week_of(p.merged_at)):
            authors.setdefault(w, set()).add(p.author)
    return completers, authors


def _raw_headcounts(ctx: ComputeContext) -> dict[str, float]:
    completers, authors = _headcount_sets(ctx)
    return {w.id: float(max(len(completers.get(w.id, ())), len(authors.get(w.id, ())))) for w in ctx.weeks}


def weekly_headcount(ctx: ComputeContext, week: Period) -> int:
    """Unsmoothed headcount: the larger of the distinct Linear completers and the distinct authors
    of attributed PRs merged that week. Reviewers are not counted."""
    return int(_raw_headcounts(ctx)[week.id])


def comparison_headcount(ctx: ComputeContext, weeks: list[Period], team_cfg: TeamConfig | None = None,
                         confirmed: set[str] | frozenset[str] = frozenset(), has_linear: bool = True,
                         shared_repos: set[str] | frozenset[str] = frozenset()) -> list[float]:
    """Headcount per week of `weeks`, smoothed with a 4-week trailing mean (fewer weeks at the start of
    the series). Counted on the same run context as `team_values`, so attribution matches."""
    run = _run_ctx(ctx, team_cfg or ctx.team, set(confirmed), has_linear, set(shared_repos))
    raw = _raw_headcounts(run)
    ids = [w.id for w in run.weeks]
    out = []
    for w in weeks:
        i = ids.index(w.id)
        recent = [raw[x] for x in ids[max(0, i - HEADCOUNT_SMOOTHING + 1): i + 1]]
        out.append(sum(recent) / len(recent))
    return out


# ------------------------------------------------------------------ eligibility


def _status(cfg: TeamConfig, confirmed: set[str], section: str) -> str:
    return "confirmed" if section in confirmed else cfg.section_status(section)


def _requirement_failure(metric: str, cfg: TeamConfig, confirmed: set[str], has_linear: bool,
                         shared: set[str]) -> str | None:
    if metric == "dora.recovery_time" and any(r.name in shared for r in cfg.repos):
        return RECOVERY_SHARED_REASON  # a foreign deploy could end an incident early
    if (not has_linear and metric.startswith(SHARED_ATTRIBUTED)
            and any(r.name in shared for r in cfg.repos)):
        return SHARED_REASON
    needs = REQUIRES[metric]
    for token in CHECK_ORDER:
        if token not in needs:
            continue
        if token == "linear" and not has_linear:
            return "Linear not readable"
        if token == "github" and not cfg.repos:
            return "no repositories"
        if token == "estimates" and cfg.estimates.scale == "none":
            return "no estimates"
        if token == "cycles" and not cfg.cycles.enabled:
            return "no cycles"
        if token == "incident_label" and (not cfg.incidents.linear_labels
                                          or _status(cfg, confirmed, "incidents") != "confirmed"):
            return "incident label not confirmed"
        if token == "deploy_source" and _status(cfg, confirmed, "repos") != "confirmed":
            return "deploy source not confirmed"
        if token in SECTIONS and _status(cfg, confirmed, token) == "needs_review":
            return f"{token} needs review"
    return None


# ------------------------------------------------------------------ values


def _team_for_compute(cfg: TeamConfig, confirmed: set[str], has_linear: bool, shared: set[str]) -> TeamConfig:
    """Config the metrics run with: confirmed sections count as reviewed, and attribution is made
    explicit so that a shared repo never counts every PR or deploy."""
    team = cfg.model_copy(deep=True)
    for section in confirmed & set(SECTIONS):
        value = getattr(team, section)
        for e in (value if isinstance(value, list) else [value]):
            e.review.status = "confirmed"
    for repo in team.repos:
        if repo.name in shared:
            repo.attribution = "linked_linear_team"
        elif not has_linear:
            repo.attribution = "whole_repo"  # no Linear keys to link through
    return team


def _run_ctx(ctx: ComputeContext, cfg: TeamConfig, confirmed: set[str], has_linear: bool,
             shared: set[str]) -> ComputeContext:
    return replace(ctx, team=_team_for_compute(cfg, confirmed, has_linear, shared))


def _closed_rows(rows: list[MetricRow], metric: str, weeks: list[Period]) -> list[MetricRow]:
    """Team-scope rows of closed periods in the window. Weekly and trailing-window rows are matched by
    week id (a trailing window starts before its week); cycle rows by start."""
    ids = {w.id for w in weeks}
    return [r for r in rows if r.metric_id == metric and r.scope == "team" and r.segment is None
            and not r.extras.get("open_period")
            and (r.period in ids if r.period_kind != "cycle" else r.period_start >= weeks[0].start)]


def _series(ctx: ComputeContext, rows: list[MetricRow], metric: str, weeks: list[Period]
            ) -> tuple[list[float | None], int]:
    """(per-period values oldest first, weeks of data)."""
    mine = _closed_rows(rows, metric, weeks)
    ok = lambda r: r.value is not None  # noqa: E731  (any status: XmR only flags, never nulls)
    cycle_rows = [r for r in mine if r.period_kind == "cycle"]
    if cycle_rows:
        length = {p.id: max(1, round((p.end - p.start) / timedelta(days=7))) for p in ctx.cycle_periods}
        cycle_rows.sort(key=lambda r: r.period_start)
        return ([r.value if ok(r) else None for r in cycle_rows],
                sum(length.get(r.period, 1) for r in cycle_rows if ok(r)))
    by_week = {r.period: r.value for r in mine if r.period_kind in ("week", "window") and ok(r)}
    series = [by_week.get(w.id) for w in weeks]
    return series, sum(v is not None for v in series)


def _per_engineer(ctx: ComputeContext, rows: list[MetricRow], weeks: list[Period],
                  headcount: list[float]) -> tuple[list[float | None], int]:
    done = {r.period: r.value for r in _closed_rows(rows, "flow.throughput", weeks)
            if r.period_kind == "week" and r.value is not None}
    series = [done[w.id] / h if w.id in done and h > 0 else None for w, h in zip(weeks, headcount)]
    return series, sum(v is not None for v in series)


def team_values(ctx: ComputeContext, team_cfg: TeamConfig, confirmed: set[str], has_linear: bool,
                window_weeks: int, min_weeks_with_data: int, headcount: list[float] | None = None,
                shared_repos: set[str] | frozenset[str] = frozenset()) -> list[TeamValue]:
    """One TeamValue per compared metric. `headcount` has one entry per window week (see
    `window_periods`) and replaces the team's people config for throughput per engineer."""
    weeks = window_periods(ctx, window_weeks)
    if headcount is not None and len(headcount) != len(weeks):
        raise ValueError(f"headcount has {len(headcount)} entries for {len(weeks)} window weeks")
    shared = set(shared_repos)
    run = _run_ctx(ctx, team_cfg, confirmed, has_linear, shared)
    rows = compute_team(run) if weeks else []
    out: list[TeamValue] = []
    for metric in COMPARED:
        if not weeks:
            series, n = [], 0
        elif metric == "team.throughput_per_engineer" and headcount is not None:
            series, n = _per_engineer(ctx, rows, weeks, headcount)
        else:
            series, n = _series(ctx, rows, metric, weeks)
        present = [v for v in series if v is not None]
        value = median(present) if present else None
        reason = _requirement_failure(metric, team_cfg, confirmed, has_linear, shared)
        if reason is None and (value is None or n < min_weeks_with_data):
            reason = NOT_ENOUGH_WEEKS
        out.append(TeamValue(metric, value, n, reason is None, reason, series))
    return out


def our_values(ctx: ComputeContext, team_cfg: TeamConfig, window_weeks: int,
               min_weeks_with_data: int, headcount: list[float] | None = None) -> list[TeamValue]:
    """Our team's own values: real config, Linear available. The comparison passes `headcount`
    (Ruling C16) so throughput per engineer uses the same definition as the other teams."""
    return team_values(ctx, team_cfg, set(), True, window_weeks, min_weeks_with_data, headcount)
