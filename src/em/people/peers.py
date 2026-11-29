"""Peer-level output ranges for calibration context (spec section 7.6). Off until approval is recorded.

Peer data comes from other teams' Linear teams and GitHub repos, synced read-only into a separate
store root, `<data>/peers/`. It is used only to build each level's P25-P75 range. Nothing here
outputs a peer's name, identity or individual value, and nothing is ordered by person.

Engineers are identities (`linear:<id>` or `github:<login>`, from `LevelEntry`): the Linear
measures use Linear identities and the GitHub measures use GitHub identities, so one person with
both entries never counts twice in a measure. Bryan's reports are in their level's range, from the
team store only; their identities are skipped in the peer store.

Measures, over the last `window_weeks` closed weeks (team timezone):

- `items_per_available_week`: done issues by assignee over available weeks;
- `cycle_time_small`: median calendar days from start to done for items estimated 1 to 3, or all
  items when the team does not estimate;
- `prs_merged_per_week`: merged PRs by author over available weeks;
- `reviews_given_per_week`: reviews by reviewer on someone else's PR (no bots) over available weeks.

Available weeks: for a report, the window weeks they were on the team, each weighted by availability
when the week's time off is known (otherwise 1, not adjusted). For a peer, the weeks from their first
active week to the window end; peers have no time-off data, so they are never adjusted. A range that
includes any peer uses every report's unadjusted rate too, in the range and for the report's own
position, so like is compared with like. Cycle time is never availability-adjusted.

Only engineers with at least `min_active_weeks` active weeks (a week with any activity of that
measure's kind) count, and only reports who could get a signal today (`person_status` "ok": not
ramping, mapped, on the team). A level with fewer than `min_peers` such engineers who are not
Bryan's reports gives `not_enough_peers` (Ruling P16), with the count given only as "fewer than N".

For one report, the window starts no earlier than their latest level change (a role change with a
level, or a level entry's `since`); fewer than `min_active_weeks` weeks left gives
`not_enough_history_at_level`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Literal, get_args
from zoneinfo import ZoneInfo

from em.compare.sync import error_category
from em.config import Person, TeamConfig
from em.metrics.attribution import is_bot, same_login
from em.metrics.timeline import points
from em.model import Issue, PrReview, PullRequest, Record, TeamSettings, TimeOffCoverage
from em.people.availability import week_availability, week_known
from em.people.config import PeopleConfig, load_people
from em.people.roles import LevelEntry, RoleChange, identity_key, level_on
from em.people.stuck import person_status
from em.periods import Period, weeks_between
from em.pipeline import sync_explicit
from em.plan.timeoff import active_time_off
from em.stats.summary import percentile
from em.store.jsonl import JsonlStore
from em.team import local_dates

DISABLED_REASON = "Peer comparison is off until access and approval are confirmed"
CAVEAT = "Output depends on the kind of work. Compare within the same kind of role before drawing conclusions."
NOT_ADJUSTED = ("Not adjusted for availability: peers on other teams have no time-off data, and cycle time "
                "is in calendar days.")
PEERS_ROOT = "peers"
SMALL_MIN, SMALL_MAX = 1, 3  # "small" items: estimate 1 to 3

PeerMeasure = Literal["items_per_available_week", "cycle_time_small", "prs_merged_per_week",
                      "reviews_given_per_week"]
MEASURES: tuple[PeerMeasure, ...] = get_args(PeerMeasure)
KIND: dict[PeerMeasure, Literal["linear", "github"]] = {
    "items_per_available_week": "linear", "cycle_time_small": "linear",
    "prs_merged_per_week": "github", "reviews_given_per_week": "github"}
RATES = {"items_per_available_week", "prs_merged_per_week", "reviews_given_per_week"}


class PeersDisabled(Exception):
    """Peer comparison is off; nothing is synced or computed."""


def peers_store(data_dir: Path) -> JsonlStore:
    return JsonlStore(Path(data_dir) / PEERS_ROOT)


def _require_enabled(cfg: PeopleConfig) -> None:
    if not cfg.peers.enabled:
        raise PeersDisabled(DISABLED_REASON)


# ------------------------------------------------------------------ sync


def _minimal(rec: Record) -> Record | None:
    """What of a peer record is stored: only the fields the measures read."""
    if isinstance(rec, Issue):
        return rec.model_copy(update={"title": "", "labels": [], "relations": [], "pr_urls": [], "project_id": None,
                                      "cycle_id": None, "creator_id": None, "parent_id": None, "priority": None,
                                      "sort_order": None, "project_milestone_id": None, "url": None})
    if isinstance(rec, PullRequest):
        return rec.model_copy(update={"title": "", "body": "", "head_ref": "", "labels": [], "files": [],
                                      "linear_keys": [], "merge_commit_sha": None, "first_commit_at": None,
                                      "additions": 0, "deletions": 0, "reverts_shas": [], "reverts_pr": None})
    if isinstance(rec, (PrReview, TeamSettings)):
        return rec
    return None  # comments, history, users (names), projects, cycles, labels, states, deploys


def peer_sync(config_dir: Path, data_dir: Path, now: datetime, linear, github) -> dict:
    """Sync the configured peer Linear teams and repos into `<data>/peers/`, read-only.
    Raises PeersDisabled when peer comparison is off."""
    cfg = load_people(config_dir, data_dir)
    _require_enabled(cfg)
    months = cfg.peers.window_weeks // 4 + 2  # the window plus a margin
    results = sync_explicit(peers_store(data_dir), cfg.peers.linear_team_ids, cfg.peers.repos, now,
                            linear, github, months, keep=_minimal)
    # `error` is a fixed category; the raw text (it can name another team or repo) is `detail`, which
    # only `em person peers sync --detail` shows.
    sources = {s: {"ok": r.ok, "records": r.records, "error": error_category(r.error), "detail": r.error}
               for s, r in sorted(results.items())}
    failed = [s for s, r in results.items() if not r.ok]
    status = "ok" if not failed else "failed" if len(failed) == len(results) else "partial"
    return {"status": status, "sources": sources}


# ------------------------------------------------------------------ measures


@dataclass(frozen=True)
class _Sample:
    identity: str
    level: str
    report: str | None  # team person id; None for a peer
    active_weeks: int
    value: float | None
    adjusted: bool
    raw: float | None  # the unadjusted rate (every on-team week counts 1); equals value for peers


def _window(team: TeamConfig, now: datetime, n: int) -> list[Period]:
    weeks = weeks_between(now - timedelta(weeks=n + 1), now, team.timezone)
    return [w for w in weeks if w.end <= now][-n:]


def _index(window: list[Period], at: datetime | None) -> int | None:
    if at is None:
        return None
    return next((i for i, w in enumerate(window) if w.start <= at < w.end), None)


@dataclass(frozen=True)
class _Activity:
    """One identity's activity of one kind: per-window-week counts and small-item cycle days."""
    counts: dict[PeerMeasure, list[int]]
    cycle_days: list[float]

    def active(self) -> list[int]:
        """Window-week indices with any activity."""
        return [i for i, week in enumerate(zip(*self.counts.values())) if any(week)]


