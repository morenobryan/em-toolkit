"""The fixed stories behind the demo data: teams, people and projects. Seeds change the details
(dates, titles, counts), never these."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

DEMO_TZ = "Europe/Berlin"
Rating = tuple[Literal["green", "yellow", "red"], Literal["up", "flat", "down"]]
Role = Literal["steady", "strong", "slipping", "stuck", "joiner", "long_leave", "after_hours"]


@dataclass(frozen=True)
class PersonStory:
    id: str
    name: str
    rate: float  # mean items done per week
    role: Role = "steady"
    joined_days_ago: int = 500
    level: str = "L3"
    after_hours: float | None = None  # own PR-activity share outside hours (None: the team's)


@dataclass(frozen=True)
class ProjectStory:
    id: str
    name: str
    kind: Literal["fixed_scope", "fixed_date"]
    started_weeks_ago: int
    target_weeks_ahead: int
    open_at_now: int
    done_per_week: int
    added_per_week: int  # each of the last `TeamStory.recent_weeks` closed weeks
    added_per_week_early: int  # each closed week before that
    mvp_open: int | None = None
    lead: str | None = None
    unit: Literal["auto", "items", "points"] = "items"


@dataclass(frozen=True)
class TeamStory:
    key: str
    name: str
    team_id: str
    repo: str
    estimates: Literal["fibonacci", "none"]
    people: tuple[PersonStory, ...]
    projects: tuple[ProjectStory, ...]
    completed_projects: int
    cycle_days: float
    recent_cycle_days: float
    review_hours: float
    recent_review_hours: float
    after_hours: float
    recent_after_hours: float
    carryover: float
    recent_carryover: float
    mid_cycle_adds: float
    recent_mid_cycle_adds: float
    deploys_per_week: int
    incidents: int
    quiet_incident_weeks: int
    health: dict[str, Rating]
    overdue_items: int
    stale_tickets: int
    recent_weeks: int = 6


def _name(pid: str) -> str:
    return " ".join(w.capitalize() for w in pid.split("-"))


def _p(pid: str, rate: float, role: Role = "steady", **kw) -> PersonStory:
    return PersonStory(id=pid, name=_name(pid), rate=rate, role=role, **kw)


_SLUGS = ("easy_to_release", "health_of_codebase", "suitable_process", "fun", "sustainable_pace",
          "teamwork", "support", "mission", "pawns_or_players")


def _health(**changes: Rating) -> dict[str, Rating]:
    unknown = set(changes) - set(_SLUGS)
    assert not unknown, unknown
    return {s: changes.get(s, ("green", "flat")) for s in _SLUGS}


# Tuned for seeds 1-5 (tests/test_demo_generate.py, EM_DEMO_SEEDS=1): Atlas after-hours share .02, so no
# week of ~45 PR events can reach the red band by chance (at .04, seed 2 hit 16% in one week); review_hours 2
# (was 4), after which seed 4 no longer lands a one-week review-wait spike beyond the upper limit.
ATL = TeamStory(
    key="ATL", name="Atlas", team_id="demo-team-atl", repo="demo-org/atlas-app", estimates="fibonacci",
    people=(
        _p("keen-kestrel", 2.6, "strong", level="L4"), _p("calm-heron", 2.0), _p("brisk-lynx", 2.0),
        _p("sunny-gecko", 1.8, level="L2"), _p("mellow-moose", 1.8), _p("tidy-tapir", 1.6, level="L2"),
    ),
    projects=(
        ProjectStory("proj-atl-harbor", "Harbor Search", "fixed_date", 10, 6, 14, 3, 1, 1,
                     mvp_open=8, lead="keen-kestrel", unit="points"),
        ProjectStory("proj-atl-lighthouse", "Lighthouse Billing", "fixed_scope", 8, 12, 10, 2, 0, 1,
                     lead="calm-heron", unit="points"),
    ),
    completed_projects=2,
    cycle_days=2.5, recent_cycle_days=2.5, review_hours=2, recent_review_hours=2,
    after_hours=.02, recent_after_hours=.02, carryover=.08, recent_carryover=.08,
    mid_cycle_adds=.10, recent_mid_cycle_adds=.10,
    deploys_per_week=6, incidents=3, quiet_incident_weeks=6,
    health=_health(fun=("green", "up")), overdue_items=0, stale_tickets=0,
)

BOR = TeamStory(
    key="BOR", name="Borealis", team_id="demo-team-bor", repo="demo-org/borealis-app", estimates="fibonacci",
    people=(
        _p("rusty-falcon", 3.0, "slipping"), _p("jolly-walrus", 1.8, level="L4"), _p("nimble-newt", 1.6),
        _p("plucky-puffin", 1.6), _p("witty-wombat", 1.5),
    ),
    projects=(
        ProjectStory("proj-bor-aurora", "Aurora Launch", "fixed_scope", 14, 4, 40, 3, 6, 2, lead="jolly-walrus"),
        ProjectStory("proj-bor-polar", "Polar Migration", "fixed_date", 9, 3, 16, 2, 1, 1,
                     mvp_open=12, lead="nimble-newt"),
    ),
    completed_projects=1,
    cycle_days=4, recent_cycle_days=6, review_hours=8, recent_review_hours=14,
    after_hours=.06, recent_after_hours=.08, carryover=.15, recent_carryover=.40,
    mid_cycle_adds=.20, recent_mid_cycle_adds=.40,
    deploys_per_week=3, incidents=4, quiet_incident_weeks=0,
    health=_health(suitable_process=("red", "down"), health_of_codebase=("yellow", "down"),
                   sustainable_pace=("yellow", "down"), easy_to_release=("yellow", "flat"),
                   mission=("yellow", "flat")),
    overdue_items=4, stale_tickets=2,
)

COB = TeamStory(
    key="COB", name="Cobalt", team_id="demo-team-cob", repo="demo-org/cobalt-app", estimates="fibonacci",
    people=(
        _p("night-owl", 2.2, "after_hours", after_hours=.6), _p("busy-beaver", 2.2), _p("swift-ferret", 2.0),
        _p("weary-yak", 2.0), _p("dusty-dingo", 1.8), _p("sleepy-sloth", 1.8),
    ),
    projects=(
        ProjectStory("proj-cob-comet", "Comet Reliability", "fixed_scope", 10, 8, 14, 3, 1, 1, lead="busy-beaver"),
    ),
    completed_projects=1,
    cycle_days=4, recent_cycle_days=6, review_hours=10, recent_review_hours=40,
    after_hours=.20, recent_after_hours=.40, carryover=.15, recent_carryover=.20,
    mid_cycle_adds=.25, recent_mid_cycle_adds=.30,
    deploys_per_week=4, incidents=6, quiet_incident_weeks=0,
    health=_health(fun=("red", "down"), sustainable_pace=("red", "down"), health_of_codebase=("red", "down"),
                   easy_to_release=("yellow", "down"), support=("yellow", "down"),
                   suitable_process=("yellow", "flat"), pawns_or_players=("yellow", "flat")),
    overdue_items=6, stale_tickets=3,
)

DUN = TeamStory(
    key="DUN", name="Dune", team_id="demo-team-dun", repo="demo-org/dune-app", estimates="none",
    people=(
        _p("fresh-fawn", 1.6, "joiner", joined_days_ago=35), _p("roaming-albatross", 1.6, "long_leave"),
        _p("still-starling", 1.6, "stuck"), _p("gentle-gnu", 1.6), _p("merry-marten", 1.6),
    ),
    projects=(
        ProjectStory("proj-dun-onboarding", "Onboarding Flow", "fixed_scope", 8, 8, 10, 2, 0, 1, lead="gentle-gnu"),
    ),
    completed_projects=1,
    cycle_days=3.5, recent_cycle_days=3.5, review_hours=6, recent_review_hours=6,
    after_hours=.05, recent_after_hours=.05, carryover=.10, recent_carryover=.10,
    mid_cycle_adds=.15, recent_mid_cycle_adds=.15,
    deploys_per_week=2, incidents=2, quiet_incident_weeks=6,
    health=_health(support=("yellow", "down"), suitable_process=("yellow", "flat")),
    overdue_items=1, stale_tickets=0,
)

OWN_TEAMS: tuple[TeamStory, ...] = (ATL, BOR, COB, DUN)

_COMPARISON = ((3, 4, 5), (3.5, 6, 4), (2.5, 3, 6), (4, 8, 3), (3, 5, 4), (4.5, 10, 2))  # cycle d, review h, deploys


def _comparison(k: int, cycle: float, review: float, deploys: int) -> TeamStory:
    return TeamStory(
        key=f"t{k}", name=f"Comparison Team {k}", team_id=f"demo-team-t{k}", repo=f"demo-org/t{k}-app",
        estimates="fibonacci",
        people=tuple(PersonStory(id=f"p{n}-t{k}", name=f"Peer {n} of Team {k}", rate=1.8) for n in range(1, 6)),
        projects=(), completed_projects=0,
        cycle_days=cycle, recent_cycle_days=cycle, review_hours=review, recent_review_hours=review,
        after_hours=.05, recent_after_hours=.05, carryover=.12, recent_carryover=.12,
        mid_cycle_adds=.15, recent_mid_cycle_adds=.15,
        deploys_per_week=deploys, incidents=3, quiet_incident_weeks=2,
        health={}, overdue_items=0, stale_tickets=0,
    )


COMPARISON_TEAMS: tuple[TeamStory, ...] = tuple(_comparison(k, *row) for k, row in enumerate(_COMPARISON, start=1))

STRONG = ("ATL", "keen-kestrel")
SLIPPING = ("BOR", "rusty-falcon")
AFTER_HOURS = ("COB", "night-owl")
JOINER = ("DUN", "fresh-fawn")
LONG_LEAVE = ("DUN", "roaming-albatross")
STUCK = ("DUN", "still-starling")
LATE_PROJECT = ("BOR", "proj-bor-aurora")
LONG_LEAVE_DAYS = (-9, 19)  # leave from today-9 to today+19, inclusive
