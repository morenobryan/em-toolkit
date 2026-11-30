"""Normalized records shared by sources, stores and metrics."""

from __future__ import annotations

from datetime import date, timezone
from typing import Annotated, ClassVar, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel


def _to_utc(v):
    return v.astimezone(timezone.utc)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]


class Record(BaseModel):
    """Base for stored records. Subclasses set SOURCE, ENTITY and PARTITION_FIELD."""

    SOURCE: ClassVar[str]
    ENTITY: ClassVar[str]
    PARTITION_FIELD: ClassVar[str | None] = None  # None => "static"

    @classmethod
    def partition_key(cls, value) -> str:
        """The partition a record whose PARTITION_FIELD holds `value` is stored in."""
        if cls.PARTITION_FIELD is None:
            return "static"
        return value.strftime("%Y-%m")

    def partition(self) -> str:
        if self.PARTITION_FIELD is None:
            return "static"
        return self.partition_key(getattr(self, self.PARTITION_FIELD))


class Relation(BaseModel):
    type: str
    issue_id: str


class Issue(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "issues"
    PARTITION_FIELD: ClassVar[str | None] = "created_at"

    id: str
    key: str
    team_id: str
    title: str
    url: str | None = None  # the issue's web address; None in data synced before it was fetched
    project_id: str | None = None
    cycle_id: str | None = None
    estimate: float | None = None
    priority: int | None = None
    labels: list[str] = []
    assignee_id: str | None = None
    creator_id: str | None = None
    parent_id: str | None = None
    state_id: str
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    completed_at: UtcDatetime | None = None
    canceled_at: UtcDatetime | None = None
    updated_at: UtcDatetime
    relations: list[Relation] = []
    pr_urls: list[str] = []
    sort_order: float | None = None
    project_milestone_id: str | None = None
    # I3: archived in Linear, or trashed (deleted, or no longer readable when rechecked by id)
    archived_at: UtcDatetime | None = None
    trashed: bool = False
    # When the issue went (Ruling S5): its archived_at, or the recheck time for one missing on
    # recheck. An issue still open then is canceled at gone_at in its timeline; its past stays.
    gone_at: UtcDatetime | None = None


class IssueEvent(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "issue_events"
    PARTITION_FIELD: ClassVar[str | None] = "at"

    id: str
    issue_id: str
    at: UtcDatetime
    kind: Literal["state", "estimate", "cycle", "assignee", "project"]
    from_value: str | float | None = None
    to_value: str | float | None = None
    actor_id: str | None = None


class IssueComment(Record):
    """Comment metadata only; the body is never fetched or stored."""

    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "issue_comments"
    PARTITION_FIELD: ClassVar[str | None] = "created_at"

    id: str
    issue_id: str
    author_id: str | None = None
    created_at: UtcDatetime


class Cycle(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "cycles"
    PARTITION_FIELD: ClassVar[str | None] = "starts_at"

    id: str
    team_id: str
    number: int
    starts_at: UtcDatetime
    ends_at: UtcDatetime


class Project(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "projects"

    id: str
    name: str
    status: str
    target_date: date | None = None
    start_date: date | None = None
    lead_id: str | None = None
    url: str | None = None  # the project's web address; None in data synced before it was fetched


class ProjectMilestone(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "project_milestones"

    id: str
    project_id: str
    name: str
    target_date: date | None = None
    sort_order: float | None = None


class State(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "states"

    id: str
    team_id: str
    name: str
    type: str


class Label(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "labels"

    id: str
    name: str
    team_id: str | None = None


class TeamSettings(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "team_settings"

    id: str  # team id
    estimation_type: str
    cycles_enabled: bool
    cycle_duration_weeks: int | None = None


class LinearUser(Record):
    SOURCE: ClassVar[str] = "linear"
    ENTITY: ClassVar[str] = "linear_users"

    id: str
    name: str
    email: str | None = None


class PullRequest(Record):
    SOURCE: ClassVar[str] = "github"
    ENTITY: ClassVar[str] = "pull_requests"
    PARTITION_FIELD: ClassVar[str | None] = "created_at"

    id: str  # "owner/repo#n"
    repo: str
    number: int
    author: str
    title: str
    body: str
    head_ref: str
    labels: list[str] = []
    created_at: UtcDatetime
    merged_at: UtcDatetime | None = None
    merge_commit_sha: str | None = None
    first_commit_at: UtcDatetime | None = None
    additions: int
    deletions: int
    linear_keys: list[str] = []
    reverts_shas: list[str] = []
    reverts_pr: int | None = None
    updated_at: UtcDatetime
    files: list[str] = []  # Ruling R1: paths of files changed


class PrReview(Record):
    SOURCE: ClassVar[str] = "github"
    ENTITY: ClassVar[str] = "pr_reviews"
    PARTITION_FIELD: ClassVar[str | None] = "submitted_at"

    id: str
    pr_id: str
    author: str
    state: str
    submitted_at: UtcDatetime


class Deploy(Record):
    SOURCE: ClassVar[str] = "github"
    ENTITY: ClassVar[str] = "deploys"
    PARTITION_FIELD: ClassVar[str | None] = "at"

    id: str
    repo: str
    sha: str
    at: UtcDatetime
    environment: str
    source: str
    status: str
    commit_shas: list[str] = []
    baseline: bool = False
    commits_unknown: bool = False  # compare 404/422: shipped commits cannot be known


ALL_RECORDS: list[type[Record]] = [
    Issue, IssueEvent, Cycle, Project, State, Label, TeamSettings, LinearUser,
    PullRequest, PrReview, Deploy,
]


class TimeOffCoverage(Record):
    """A person's time off was read from `source` for start..end (inclusive), so absence of records means none."""

    SOURCE: ClassVar[str] = "em"
    ENTITY: ClassVar[str] = "time_off_coverage"

    id: str  # f"{source}:{person}:{start}:{end}"
    person: str
    source: str
    start: date
    end: date  # inclusive
    recorded_at: UtcDatetime