def _linear_activity(issues: Iterable[Issue], window: list[Period], small) -> _Activity:
    counts = [0] * len(window)
    days: list[float] = []
    for i in issues:
        if i.completed_at is None or i.canceled_at is not None:
            continue
        k = _index(window, i.completed_at)
        if k is None:
            continue
        counts[k] += 1
        if i.started_at is not None and small(i):
            days.append((i.completed_at - i.started_at).total_seconds() / 86400)
    return _Activity({"items_per_available_week": counts}, days)


def _github_activity(login: str, prs: list[PullRequest], reviews: list[PrReview], window: list[Period]) -> _Activity:
    authors = {p.id: p.author for p in prs}
    merged, given = [0] * len(window), [0] * len(window)
    if not is_bot(login):
        for p in prs:
            k = _index(window, p.merged_at)
            if k is not None and same_login(p.author, login):
                merged[k] += 1
        for r in reviews:
            k = _index(window, r.submitted_at)
            pr_author = authors.get(r.pr_id)
            if k is not None and same_login(r.author, login) and pr_author is not None \
                    and not same_login(pr_author, login):
                given[k] += 1
    return _Activity({"prs_merged_per_week": merged, "reviews_given_per_week": given}, [])


def _samples(act: _Activity, kind: str, identity: str, lvl: str, report: str | None,
             available: list[float] | None, adjusted: bool, on_team: list[bool] | None = None
             ) -> dict[PeerMeasure, _Sample]:
    """Samples for the measures of `kind`. `available` gives per-week availability and `on_team`
    the weeks on the team (reports); None means a peer: weeks from the first active week count as 1 each."""
    active = act.active()
    if available is None:
        weeks = len(next(iter(act.counts.values())))
        available = [1.0 if active and i >= active[0] else 0.0 for i in range(weeks)]
        on_team = [a > 0 for a in available]
    denom, raw_denom = sum(available), sum(1 for w in on_team or [] if w)
    out: dict[PeerMeasure, _Sample] = {}
    for m in MEASURES:
        if KIND[m] != kind:
            continue
        if m == "cycle_time_small":
            value = raw = percentile(act.cycle_days, 50)
            adj = False
        else:
            value = sum(act.counts[m]) / denom if denom > 0 else None
            raw = sum(act.counts[m]) / raw_denom if raw_denom > 0 else None
            adj = adjusted
        out[m] = _Sample(identity, lvl, report, len(active), value, adj, raw)
    return out


