"""Deterministic synthetic team "EXA" used by the metric tests (Tasks 9-15).

Everything is hand-specified (no randomness; `seed` is accepted for API stability only),
so expected metric values can be hand-computed from this docstring. `test_synth.py`
asserts that the WEEKLY TABLE below equals `render_table(synth_team())`, so it cannot drift.

Setup
-----
- NOW = 2026-11-24T12:00:00Z. Weeks are ISO weeks in Europe/Berlin; `ctx.weeks` is
  2026-W22 .. 2026-W47 (26 complete weeks). Berlin is CEST (UTC+2) until 2026-10-25 and
  CET (UTC+1) after, so W45 = 2026-11-01T23:00Z .. 2026-11-08T23:00Z.
- Team key "EXA" (Linear key "EXA"), repo "example-org/app" (attribution
  linked_linear_team, deploy_source deployments), every config section "confirmed".
- Estimates: fibonacci, no mapping (points == raw estimate).
- Workflow: Todo (todo) -> In Progress (active) -> In Review (waiting) -> Done (done);
  also Backlog (backlog) and Canceled (canceled). Every done item is created in Todo and
  goes In Progress for `a` days, In Review for `w` days (skipped when w=0), then Done, so
  its cycle time ct = a + w. Exception: the reopened item (see edge cases).
- Cycles: 2 weeks; cycle-n (id "cyc-n") covers W(22+2(n-1)) and W(23+2(n-1)), local
  midnight to midnight: cycle-1 = W22-W23, cycle-2 = W24-W25, cycle-3 = W26-W27, ...,
  cycle-12 = W44-W45, cycle-13 = W46-W47. An issue's cycle is the cycle of its done week
  and it is created 3 days before min(cycle start, first active) -- i.e. committed at
  cycle start -- unless noted.
- People, allocation 1.0 each: ada, bo (team_start 2025-01-06), cy (2025-03-03),
  di (2025-06-02) and joiner ed (2026-10-09). Effective engineers over W45 (local
  2026-11-02 .. 2026-11-08) = 4 veterans + ed's mean ramp weight
  0.25 + 0.75 * mean(24..30)/90 = 0.25 + 0.75 * 27/90 = 0.475 -> 4.475.
- Assignees rotate ada, bo, cy, di by key; from W42 the last item done each week is ed's.
  A PR's author is its issue's assignee; its reviewer is the next veteran in the rotation.
- Background PRs (one per week W22-W43, #18..#39, linked to the week's first item):
  merged 1 h before the issue is done, created review+3 h before merge, first human review
  `review` hours after creation, first commit 2 h before creation.

Weekly table
------------
`done`: `KEY type pts ct a w day [#PR]` (done at 15:00Z on that UTC weekday unless noted;
times in days). `PRs`: merged that week, `#n KEY review=h` (hours from creation to first
non-author human review; `-` = none). `deploys`: `dep-n Day HH:MMZ <- shipped PRs`.

2026-W22 cycle-1  done 3, 6 pts
  EXA-101 feature 2 ct=2 a=1.5 w=0.5 Mon #18
  EXA-102 feature 3 ct=3 a=2 w=1 Wed
  EXA-103 defect 1 ct=1 a=1 w=0 Fri
  PRs: #18 EXA-101 review=6
2026-W23 cycle-1  done 4, 11 pts
  EXA-104 feature 3 ct=3 a=2 w=1 Mon #19
  EXA-105 defect 1 ct=1 a=1 w=0 Tue
  EXA-106 feature 2 ct=2 a=1.5 w=0.5 Thu
  EXA-107 debt 5 ct=4 a=2 w=2 Fri
  PRs: #19 EXA-104 review=3
2026-W24 cycle-2  done 2, 7 pts
  EXA-108 feature 2 ct=2 a=1.5 w=0.5 Mon #20
  EXA-109 feature 5 ct=3 a=2 w=1 Thu
  PRs: #20 EXA-108 review=5
2026-W25 cycle-2  done 3, 6 pts
  EXA-110 feature 3 ct=3 a=2 w=1 Mon #21
  EXA-111 feature 2 ct=2 a=1.5 w=0.5 Wed
  EXA-112 defect 1 ct=1 a=1 w=0 Fri
  PRs: #21 EXA-110 review=24
2026-W26 cycle-3  done 3, 11 pts
  EXA-113 debt 5 ct=4 a=2 w=2 Mon #22
  EXA-114 feature 3 ct=3 a=2 w=1 Tue
  EXA-115 feature 3 ct=3 a=2 w=1 Fri
  PRs: #22 EXA-113 review=1
2026-W27 cycle-3  done 2, 5 pts
  EXA-116 feature 3 ct=3 a=2 w=1 Mon #23
  EXA-117 feature 2 ct=2 a=1.5 w=0.5 Tue
  PRs: #23 EXA-116 review=8
2026-W28 cycle-4  done 3, 6 pts
  EXA-118 feature 3 ct=5 a=3 w=2 Tue #24
  EXA-119 feature 2 ct=2 a=1.5 w=0.5 Thu
  EXA-120 defect 1 ct=1 a=1 w=0 Fri
  PRs: #24 EXA-118 review=2
2026-W29 cycle-4  done 4, 11 pts
  EXA-121 feature 2 ct=2 a=1.5 w=0.5 Mon #25
  EXA-122 feature 3 ct=3 a=2 w=1 Tue
  EXA-123 defect 1 ct=1 a=1 w=0 Thu
  EXA-124 debt 5 ct=4 a=2 w=2 Fri
  PRs: #25 EXA-121 review=4
2026-W30 cycle-5  done 3, 6 pts
  EXA-125 feature 3 ct=3 a=2 w=1 Mon #26
  EXA-126 defect 1 ct=1 a=1 w=0 Wed
  EXA-128 feature 2 ct=2 a=1.5 w=0.5 Fri
  canceled: EXA-127 2 pts
  PRs: #26 EXA-125 review=6
2026-W31 cycle-5  done 3, 10 pts
  EXA-129 feature 2 ct=2 a=1.5 w=0.5 Mon #27
  EXA-130 feature 3 ct=3 a=2 w=1 Wed
  EXA-131 debt 5 ct=4 a=2 w=2 Fri
  PRs: #27 EXA-129 review=3
2026-W32 cycle-6  done 4, 8 pts
  EXA-132 defect 1 ct=1 a=1 w=0 Mon #28
  EXA-133 feature 2 ct=2 a=1.5 w=0.5 Tue
  EXA-134 feature 3 ct=3 a=2 w=1 Thu
  EXA-135 defect 2 ct=1.5 a=1 w=0.5 Fri
  PRs: #28 EXA-132 review=5
2026-W33 cycle-6  done 3, 7 pts
  EXA-136 feature 2 ct=2 a=1.5 w=0.5 Mon #29
  EXA-137 defect 2 ct=5.25 a=4.25 w=0.25 Wed
  EXA-138 feature 3 ct=3 a=2 w=1 Thu
  PRs: #29 EXA-136 review=24
2026-W34 cycle-7  done 2, 4 pts
  EXA-139 feature 3 ct=3 a=2 w=1 Tue #30
  EXA-140 defect 1 ct=1 a=1 w=0 Thu
  PRs: #30 EXA-139 review=1
2026-W35 cycle-7  done 4, 11 pts
  EXA-141 feature 2 ct=2 a=1.5 w=0.5 Mon #31
  EXA-142 feature 3 ct=3 a=2 w=1 Tue
  EXA-143 defect 1 ct=1 a=1 w=0 Thu
  EXA-144 debt 5 ct=4 a=2 w=2 Fri
  PRs: #31 EXA-141 review=8
2026-W36 cycle-8  done 3, 7 pts
  EXA-145 defect 2 ct=1.5 a=1 w=0.5 Mon #32
  EXA-146 feature 2 ct=2 a=1.5 w=0.5 Wed
  EXA-147 feature 3 ct=3 a=2 w=1 Fri
  PRs: #32 EXA-145 review=2
2026-W37 cycle-8  done 4, 11 pts
  EXA-148 feature 3 ct=3 a=2 w=1 Mon #33
  EXA-149 debt 5 ct=4 a=2 w=2 Tue
  EXA-150 defect 1 ct=1 a=1 w=0 Thu
  EXA-151 feature 2 ct=2 a=1.5 w=0.5 Fri
  PRs: #33 EXA-148 review=4
2026-W38 cycle-9  done 2, 3 pts
  EXA-152 feature 2 ct=2 a=1.5 w=0.5 Tue #34
  EXA-153 defect 1 ct=1 a=1 w=0 Thu
  PRs: #34 EXA-152 review=6
2026-W39 cycle-9  done 4, 12 pts
  EXA-154 feature 3 ct=3 a=2 w=1 Mon #35
  EXA-155 feature 2 ct=2 a=1.5 w=0.5 Tue
  EXA-156 defect 2 ct=1.5 a=1 w=0.5 Thu
  EXA-157 debt 5 ct=4 a=2 w=2 Fri
  PRs: #35 EXA-154 review=3
2026-W40 cycle-10  done 3, 6 pts
  EXA-158 defect 1 ct=1 a=1 w=0 Mon #36
  EXA-159 feature 3 ct=3 a=2 w=1 Wed
  EXA-160 feature 2 ct=2 a=1.5 w=0.5 Fri
  PRs: #36 EXA-158 review=5
2026-W41 cycle-10  done 3, 6 pts
  EXA-161 feature 2 ct=2 a=1.5 w=0.5 Mon #37
  EXA-162 feature 3 ct=3 a=2 w=1 Wed
  EXA-163 defect 1 ct=1 a=1 w=0 Fri
  PRs: #37 EXA-161 review=24
  deploys: dep-1 Mon 10:00Z <- baseline; dep-2 Fri 17:00Z <- #37
2026-W42 cycle-11  done 4, 11 pts
  EXA-164 feature 3 ct=3 a=2 w=1 Mon #38
  EXA-165 feature 2 ct=2 a=1.5 w=0.5 Tue
  EXA-166 debt 5 ct=4 a=2 w=2 Thu
  EXA-167 defect 1 ct=1 a=1 w=0 Fri
  PRs: #38 EXA-164 review=1
  deploys: dep-3 Fri 17:00Z <- #38
2026-W43 cycle-11  done 3, 6 pts
  EXA-168 feature 2 ct=2 a=1.5 w=0.5 Mon #39
  EXA-169 defect 1 ct=1 a=1 w=0 Wed
  EXA-170 feature 3 ct=3 a=2 w=1 Thu
  PRs: #39 EXA-168 review=8
  deploys: dep-4 Fri 17:00Z <- #39
2026-W44 cycle-12  done 3, 6 pts
  EXA-171 feature 2 ct=2 a=1.5 w=0.5 Mon
  EXA-172 feature 3 ct=3 a=2 w=1 Wed
  EXA-173 defect 1 ct=1 a=1 w=0 Fri
  PRs: #40 no-ticket review=2
  deploys: dep-5 Fri 17:00Z <- #40
2026-W45 cycle-12  done 6, 17 pts
  EXA-174 defect 1 ct=1 a=1 w=0 Mon #41
  EXA-175 feature 2 ct=1.5 a=1 w=0.5 Tue #42
  EXA-176 feature 3 ct=2 a=1 w=1 Wed #43
  EXA-177 defect 3 ct=3 a=2 w=1 Thu #44
  EXA-178 feature 3 ct=4 a=2.4 w=1.6 Fri
  EXA-179 feature 5 ct=5 a=2.5 w=2.5 Fri 16:00Z
  PRs: #41 EXA-174 review=3, #42 EXA-175 review=5, #43 EXA-176 review=8, #44 EXA-177 review=-
  deploys: dep-6 Fri 17:00Z <- #41 #42 #43 #44
2026-W46 cycle-13  done 4, 11 pts
  EXA-180 feature 3 ct=3 a=2 w=1 Tue #45
  EXA-181 feature 2 ct=2 a=1.5 w=0.5 Tue 16:00Z #46
  EXA-182 defect 1 ct=1 a=1 w=0 Wed #47
  EXA-183 debt 5 ct=4 a=2 w=2 Thu
  PRs: #45 EXA-180 review=12, #46 EXA-181 review=3, #47 EXA-182 review=15
  deploys: dep-7 Wed 12:00Z <- #45 #46 #47; dep-8 Thu 10:00Z <- direct commits only; dep-9 Thu 15:00Z <- direct commits only; dep-10 Fri 11:00Z <- direct commits only
2026-W47 cycle-13  done 2, 5 pts
  EXA-184 feature 2 ct=2 a=1.5 w=0.5 Tue #49
  EXA-185 feature 3 ct=3 a=2 w=1 Thu
  PRs: #48 EXA-181 review=1, #49 EXA-184 review=4
  deploys: dep-11 Mon 15:00Z <- #48; dep-12 Fri 11:00Z <- #49
open at NOW:
  EXA-186 feature 3 active a=5.125 w=0 cycle=cyc-13
  EXA-187 defect 5 waiting a=4 w=4.125 cycle=cyc-13
  EXA-188 feature 2 todo a=0 w=0 cycle=-

Targets (hand-computed from the table)
--------------------------------------
- W45 flow: throughput 6; cycle times [1, 1.5, 2, 3, 4, 5] days -> median 2.5,
  P85 = 4 + 0.25*(5-4) = 4.25; efficiency = active 9.9 / (9.9 + waiting 6.6) = 0.6;
  points 1+2+3+3+3+5 = 17; work types defect 2/6, feature 4/6.
- cycle-2 (W24-W25): committed at start EXA-108 (2), EXA-109 (3; re-estimated 3 -> 5 on
  Tue W24 10:00Z, after it started Mon 15:00Z), EXA-110 (3), EXA-111 (2), EXA-112 (1)
  = 11 points (13 with current estimates); all done in the cycle.
- cycle-3 (W26-W27): committed at start EXA-113 (5), EXA-114 (3), EXA-116 (3),
  EXA-117 (2), EXA-118 (3) = 16; done in the cycle 5+3+3+2 = 13 -> say_do 13/16.
  EXA-115 (3 pts; created Wed W25, no cycle) was added Mon W26 08:00Z (cycle event
  None -> cyc-3) and done Fri W26 -> scope_added 3. EXA-118 (started Thu W27 15:00Z) was
  not done and moved cyc-3 -> cyc-4 one hour after cycle-3 ended (so it is scope added to
  cycle-4), done Tue W28 -> carryover_items 1.
- W45 PRs: #41..#44 link to W45 items; first-review hours 3, 5, 8 and #44 unreviewed
  -> unreviewed_share 1/4, median time to first review 5.0 h. `synth_ctx(bot_review_on=42)`
  adds a "ci-bot[bot]" review on #42 at 09:00Z (1 h after creation, before the human
  review at 13:00Z); counting it would make the median 3.0.
- DORA: deploys start in W41: dep-1 (baseline, no commit list) and dep-2 -> deploy
  frequency 1 in W41. PRs #18..#36 merged before the baseline never ship.
  W46: dep-7, dep-8, dep-9, dep-10. dep-7 (Wed 12:00Z) ships #45, #46, #47 with
  first-commit -> deploy lead times 40, 30, 20 h -> median 30.0 h, n = 3; dep-8/9/10 ship
  only direct commits. #48 (W47) 'Revert "EXA-181 ..."' with body "This reverts commit
  <#46 merge sha>." -> one revert failure, attributed to dep-7 -> W46 CFR 1/4.
  Ruling R6: those W46 numbers hold under `synth_ctx(attribution="whole_repo")`. Under the
  default linked_linear_team mode a deploy counts only if it ships a team PR, so dep-1
  (baseline), dep-5 (#40, no ticket) and dep-8/9/10 are not team deploys: W46 deploy
  frequency 1 (dep-7), CFR 1/1; W44 has no team deploy.
- Incident EXA-169 (labels incident, Bug; created Tue W43 08:00Z, done Wed W43) has a
  "related" relation to EXA-164 (it is unplanned: scope added to cycle-11), whose PR #38 shipped in dep-3 (W42) -> one causal
  incident failure attributed to dep-3. `synth_ctx(extra_incident_unlinked=True)` adds
  EXA-900 (label incident, created Wed W46 13:00Z, In Progress 14:00Z, done Thu W46 09:00Z)
  with no relation and no PR.

Edge cases
----------
reopened EXA-137 (In Progress Fri W32 09:00Z, In Review Mon W33 09:00Z, Done Mon 15:00Z,
reopened Tue 09:00Z, Done Wed 15:00Z -> ct 5.25, a 3 + 1.25 = 4.25, w 0.25);
canceled EXA-127 (W30: In Progress Mon 09:00Z, Canceled Wed 12:00Z, 2 pts);
estimate changed mid-cycle EXA-109; moved between cycles EXA-118; PR without a ticket #40
(W44 "Bump dependencies"); deploy shipping 3 PRs dep-7; revert #48 of #46; incident
EXA-169 linked to EXA-164. Open at NOW (cycle-13, not done): EXA-186 (In Progress since
Thu W47 09:00Z, 3 pts), EXA-187 (In Progress Mon W47 09:00Z, In Review since Fri W47
09:00Z, 5 pts, Bug); EXA-188 (Todo, 2 pts, no cycle, created Wed W47).
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from pydantic import BaseModel

from em.config import (
    Cycles,
    Estimates,
    Incidents,
    Person,
    RepoConfig,
    Review,
    TeamConfig,
    WorkTypes,
    Workflow,
    load_catalogue,
)
from em.metrics.rows import ComputeContext, MetricRow
from em.metrics.timeline import build_timelines
from em.model import Cycle, Deploy, Issue, IssueEvent, PrReview, PullRequest, Relation, State
from em.periods import Period, cycle_periods, week_id, week_period
from em.store.jsonl import JsonlStore

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TZ = "Europe/Berlin"
REPO = "example-org/app"
TEAM_ID = "team-exa"
FIRST_WEEK, LAST_WEEK = 22, 47
DATA_AS_OF = {"linear": datetime(2026, 11, 24, 11, 0, tzinfo=UTC),
              "github": datetime(2026, 11, 24, 11, 30, tzinfo=UTC)}
CATALOGUE = Path(__file__).resolve().parents[2] / "config" / "metrics.yaml"
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
BOT = "ci-bot[bot]"

def _ok() -> Review:
    return Review(status="confirmed")  # fresh per section: tests mutate review status


class SynthData(BaseModel):
    config: TeamConfig
    issues: list[Issue]
    events: list[IssueEvent]
    cycles: list[Cycle]
    states: list[State]
    prs: list[PullRequest]
    reviews: list[PrReview]
    deploys: list[Deploy]


# ------------------------------------------------------------------------ config

PEOPLE = [("ada", date(2025, 1, 6)), ("bo", date(2025, 1, 6)), ("cy", date(2025, 3, 3)),
          ("di", date(2025, 6, 2)), ("ed", date(2026, 10, 9))]
VETERANS = ["ada", "bo", "cy", "di"]
STATES = {  # id: (name, Linear type, category)
    "state-backlog": ("Backlog", "backlog", "backlog"),
    "state-todo": ("Todo", "unstarted", "todo"),
    "state-in-progress": ("In Progress", "started", "active"),
    "state-in-review": ("In Review", "started", "waiting"),
    "state-done": ("Done", "completed", "done"),
    "state-canceled": ("Canceled", "canceled", "canceled"),
}
LABEL = {"feature": "Feature", "defect": "Bug", "debt": "Tech Debt"}


def synth_config() -> TeamConfig:
    return TeamConfig(
        key="EXA", name="Example Synthetic Team", linear_team_id=TEAM_ID, linear_team_key="EXA",
        timezone=TZ, backfill_months=12,
        estimates=Estimates(scale="fibonacci", review=_ok()),
        cycles=Cycles(enabled=True, length_weeks=2, review=_ok()),
        workflow=Workflow(states={k: v[2] for k, v in STATES.items()},
                          names={k: v[0] for k, v in STATES.items()}, review=_ok()),
        work_types=WorkTypes(labels={"Feature": "feature", "Bug": "defect",
                                     "Tech Debt": "debt", "Risk": "risk"},
                             default="feature", review=_ok()),
        incidents=Incidents(review=_ok()),
        repos=[RepoConfig(name=REPO, deploy_source="deployments", environment="production",
                          attribution="linked_linear_team", review=_ok())],
        people=[Person(id=pid, name=f"{pid.capitalize()} Synth", github=f"{pid}-synth",
                       linear_id=f"lin-{pid}", email=f"{pid}@example.com",
                       company_start=start, team_start=start, review=_ok())
                for pid, start in PEOPLE],
    )


# ------------------------------------------------------------------------ helpers


def at(week: int, day: int, hour: int = 15, minute: int = 0) -> datetime:
    """UTC instant on weekday `day` (0 = Mon) of ISO week 2026-W`week`."""
    d = date.fromisocalendar(2026, week, 1) + timedelta(days=day)
    return datetime.combine(d, time(hour, minute), tzinfo=UTC)


def week_of(t: datetime) -> str:
    return week_id(t, TZ)


def sha(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


def cycle_of_week(week: int) -> int:
    return (week - FIRST_WEEK) // 2 + 1


def synth_cycles() -> list[Cycle]:
    out = []
    for n in range(1, cycle_of_week(LAST_WEEK) + 1):
        w = FIRST_WEEK + 2 * (n - 1)
        out.append(Cycle(id=f"cyc-{n}", team_id=TEAM_ID, number=n,
                         starts_at=week_period(f"2026-W{w:02d}", TZ).start,
                         ends_at=week_period(f"2026-W{w + 1:02d}", TZ).end))
    return out


# ------------------------------------------------------------------------ issue plan

# Templates: (cycle time days, active days, points, work type); waiting = ct - active.
T = {
    "A": (2.0, 1.5, 2.0, "feature"),
    "B": (3.0, 2.0, 3.0, "feature"),
    "C": (1.0, 1.0, 1.0, "defect"),
    "D": (4.0, 2.0, 5.0, "debt"),
    "E": (1.5, 1.0, 2.0, "defect"),
}


@dataclass
class Spec:
    week: int  # week listed under (done week; W47 for open items)
    done: datetime | None
    ct: float = 0.0
    active: float = 0.0
    pts: float = 0.0
    wtype: str = "feature"
    role: str = ""
    created: datetime | None = None
    cycle: int | None = -1  # current cycle number; -1 = cycle of `week`; None = no cycle
    states: list[tuple[datetime, str]] | None = None  # explicit transitions (else derived)
    extra_events: list[tuple[datetime, str, object, object]] = field(default_factory=list)
    labels: list[str] | None = None  # default: [LABEL[wtype]]
    relations: list[str] = field(default_factory=list)  # roles of related issues


def t(tag: str, week: int, day: int, hour: int = 15, **kw) -> Spec:
    ct, act, pts, wt = T[tag]
    return Spec(week=week, done=at(week, day, hour), ct=ct, active=act, pts=pts, wtype=wt, **kw)


def _plan() -> list[Spec]:
    """Every issue in key order (EXA-101, EXA-102, ...), grouped by week."""
    cyc3_end = synth_cycles()[2].ends_at
    return [
        t("A", 22, 0), t("B", 22, 2), t("C", 22, 4),
        t("B", 23, 0), t("C", 23, 1), t("A", 23, 3), t("D", 23, 4),
        # cycle-2: committed 2 + 3 + 3 + 2 + 1 = 11 at start; EXA-109 re-estimated 3 -> 5
        t("A", 24, 0),
        t("B", 24, 3, role="reestimated", extra_events=[(at(24, 1, 10), "estimate", 3.0, 5.0)]),
        t("B", 25, 0), t("A", 25, 2), t("C", 25, 4),
        # cycle-3: committed 5 + 3 + 3 + 2 + 3 (carryover) = 16, 13 done; 3 points added
        t("D", 26, 0), t("B", 26, 1),
        t("B", 26, 4, role="scope_added", created=at(25, 2, 9),
          extra_events=[(at(26, 0, 8), "cycle", None, "cyc-3")]),
        t("B", 27, 0), t("A", 27, 1),
        Spec(28, at(28, 1), 5.0, 3.0, 3.0, "feature", role="carryover", created=at(25, 4, 9),
             extra_events=[(cyc3_end + timedelta(hours=1), "cycle", "cyc-3", "cyc-4")]),
        t("A", 28, 3), t("C", 28, 4),
        t("A", 29, 0), t("B", 29, 1), t("C", 29, 3), t("D", 29, 4),
        t("B", 30, 0), t("C", 30, 2),
        Spec(30, None, pts=2.0, role="canceled",
             states=[(at(30, 0, 9), "state-in-progress"), (at(30, 2, 12), "state-canceled")]),
        t("A", 30, 4),
        t("A", 31, 0), t("B", 31, 2), t("D", 31, 4),
        t("C", 32, 0), t("A", 32, 1), t("B", 32, 3), t("E", 32, 4),
        t("A", 33, 0),
        Spec(33, at(33, 2), 5.25, 4.25, 2.0, "defect", role="reopened",
             states=[(at(32, 4, 9), "state-in-progress"), (at(33, 0, 9), "state-in-review"),
                     (at(33, 0, 15), "state-done"), (at(33, 1, 9), "state-in-progress"),
                     (at(33, 2, 15), "state-done")]),
        t("B", 33, 3),
        t("B", 34, 1), t("C", 34, 3),
        t("A", 35, 0), t("B", 35, 1), t("C", 35, 3), t("D", 35, 4),
        t("E", 36, 0), t("A", 36, 2), t("B", 36, 4),
        t("B", 37, 0), t("D", 37, 1), t("C", 37, 3), t("A", 37, 4),
        t("A", 38, 1), t("C", 38, 3),
        t("B", 39, 0), t("A", 39, 1), t("E", 39, 3), t("D", 39, 4),
        t("C", 40, 0), t("B", 40, 2), t("A", 40, 4),
        t("A", 41, 0), t("B", 41, 2), t("C", 41, 4),
        t("B", 42, 0, role="incident_target"), t("A", 42, 1), t("D", 42, 3), t("C", 42, 4),
        t("A", 43, 0),
        Spec(43, at(43, 2), 1.0, 1.0, 1.0, "defect", role="incident", created=at(43, 1, 8),
             labels=["incident", "Bug"], relations=["incident_target"]),
        t("B", 43, 3),
        t("A", 44, 0), t("B", 44, 2), t("C", 44, 4),
        # W45: the six flow-target items
        Spec(45, at(45, 0), 1.0, 1.0, 1.0, "defect", role="w45_1"),
        Spec(45, at(45, 1), 1.5, 1.0, 2.0, "feature", role="w45_2"),
        Spec(45, at(45, 2), 2.0, 1.0, 3.0, "feature", role="w45_3"),
        Spec(45, at(45, 3), 3.0, 2.0, 3.0, "defect", role="w45_4"),
        Spec(45, at(45, 4), 4.0, 2.4, 3.0, "feature", role="w45_5"),
        Spec(45, at(45, 4, 16), 5.0, 2.5, 5.0, "feature", role="w45_6"),
        t("B", 46, 1, role="w46_a"), t("A", 46, 1, 16, role="w46_b"), t("C", 46, 2, role="w46_c"),
        t("D", 46, 3),
        t("A", 47, 1, role="w47_a"), t("B", 47, 3),
        # open at NOW
        Spec(47, None, pts=3.0, role="open_active", states=[(at(47, 3, 9), "state-in-progress")]),
        Spec(47, None, pts=5.0, wtype="defect", role="open_waiting",
             states=[(at(47, 0, 9), "state-in-progress"), (at(47, 4, 9), "state-in-review")]),
        Spec(47, None, pts=2.0, role="open_todo", cycle=None, created=at(47, 2, 9), states=[]),
    ]


def _home_cycle(sp: Spec) -> int | None:
    return cycle_of_week(sp.week) if sp.cycle == -1 else sp.cycle


def _transitions(sp: Spec) -> list[tuple[datetime, str]]:
    if sp.states is not None:
        return sp.states
    first = sp.done - timedelta(days=sp.ct)
    out = [(first, "state-in-progress")]
    if sp.ct > sp.active:
        out.append((first + timedelta(days=sp.active), "state-in-review"))
    out.append((sp.done, "state-done"))
    return out


def _build_issues(cfg: TeamConfig, cycles: dict[int, Cycle]):
    plan = _plan()
    keys = {i: f"EXA-{101 + i}" for i in range(len(plan))}
    role_key = {sp.role: keys[i] for i, sp in enumerate(plan) if sp.role}
    last_in_week = {}
    for i, sp in enumerate(plan):
        if sp.done is not None and (sp.week not in last_in_week or sp.done >= plan[last_in_week[sp.week]].done):
            last_in_week[sp.week] = i
    issues, events = [], []
    for i, sp in enumerate(plan):
        key = keys[i]
        iid = f"exa-{101 + i}"
        trans = _transitions(sp)
        home = _home_cycle(sp)
        if sp.created is not None:
            created = sp.created
        else:
            anchor = min([cycles[home].starts_at] + [a for a, _ in trans[:1]])
            created = anchor - timedelta(days=3)
        evs: list[tuple[datetime, str, object, object]] = []
        prev = "state-todo"
        for when, to in trans:
            evs.append((when, "state", prev, to))
            prev = to
        evs += sp.extra_events
        evs.sort(key=lambda e: e[0])
        for j, (when, kind, frm, to) in enumerate(evs):
            events.append(IssueEvent(id=f"{iid}:h{j:02d}:{kind}", issue_id=iid, at=when,
                                     kind=kind, from_value=frm, to_value=to))
        estimate = sp.pts
        for _, kind, _, to in evs:
            if kind == "estimate":
                estimate = to
        started = next((w for w, s in trans if s == "state-in-progress"), None)
        final = trans[-1][1] if trans else "state-todo"
        if sp.week >= 42 and last_in_week.get(sp.week) == i:
            assignee = "ed"
        else:
            assignee = VETERANS[i % 4]
        issues.append(Issue(
            id=iid, key=key, team_id=TEAM_ID, title=f"Synthetic work item {key}",
            cycle_id=None if home is None else cycles[home].id,
            estimate=estimate, labels=sp.labels if sp.labels is not None else [LABEL[sp.wtype]],
            assignee_id=f"lin-{assignee}", creator_id=f"lin-{assignee}", state_id=final,
            created_at=created, started_at=started,
            completed_at=sp.done if final == "state-done" else None,
            canceled_at=trans[-1][0] if final == "state-canceled" else None,
            updated_at=max([created] + [e[0] for e in evs]),
            relations=[Relation(type="related", issue_id=f"exa-{role_key[r][4:]}") for r in sp.relations],
        ))
    return issues, events, role_key


# ------------------------------------------------------------------------ GitHub plan

REVIEW_HOURS = [2.0, 4.0, 6.0, 3.0, 5.0, 24.0, 1.0, 8.0]  # background PR n: REVIEW_HOURS[n % 8]


@dataclass
class PrSpec:
    number: int
    key: str | None
    created: datetime
    merged: datetime
    first_commit: datetime
    review_at: datetime | None
    title: str = ""
    body: str = ""
    reverts: int | None = None


def _pr_specs(issues: list[Issue], role_key: dict[str, str]) -> list[PrSpec]:
    by_key = {i.key: i for i in issues}
    out: list[PrSpec] = []
    # Background: one PR per week W22-W43, linked to the week's first done item.
    for w in range(22, 44):
        n = 18 + (w - 22)
        first = min((i for i in issues if i.completed_at and week_of(i.completed_at) == f"2026-W{w}"),
                    key=lambda i: i.completed_at)
        h = REVIEW_HOURS[n % 8]
        merged = first.completed_at - timedelta(hours=1)
        created = merged - timedelta(hours=h + 3)
        out.append(PrSpec(n, first.key, created, merged, created - timedelta(hours=2),
                          created + timedelta(hours=h)))
    out.append(PrSpec(40, None, at(44, 1, 8), at(44, 2, 10), at(44, 1, 7), at(44, 1, 10),
                      title="Bump dependencies", body="Routine dependency update."))
    # W45: review hours 3, 5, 8 and one unreviewed.
    for n, role, created_h, review_h in ((41, "w45_1", 8, 3), (42, "w45_2", 8, 5),
                                         (43, "w45_3", 5, 8), (44, "w45_4", 8, None)):
        done = by_key[role_key[role]].completed_at
        created = done.replace(hour=created_h)
        out.append(PrSpec(n, role_key[role], created, done.replace(hour=14),
                          created - timedelta(hours=2),
                          None if review_h is None else created + timedelta(hours=review_h)))
    # W46: shipped by dep-7 (Wed 12:00Z) with lead times 40, 30, 20 h.
    out.append(PrSpec(45, role_key["w46_a"], at(46, 0, 21), at(46, 1, 10), at(46, 0, 20), at(46, 1, 9)))
    out.append(PrSpec(46, role_key["w46_b"], at(46, 1, 7), at(46, 1, 12), at(46, 1, 6), at(46, 1, 10)))
    out.append(PrSpec(47, role_key["w46_c"], at(46, 1, 17), at(46, 2, 9), at(46, 1, 16), at(46, 2, 8)))
    # W47: revert of #46, and one ordinary PR.
    k46 = role_key["w46_b"]
    out.append(PrSpec(48, k46, at(47, 0, 8), at(47, 0, 10), at(47, 0, 8), at(47, 0, 9),
                      title=f'Revert "{k46} {by_key[k46].title}"', reverts=46))
    out.append(PrSpec(49, role_key["w47_a"], at(47, 1, 7), at(47, 1, 14), at(47, 1, 5), at(47, 1, 11)))
    return out


def merge_sha(n: int) -> str:
    return sha(f"{REPO}#{n}:merge")


def _build_github(issues: list[Issue], role_key: dict[str, str]):
    by_key = {i.key: i for i in issues}
    gh = {f"lin-{p}": f"{p}-synth" for p, _ in PEOPLE}
    prs, reviews = [], []
    for s in _pr_specs(issues, role_key):
        author_id = by_key[s.key].assignee_id if s.key and s.reverts is None else "lin-di"
        author = gh[author_id]
        pid = author_id[4:]
        reviewer = VETERANS[(VETERANS.index(pid) + 1) % 4] if pid in VETERANS else "ada"
        title = s.title or f"{s.key} {by_key[s.key].title}"
        body = s.body or f"Closes {s.key}."
        reverts_shas = []
        if s.reverts is not None:
            reverts_shas = [merge_sha(s.reverts)]
            body = f"This reverts commit {merge_sha(s.reverts)}."
        pr_id = f"{REPO}#{s.number}"
        prs.append(PullRequest(
            id=pr_id, repo=REPO, number=s.number, author=author, title=title, body=body,
            head_ref=f"{pid}/{(s.key or 'deps').lower()}-{s.number}", created_at=s.created,
            merged_at=s.merged, merge_commit_sha=merge_sha(s.number), first_commit_at=s.first_commit,
            additions=10 * s.number, deletions=3 * s.number,
            linear_keys=[s.key] if s.key else [], reverts_shas=reverts_shas, updated_at=s.merged,
            files=[f"src/app/module_{s.number % 5}.py"],
        ))
        if s.review_at is not None:
            reviews.append(PrReview(id=f"{pr_id}:rev-{s.number}01", pr_id=pr_id,
                                    author=f"{reviewer}-synth", state="APPROVED",
                                    submitted_at=s.review_at))
    for s in _pr_specs(issues, role_key):
        if s.key and s.reverts is None:
            i = by_key[s.key]
            by_key[s.key] = i.model_copy(update={
                "pr_urls": [*i.pr_urls, f"https://github.com/{REPO}/pull/{s.number}"]})
    issues[:] = [by_key[i.key] for i in issues]
    return prs, reviews


DEPLOYS = [  # (n, at, shipped PR numbers, baseline)
    (1, at(41, 0, 10), [], True),
    (2, at(41, 4, 17), [37], False),
    (3, at(42, 4, 17), [38], False),
    (4, at(43, 4, 17), [39], False),
    (5, at(44, 4, 17), [40], False),
    (6, at(45, 4, 17), [41, 42, 43, 44], False),
    (7, at(46, 2, 12), [45, 46, 47], False),
    (8, at(46, 3, 10), [], False),
    (9, at(46, 3, 15), [], False),
    (10, at(46, 4, 11), [], False),
    (11, at(47, 0, 15), [48], False),
    (12, at(47, 4, 11), [49], False),
]


def _build_deploys() -> list[Deploy]:
    out = []
    for n, when, shipped, baseline in DEPLOYS:
        direct = sha(f"{REPO}:direct-{n}")
        shas = [] if baseline else [merge_sha(p) for p in shipped] + [direct]
        out.append(Deploy(id=f"{REPO}:dep-{n}", repo=REPO, sha=direct, at=when,
                          environment="production", source="deployments", status="success",
                          commit_shas=shas, baseline=baseline))
    return out


# ------------------------------------------------------------------------ public API


def synth_team(seed: int = 1) -> SynthData:
    """The synthetic team. Fully hand-specified; `seed` does not change the data."""
    cfg = synth_config()
    cycles = synth_cycles()
    issues, events, role_key = _build_issues(cfg, {c.number: c for c in cycles})
    prs, reviews = _build_github(issues, role_key)
    states = [State(id=k, team_id=TEAM_ID, name=v[0], type=v[1]) for k, v in STATES.items()]
    return SynthData(config=cfg, issues=issues, events=events, cycles=cycles, states=states,
                     prs=prs, reviews=reviews, deploys=_build_deploys())


def _unlinked_incident() -> tuple[Issue, list[IssueEvent]]:
    iid = "exa-900"
    created, started, done = at(46, 2, 13), at(46, 2, 14), at(46, 3, 9)
    issue = Issue(id=iid, key="EXA-900", team_id=TEAM_ID, title="Unlinked incident",
                  cycle_id="cyc-13", estimate=None, labels=["incident"], assignee_id="lin-ada",
                  state_id="state-done", created_at=created, started_at=started,
                  completed_at=done, updated_at=done)
    evs = [IssueEvent(id=f"{iid}:h00:state", issue_id=iid, at=started, kind="state",
                      from_value="state-todo", to_value="state-in-progress"),
           IssueEvent(id=f"{iid}:h01:state", issue_id=iid, at=done, kind="state",
                      from_value="state-in-progress", to_value="state-done")]
    return issue, evs


def _scope_removed_item() -> tuple[Issue, list[IssueEvent]]:
    """EXA-901: committed to cycle-5 at start (2 pts), re-estimated to 3 on Tue W30, removed
    from the cycle (to no cycle) on Wed W30, never done -> cycle-5 scope_removed 3 (n=1)."""
    iid = "exa-901"
    created = at(29, 0, 8)
    issue = Issue(id=iid, key="EXA-901", team_id=TEAM_ID, title="Dropped from cycle", cycle_id=None,
                  estimate=3.0, assignee_id="lin-ada", state_id="state-todo",
                  created_at=created, updated_at=at(30, 2, 10))
    evs = [IssueEvent(id=f"{iid}:h00:cycle", issue_id=iid, at=at(29, 1, 9), kind="cycle",
                      from_value=None, to_value="cyc-5"),
           IssueEvent(id=f"{iid}:h01:estimate", issue_id=iid, at=at(30, 1, 9), kind="estimate",
                      from_value=2.0, to_value=3.0),
           IssueEvent(id=f"{iid}:h02:cycle", issue_id=iid, at=at(30, 2, 10), kind="cycle",
                      from_value="cyc-5", to_value=None)]
    return issue, evs


def synth_weeks() -> list[Period]:
    return [week_period(f"2026-W{w:02d}", TZ) for w in range(FIRST_WEEK, LAST_WEEK + 1)]


def synth_ctx(*, cycles_enabled: bool = True, weeks: int | None = None, extra_prs=(),
              bot_review_on: int | None = None, extra_incident_unlinked: bool = False,
              extra_scope_removed: bool = False, now=None,
              attribution: str | None = None, extra_reviews=(),
              left_person: str | None = None) -> ComputeContext:
    """`attribution` overrides the repo attribution mode (e.g. "whole_repo", under which
    dep-8/9/10 count as team deploys: W46 has 4 non-baseline deploys, CFR 1/4).
    `extra_reviews` appends PrReviews; `left_person` gives that person team_end 2026-11-16
    (Mon W47), so they are not a member at the end of W47."""
    d = synth_team()
    team = d.config
    team.cycles.enabled = cycles_enabled
    if attribution is not None:
        for repo in team.repos:
            repo.attribution = attribution
    if left_person is not None:
        next(p for p in team.people if p.id == left_person).team_end = date(2026, 11, 16)
    issues, events = list(d.issues), list(d.events)
    if extra_incident_unlinked:
        inc, evs = _unlinked_incident()
        issues.append(inc)
        events += evs
    if extra_scope_removed:
        dropped, evs = _scope_removed_item()
        issues.append(dropped)
        events += evs
    prs = [*d.prs, *extra_prs]
    reviews = [*d.reviews, *extra_reviews]
    if bot_review_on is not None:
        pr = next(p for p in prs if p.number == bot_review_on)
        reviews.append(PrReview(id=f"{pr.id}:rev-bot", pr_id=pr.id, author=BOT, state="COMMENTED",
                                submitted_at=pr.created_at + timedelta(hours=1)))
    all_weeks = synth_weeks()
    return ComputeContext(
        team=team, catalogue=load_catalogue(CATALOGUE), issues=issues, events=events,
        cycles=d.cycles, states=d.states, prs=prs, reviews=reviews, deploys=d.deploys,
        timelines=build_timelines(issues, events, team, now=NOW),
        weeks=all_weeks[-weeks:] if weeks else all_weeks,
        cycle_periods=cycle_periods(d.cycles) if cycles_enabled else [],
        now=now or NOW, data_as_of=dict(DATA_AS_OF),
    )


def synth_store(tmp_path: Path) -> JsonlStore:
    d = synth_team()
    store = JsonlStore(tmp_path)
    store.upsert([*d.issues, *d.events, *d.cycles, *d.states, *d.prs, *d.reviews, *d.deploys])
    return store


def by_id(rows: list[MetricRow], period: str | Period) -> dict[str, MetricRow]:
    pid = period if isinstance(period, str) else period.id
    return {r.metric_id: r for r in rows if r.period == pid and r.segment is None}


def first(rows: list[MetricRow], metric_id: str) -> MetricRow:
    return next(r for r in rows if r.metric_id == metric_id)


# ------------------------------------------------------------------------ docs


def _fmt(x: float | None) -> str:
    return "-" if x is None else f"{x:g}"


def render_table(d: SynthData) -> str:
    """The weekly table embedded in this module's docstring."""
    tls = build_timelines(d.issues, d.events, d.config, now=NOW)
    issues = {i.id: i for i in d.issues}
    pr_of: dict[str, list[int]] = defaultdict(list)
    for p in d.prs:
        if not p.reverts_shas:
            for k in p.linear_keys:
                pr_of[k].append(p.number)
    sha_pr = {p.merge_commit_sha: p.number for p in d.prs}
    out: list[str] = []
    for w in range(FIRST_WEEK, LAST_WEEK + 1):
        wid = f"2026-W{w:02d}"
        done = sorted((tl for tl in tls.values() if tl.done_at and week_of(tl.done_at) == wid),
                      key=lambda tl: tl.done_at)
        pts = sum(tl.points or 0 for tl in done)
        out.append(f"{wid} cycle-{cycle_of_week(w)}  done {len(done)}, {pts:g} pts")
        for tl in done:
            i = issues[tl.issue_id]
            day = DAYS[tl.done_at.weekday()]
            hhmm = "" if (tl.done_at.hour, tl.done_at.minute) == (15, 0) else f" {tl.done_at:%H:%M}Z"
            ct = (tl.done_at - tl.first_active_at).total_seconds() / 86400
            prs = "".join(f" #{n}" for n in pr_of[i.key])
            out.append(f"  {i.key} {tl.work_type} {_fmt(tl.points)} ct={_fmt(ct)} "
                       f"a={_fmt(tl.active_seconds / 86400)} w={_fmt(tl.waiting_seconds / 86400)} "
                       f"{day}{hhmm}{prs}")
        for tl in tls.values():
            if tl.canceled and week_of(tl.categories[-1][0]) == wid:
                out.append(f"  canceled: {issues[tl.issue_id].key} {_fmt(tl.points)} pts")
        merged = sorted((p for p in d.prs if p.merged_at and week_of(p.merged_at) == wid),
                        key=lambda p: p.number)
        if merged:
            parts = []
            for p in merged:
                rs = [r.submitted_at for r in d.reviews if r.pr_id == p.id and r.author != p.author]
                rv = _fmt((min(rs) - p.created_at).total_seconds() / 3600) if rs else "-"
                parts.append(f"#{p.number} {p.linear_keys[0] if p.linear_keys else 'no-ticket'} review={rv}")
            out.append("  PRs: " + ", ".join(parts))
        deps = sorted((x for x in d.deploys if week_of(x.at) == wid), key=lambda x: x.at)
        if deps:
            parts = []
            for x in deps:
                shipped = [f"#{sha_pr[s]}" for s in x.commit_shas if s in sha_pr]
                what = "baseline" if x.baseline else (" ".join(shipped) or "direct commits only")
                parts.append(f"{x.id.split(':')[1]} {DAYS[x.at.weekday()]} {x.at:%H:%M}Z <- {what}")
            out.append("  deploys: " + "; ".join(parts))
    out.append("open at NOW:")
    for tl in sorted(tls.values(), key=lambda tl: issues[tl.issue_id].key):
        if tl.done_at is None and not tl.canceled:
            i = issues[tl.issue_id]
            out.append(f"  {i.key} {tl.work_type} {_fmt(tl.points)} {tl.category_at(NOW)} "
                       f"a={_fmt(tl.active_seconds / 86400)} w={_fmt(tl.waiting_seconds / 86400)} "
                       f"cycle={i.cycle_id or '-'}")
    return "\n".join(out)
