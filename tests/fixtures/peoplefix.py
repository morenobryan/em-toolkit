"""Compact EXA people-signal fixtures: people, issues, attributed history, comments, PRs, reviews and time off.

`people_ctx(specs, now)` builds a store and a `ComputeContext` for the synthetic EXA team
(Europe/Berlin). Every key of `specs` is optional:

    {"people": [{"id": "ada", "team_start": date, "team_end": date | None, "linear_id": ...,
                 "github": ..., "internal_transfer": bool, ...}],   # default: the synth people
     "estimates": "none",                                          # turn estimates off
     "history": [{"count": 8, "points": 3, "cycle_days": 7.0, "assignee": "bo",
                  "done_days_ago": 10}],                            # completed issues for P85s
     "issues": [{"id", "key", "title", "assignee", "points", "state", "created", "started",
                 "started_by", "done", "events", "comments", "relations", "labels", "project", "milestone",
                 "legacy"}],
     "prs": [{"number", "author", "keys", "created", "first_commit", "updated", "merged"}],
     "reviews": [{"pr": number, "author", "at", "state"}],
     "time_off": [{"person", "start", "end", "half_day", "source"}],
     "snapshots": True}                                            # write estimation rows

Actors ("assignee", "started_by", "by"): a person id maps to that person's Linear id; any
other string is used verbatim as a Linear user id (e.g. "lin-bryan"); None means no actor.

Issue keys:
- "state": "todo" | "active" (In Progress) | "waiting" (In Review) | "done" | "canceled".
  Default "active" when "started" is given, else "todo".
- "started": when it moved Todo -> In Progress, by "started_by" (default: the assignee).
- "done": when it moved to Done (state "done"), by the assignee.
- "events": extra [{"at", "kind", "from", "to", "by"}] history entries.
- "comments": [{"at", "by"}] comment metadata (no body).
- "relations": [("blocks", other_issue_id)]: this issue blocks the other one.
- "labels", "project", "milestone": label names, project id and milestone id.
- "legacy": True strips every actor from the history and stores no comments, like data
  synced before actors existed.

"history" entries create `count` done issues with the given points and cycle time, done
`done_days_ago` days before `now` (default 10). With "snapshots" (default True) the
estimation rows (`estimation.cycle_time_by_size`) are computed and written to the store.
"""

from __future__ import annotations

import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from em.compute import build_context, write_snapshots
from em.config import Estimates, Person, load_catalogue
from em.metrics.estimation import compute_estimation
from em.metrics.rows import ComputeContext
from em.model import Issue, IssueComment, IssueEvent, PrReview, PullRequest, Relation
from em.plan.timeoff import TimeOff
from em.store.jsonl import JsonlStore
from fixtures.synth import CATALOGUE, REPO, TEAM_ID, _ok, synth_config

STATE_IDS = {"todo": "state-todo", "active": "state-in-progress", "waiting": "state-in-review",
             "done": "state-done", "canceled": "state-canceled"}


def _team(specs: dict):
    cfg = synth_config()
    if "people" in specs:
        people = []
        for p in specs["people"]:
            pid = p["id"]
            base = dict(id=pid, name=f"{pid.capitalize()} Synth", github=f"{pid}-synth",
                        linear_id=f"lin-{pid}", team_start=date(2025, 1, 6), review=_ok())
            people.append(Person(**{**base, **p}))
        cfg = cfg.model_copy(update={"people": people})
    if specs.get("estimates") == "none":
        cfg = cfg.model_copy(update={"estimates": Estimates(scale="none", review=_ok())})
    return cfg


def _actor(team, who: str | None) -> str | None:
    if who is None:
        return None
    person = next((p for p in team.people if p.id == who), None)
    return person.linear_id if person else who


def _state_event(iid: str, n: int, at: datetime, frm: str, to: str, actor: str | None) -> IssueEvent:
    return IssueEvent(id=f"{iid}:ev:{n}", issue_id=iid, at=at, kind="state", from_value=frm, to_value=to,
                      actor_id=actor)