def _uses_estimates(team: TeamConfig) -> bool:
    return team.estimates_ok()


def _report_availability(team: TeamConfig, person: Person, window: list[Period], holidays: list[date],
                         time_off, coverage, changes) -> tuple[list[float], list[bool], bool]:
    """Per-week availability while on the team, the weeks on the team, and whether every counted
    week's time off is known."""
    out, on_team, known_all = [], [], True
    for w in window:
        days = local_dates(w, team.timezone)
        if person.team_start >= days[1] or (person.team_end is not None and person.team_end < days[0]):
            out.append(0.0)
            on_team.append(False)
            continue
        on_team.append(True)
        if week_known(person.id, days, coverage, time_off):
            out.append(week_availability(team, person.id, days, holidays, time_off, changes))
        else:
            known_all = False
            out.append(1.0)
    return out, on_team, known_all


def _all_samples(peer_store: JsonlStore, team_store: JsonlStore, team: TeamConfig, cfg: PeopleConfig,
                 levels: Iterable[LevelEntry], now: datetime, holidays: Iterable[date], since: date | None = None
                 ) -> tuple[list[Period], dict[PeerMeasure, list[_Sample]]]:
    """Every engineer's samples over the window; `since` drops the weeks that start before it."""
    pc = cfg.peers
    window = _window(team, now, pc.window_weeks)
    if since is not None:
        window = [w for w in window if local_dates(w, team.timezone)[0] >= since]
    today = now.astimezone(ZoneInfo(team.timezone)).date()
    holidays = list(holidays)
    in_force = {identity_key(e.identity): e.level
                for e in levels if e.since is None or e.since <= today}
    changes = team_store.load(RoleChange)
    time_off, coverage = active_time_off(team_store), team_store.load(TimeOffCoverage)
    out: dict[PeerMeasure, list[_Sample]] = {m: [] for m in MEASURES}

    def add(samples: dict[PeerMeasure, _Sample]) -> None:
        for m, s in samples.items():
            out[m].append(s)

    # Bryan's reports, from the team store.
    reported: set[str] = set()
    t_issues, t_prs, t_reviews = team_store.load(Issue), team_store.load(PullRequest), team_store.load(PrReview)
    est = _uses_estimates(team)

    def small_report(i: Issue) -> bool:
        if not est:
            return True
        p = points(i.estimate, team.estimates)
        return p is not None and SMALL_MIN <= p <= SMALL_MAX

    first, last = local_dates(window[0], team.timezone)[0] if window else today, today
    for person in team.people:
        if person.team_start > last or (person.team_end is not None and person.team_end < first):
            continue
        lin = f"linear:{person.linear_id}" if person.linear_id else None
        gh = f"github:{person.github.lower()}" if person.github else None
        reported |= {x for x in (lin, gh) if x}
        if person_status(SimpleNamespace(team=team, now=now), person.id) != "ok":  # type: ignore[arg-type]
            continue  # ramping, unmapped or off the team: not in any range
        lvl = level_on(team, person.id, today, changes) or in_force.get(lin or "") or in_force.get(gh or "")
        if lvl is None:
            continue
        avail, on_team, known = _report_availability(team, person, window, holidays, time_off, coverage, changes)
        if lin:
            act = _linear_activity((i for i in t_issues if i.assignee_id == person.linear_id), window, small_report)
            add(_samples(act, "linear", lin, lvl, person.id, avail, known, on_team))
        if gh:
            add(_samples(_github_activity(person.github, t_prs, t_reviews, window), "github", gh, lvl,
                         person.id, avail, known, on_team))

    # Peers, from the peer store; a report's identity there is skipped (counted once, above).
    p_issues, p_prs, p_reviews = peer_store.load(Issue), peer_store.load(PullRequest), peer_store.load(PrReview)
    no_estimates = {s.id for s in peer_store.load(TeamSettings) if s.estimation_type == "notUsed"}
    by_assignee: dict[str, list[Issue]] = {}
    for i in p_issues:
        if i.assignee_id:
            by_assignee.setdefault(i.assignee_id, []).append(i)

    def small_peer(i: Issue) -> bool:
        return i.team_id in no_estimates or (i.estimate is not None and SMALL_MIN <= i.estimate <= SMALL_MAX)

    for identity, lvl in sorted(in_force.items()):
        if identity in reported:
            continue
        kind, _, ref = identity.partition(":")
        if kind == "linear":
            add(_samples(_linear_activity(by_assignee.get(ref, []), window, small_peer), "linear", identity, lvl,
                         None, None, False))
        elif kind == "github":
            add(_samples(_github_activity(ref, p_prs, p_reviews, window), "github", identity, lvl, None, None,
                         False))
    return window, out


