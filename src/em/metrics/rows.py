"""Metric output rows and the context every metric computes against."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from em.config import Catalogue, MetricDef, TeamConfig
from em.metrics.timeline import IssueTimeline
from em.model import Cycle, Deploy, Issue, IssueEvent, PrReview, PullRequest, State
from em.periods import Period, week_id, week_period

Status = Literal["ok", "low_n", "not_configured", "insufficient_data", "source_stale"]


class MetricRow(BaseModel):
    metric_id: str
    team: str
    scope: str = "team"
    segment: str | None = None
    period_kind: Literal["week", "cycle", "window"]
    period: str
    period_start: datetime
    value: float | None
    n: int
    coverage: float | None
    method_version: int
    data_as_of: datetime
    computed_at: datetime
    status: Status
    extras: dict[str, float | str | bool | None] = Field(default_factory=dict)
    centre: float | None = None
    upper: float | None = None
    lower: float | None = None
    provisional: bool = False
    signals: list[str] = Field(default_factory=list)
    band: str | None = None

    def key(self) -> tuple:
        return (self.metric_id, self.team, self.scope, self.segment, self.period_kind,
                self.period, self.method_version)

    def content(self) -> dict:
        """Serializable row without `computed_at` and `data_as_of`, for change detection:
        a stored row is rewritten only when a value, limit, status or other field changes,
        not merely because a newer sync re-confirmed it."""
        return self.model_dump(mode="json", exclude=set(VOLATILE))


VOLATILE = ("computed_at", "data_as_of")  # excluded from snapshot change detection

# Working window [start, end) for wellbeing.after_hours_share; health.yaml `after_hours` overrides it.
DEFAULT_AFTER_HOURS: tuple[time, time] = (time(8, 0), time(19, 0))


@dataclass
class ComputeContext:
    team: TeamConfig
    catalogue: Catalogue
    issues: list[Issue]
    events: list[IssueEvent]
    cycles: list[Cycle]
    states: list[State]
    prs: list[PullRequest]
    reviews: list[PrReview]
    deploys: list[Deploy]
    timelines: dict[str, IssueTimeline]
    weeks: list[Period]
    cycle_periods: list[Period]
    now: datetime
    data_as_of: dict[str, datetime]
    # Ruling R7: stable per-area series start {area: week_id}; areas absent use all weeks.
    # A None start means the area has no activity yet: no weekly rows.
    series_start: dict[str, str | None] = field(default_factory=dict)
    # Ceremonies-config holidays (Ruling Q3); empty when no config loads.
    holidays: tuple[date, ...] = ()
    # Working window from health.yaml `after_hours` (A4, Ruling Q3 pattern); 08:00-19:00 by default.
    day_start: time = DEFAULT_AFTER_HOURS[0]
    day_end: time = DEFAULT_AFTER_HOURS[1]

    def area_weeks(self, area: str) -> list[Period]:
        """`weeks` from the area's series start (Ruling R7) onwards."""
        if area not in self.series_start:
            return self.weeks
        start = self.series_start[area]
        return [] if start is None else [w for w in self.weeks if w.id >= start]

    def area_cycles(self, area: str) -> list[Period]:
        """`cycle_periods` ending after the start of the area's series-start week (Ruling S8):
        cycle rows start where the issue data starts. None start: no cycle rows."""
        if area not in self.series_start:
            return self.cycle_periods
        start = self.series_start[area]
        if start is None:
            return []
        first = week_period(start, self.team.timezone).start
        return [p for p in self.cycle_periods if p.end > first]

    def source_as_of(self, defn: MetricDef) -> datetime:
        """Freshness of a metric: the oldest sync time among the sources it reads."""
        return min(self.data_as_of[s] for s in defn.sources)


def make_row(
    ctx: ComputeContext,
    metric_id: str,
    period: Period,
    value: float | None,
    n: int,
    coverage: float | None,
    segment: str | None = None,
    extras: dict[str, float | str | bool | None] | None = None,
) -> MetricRow:
    """Build a row, applying catalogue gating: unconfigured sections (one that needs review, or
    estimates on a `scale: none` team) null the value, and fewer than `min_n` observations mark it `low_n` (value kept)."""
    defn = ctx.catalogue.get(metric_id)  # KeyError: metrics must have a catalogue entry
    if (any(ctx.team.section_status(s) == "needs_review" for s in defn.requires)
            or ("estimates" in defn.requires and ctx.team.unestimated)):  # Ruling S9
        status: Status = "not_configured"
        value = None
    elif n < defn.min_n:
        status = "low_n"
    else:
        status = "ok"
    out_extras = dict(extras or {})
    if period.end > ctx.now:
        out_extras["open_period"] = True  # Ruling R5: the period has not ended yet
    return MetricRow(
        metric_id=metric_id,
        team=ctx.team.key,
        segment=segment,
        period_kind=period.kind,
        period=period.id,
        period_start=period.start,
        value=value,
        n=n,
        coverage=coverage,
        method_version=defn.method_version,
        data_as_of=ctx.source_as_of(defn),
        computed_at=ctx.now,
        status=status,
        extras=out_extras,
    )


def point_in_time_row(metric_id: str, team: TeamConfig, on: date, value: int, n: int, now: datetime,
                      extras: dict[str, float | str | bool | None] | None = None) -> MetricRow:
    """An `ok` team-scope weekly row for the week containing `on` (team timezone), no open_period."""
    wid = week_id(datetime.combine(on, time(12), tzinfo=ZoneInfo(team.timezone)), team.timezone)
    return MetricRow(
        metric_id=metric_id, team=team.key, period_kind="week", period=wid,
        period_start=week_period(wid, team.timezone).start, value=value, n=n,
        coverage=1.0, method_version=1, data_as_of=now, computed_at=now, status="ok",
        extras=extras or {})