def _issue(spec: dict, team, now: datetime) -> tuple[Issue, list[IssueEvent], list[IssueComment]]:
    iid = spec["id"]
    assignee = _actor(team, spec.get("assignee"))
    started, done = spec.get("started"), spec.get("done")
    created = spec.get("created") or (started or now) - timedelta(days=1)
    state = spec.get("state") or ("done" if done else "active" if started else "todo")
    events: list[IssueEvent] = []
    if started is not None:
        by = _actor(team, spec["started_by"]) if "started_by" in spec else assignee
        events.append(_state_event(iid, len(events), started, "state-todo", "state-in-progress", by))
    if done is not None:
        events.append(_state_event(iid, len(events), done, "state-in-progress", "state-done", assignee))
    for e in spec.get("events", []):
        events.append(IssueEvent(id=f"{iid}:ev:{len(events)}", issue_id=iid, at=e["at"], kind=e["kind"],
                                 from_value=e.get("from"), to_value=e.get("to"),
                                 actor_id=_actor(team, e.get("by"))))
    comments = [IssueComment(id=f"{iid}:c:{n}", issue_id=iid, author_id=_actor(team, c.get("by")),
                             created_at=c["at"])
                for n, c in enumerate(spec.get("comments", []))]
    if spec.get("legacy"):
        events = [e.model_copy(update={"actor_id": None}) for e in events]
        comments = []
    stamps = [created, *(e.at for e in events), *(c.created_at for c in comments)]
    issue = Issue(
        id=iid, key=spec.get("key", f"EXA-{iid}"), team_id=TEAM_ID, title=spec.get("title", f"Task {iid}"),
        estimate=spec.get("points"), assignee_id=assignee, state_id=STATE_IDS[state], created_at=created,
        started_at=started, completed_at=done if state == "done" else None, updated_at=max(stamps),
        relations=[Relation(type=t, issue_id=other) for t, other in spec.get("relations", [])],
        labels=list(spec.get("labels", [])), project_id=spec.get("project"),
        project_milestone_id=spec.get("milestone"),
    )
    return issue, events, comments


def _history(entry: dict, n0: int, now: datetime) -> list[dict]:
    done = now - timedelta(days=entry.get("done_days_ago", 10))
    started = done - timedelta(days=entry["cycle_days"])
    return [{"id": f"h{n0 + k}", "assignee": entry.get("assignee", "bo"), "points": entry.get("points"),
             "started": started - timedelta(minutes=k), "done": done - timedelta(minutes=k)}
            for k in range(entry["count"])]


def _pr(spec: dict, now: datetime) -> PullRequest:
    created = spec.get("created", now - timedelta(days=1))
    return PullRequest(
        id=f"{REPO}#{spec['number']}", repo=REPO, number=spec["number"], author=spec["author"],
        title=spec.get("title", f"PR {spec['number']}"), body="", head_ref=f"branch-{spec['number']}",
        created_at=created, merged_at=spec.get("merged"), first_commit_at=spec.get("first_commit"),
        additions=1, deletions=1, linear_keys=list(spec.get("keys", [])),
        updated_at=spec.get("updated", created),
    )


def people_ctx(specs: dict, now: datetime, store_root=None) -> tuple[ComputeContext, JsonlStore]:
    """Store + context for the EXA team holding exactly the given records.
    The store lives in `store_root` (a fresh temp dir when omitted)."""
    root = Path(store_root) if store_root is not None else Path(tempfile.mkdtemp(prefix="peoplefix-"))
    store = JsonlStore(root)
    team = _team(specs)
    issue_specs: list[dict] = []
    for entry in specs.get("history", []):
        issue_specs += _history(entry, len(issue_specs), now)
    issue_specs += specs.get("issues", [])
    records: list = []
    for spec in issue_specs:
        issue, events, comments = _issue(spec, team, now)
        records += [issue, *events, *comments]
    records += [_pr(p, now) for p in specs.get("prs", [])]
    records += [PrReview(id=f"{REPO}#{r['pr']}:r{n}", pr_id=f"{REPO}#{r['pr']}", author=r["author"],
                         state=r.get("state", "COMMENTED"), submitted_at=r["at"])
                for n, r in enumerate(specs.get("reviews", []))]
    records += [TimeOff(id=f"{t.get('source', 'manual')}:{t['person']}:{t['start']}:{t['end']}",
                        person=t["person"], start=t["start"], end=t["end"], half_day=t.get("half_day", False),
                        source=t.get("source", "manual"), recorded_at=now)
                for t in specs.get("time_off", [])]
    if records:
        store.upsert(records)
    ctx = build_context(store, team, load_catalogue(CATALOGUE), now, {"linear": now, "github": now})
    if specs.get("snapshots", True):
        write_snapshots(store, compute_estimation(ctx))
    return ctx, store