def _counted(samples: list[_Sample], lvl: str, min_active: int) -> list[_Sample]:
    return [s for s in samples if s.level == lvl and s.value is not None and s.raw is not None
            and s.active_weeks >= min_active]


def _unadjusted(counted: list[_Sample]) -> bool:
    """A range with any peer compares unadjusted rates only (peers have no time-off data)."""
    return any(s.report is None for s in counted)


def _val(s: _Sample, unadjusted: bool) -> float:
    return s.raw if unadjusted else s.value  # type: ignore[return-value]


def _few(cfg: PeopleConfig) -> dict:
    n = cfg.peers.min_peers
    return {"status": "not_enough_peers", "n_peers": f"<{n}", "detail": f"fewer than {n} engineers at this level"}


def _range(counted: list[_Sample], cfg: PeopleConfig, weeks: int) -> dict:
    # Ruling P16: only engineers who are not Bryan's reports count toward the minimum, and the
    # exact count is never shown below it.
    if sum(1 for s in counted if s.report is None) < cfg.peers.min_peers:
        return _few(cfg)
    unadj = _unadjusted(counted)
    values = [_val(s, unadj) for s in counted]
    return {"status": "ok", "p25": percentile(values, 25), "p75": percentile(values, 75), "n_peers": len(counted),
            "weeks": weeks}


def level_ranges(peer_store: JsonlStore, team_store: JsonlStore, team: TeamConfig, cfg: PeopleConfig,
                 levels: Iterable[LevelEntry], now: datetime, holidays: Iterable[date] = ()
                 ) -> dict[str, dict[PeerMeasure, dict]]:
    """For each level: per measure {status: ok, p25, p75, n_peers, weeks} or {status: not_enough_peers,
    n_peers: "<N", detail}. Raises PeersDisabled when peer comparison is off."""
    _require_enabled(cfg)
    window, samples = _all_samples(peer_store, team_store, team, cfg, levels, now, holidays)
    names = sorted({s.level for ss in samples.values() for s in ss})
    return {lvl: {m: _range(_counted(samples[m], lvl, cfg.peers.min_active_weeks), cfg, len(window))
                  for m in MEASURES} for lvl in names}


def _level_since(person: Person, team_store: JsonlStore, levels: Iterable[LevelEntry], today: date) -> date | None:
    """The person's latest level change on or before today: a role change with a level, or a level
    entry's `since` for one of their identities."""
    idents = {f"linear:{person.linear_id}" if person.linear_id else None,
              f"github:{person.github.lower()}" if person.github else None} - {None}
    days = [c.on for c in team_store.load(RoleChange) if c.person == person.id and c.level is not None and c.on <= today]
    days += [e.since for e in levels if e.since is not None and e.since <= today
             and identity_key(e.identity) in idents]
    return max(days, default=None)


def compare(person: str, peer_store: JsonlStore, team_store: JsonlStore, team: TeamConfig, cfg: PeopleConfig,
            levels: Iterable[LevelEntry], now: datetime, holidays: Iterable[date] = ()) -> dict:
    """Where one report sits against their level's range, per measure: within, above or below.
    Never contains a peer's identity or value. Raises KeyError for a person not in the team config."""
    out = {"person": person, "level": None, "measures": {}, "caveat": CAVEAT}
    if not cfg.peers.enabled:
        return {**out, "status": "disabled", "reason": DISABLED_REASON}
    status = person_status(SimpleNamespace(team=team, now=now), person)  # type: ignore[arg-type]
    if status != "ok":
        return {**out, "status": status}
    levels = list(levels)
    who = next(p for p in team.people if p.id == person)
    today = now.astimezone(ZoneInfo(team.timezone)).date()
    since = _level_since(who, team_store, levels, today)
    window, samples = _all_samples(peer_store, team_store, team, cfg, levels, now, holidays, since)
    if window:
        out["window"] = {"from": local_dates(window[0], team.timezone)[0].isoformat(),
                         "to": (local_dates(window[-1], team.timezone)[1] - timedelta(days=1)).isoformat()}
    if len(window) < cfg.peers.min_active_weeks:
        return {**out, "status": "not_enough_history_at_level"}
    mine = {m: next((s for s in ss if s.report == person), None) for m, ss in samples.items()}
    lvl = next((s.level for s in mine.values() if s is not None), None)
    if lvl is None:
        return {**out, "status": "no_level"}
    measures: dict[PeerMeasure, dict] = {}
    for m in MEASURES:
        counted = _counted(samples[m], lvl, cfg.peers.min_active_weeks)
        rng = _range(counted, cfg, len(window))
        own = mine[m]
        if rng["status"] != "ok":
            measures[m] = rng
        elif own is None or own not in counted:
            measures[m] = {"status": "not_enough_data", "n_peers": rng["n_peers"], "weeks": rng["weeks"]}
        else:
            unadj = _unadjusted(counted)
            value = _val(own, unadj)
            pos = "below" if value < rng["p25"] else "above" if value > rng["p75"] else "within"
            measures[m] = {"status": "ok", "position": pos, "n_peers": rng["n_peers"], "weeks": rng["weeks"],
                           "adjusted": m in RATES and not unadj and all(s.adjusted for s in counted)}
    note = NOT_ADJUSTED if any(v.get("adjusted") is False for v in measures.values()) else None
    return {**out, "level": lvl, "status": "ok", "measures": measures, "note": note}
