"""The sync -> compute -> cache -> run-log pipeline."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from pathlib import Path

from em.compute import BANDS_FILE, compute_all
from em.config import Catalogue, TeamConfig, load_catalogue, load_team, load_teams
from em.model import PrReview, PullRequest, Record
from em.runlog import RunRecord, append_run, last_failed, last_success
from em.sources import SourceError, SyncResult, backfill_since, iso
from em.sources.github import GitHubClient, parse_ts, sync_github
from em.sources.linking import extract_linear_keys
from em.sources.linear import LinearClient, sync_linear
from em.store.jsonl import JsonlStore
from em.store.sqlite import rebuild
from em.workweek import load_after_hours, load_holidays

SOURCES = ("linear", "github")
CURSORS_STATE = "cursors"
REPO_KEYS_STATE = "repo_keys"  # per repo: the Linear team keys its stored PRs were extracted with
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)  # data_as_of for a source that never synced


DATA_TEAMS = Path("config") / "teams"  # inside the data repo


def teams_dir(config_dir: Path, data_dir: Path | None = None) -> Path:
    """Where team configs live (Ruling R10). Real team files hold per-person data (the
    identity map), so they live in the DATA repo at <data>/config/teams/ and are committed
    with `em data push`. The code repo keeps only the synthetic example, used when the data
    repo has no team configs yet."""
    if data_dir is not None and (Path(data_dir) / DATA_TEAMS).is_dir():
        return Path(data_dir) / DATA_TEAMS
    return Path(config_dir) / "teams"


class TeamSelectionError(ValueError):
    """No team, several teams, or an unknown --team: the message is what the CLI prints."""


def team_files(config_dir: Path, data_dir: Path, team: str | None = None) -> list[tuple[Path, TeamConfig]]:
    """(path, config) of each team file, from <data>/config/teams when it exists (Ruling R10), else
    <config>/teams; only `team` when given (`TeamSelectionError` if it is not configured)."""
    out = [(p, load_team(p)) for p in sorted(teams_dir(config_dir, data_dir).glob("*.yaml"))]
    if team is not None:
        out = [(p, t) for p, t in out if t.key == team]
        if not out:
            raise TeamSelectionError(f"unknown team: {team}")
    return out


def only_team(teams: list[TeamConfig]) -> TeamConfig:
    """The one team of `teams`; `TeamSelectionError` when there is none or several."""
    if not teams:
        raise TeamSelectionError("no team configured: add a team with em-setup first")
    if len(teams) > 1:
        raise TeamSelectionError("several teams configured; pass --team " + " | ".join(t.key for t in teams))
    return teams[0]


def select_team(config_dir: Path, data_dir: Path, team: str | None) -> TeamConfig:
    """The one team a command works on: `team` when given, else the only configured team."""
    return only_team([t for _, t in team_files(config_dir, data_dir, team)])


def load_config(config_dir: Path, data_dir: Path | None = None) -> tuple[list[TeamConfig], Catalogue, Path]:
    config_dir = Path(config_dir)
    return (load_teams(teams_dir(config_dir, data_dir)), load_catalogue(config_dir / "metrics.yaml"),
            config_dir / BANDS_FILE)


def data_as_of(last: dict[str, datetime]) -> dict[str, datetime]:
    return {s: last.get(s, EPOCH) for s in SOURCES}


def _merge(source: str, results: list[SyncResult]) -> SyncResult:
    """One result per source across teams; the source failed if it failed for any team."""
    records: dict[str, int] = {}
    cursors: dict[str, str] = {}
    for r in results:
        for k, v in r.records.items():
            records[k] = records.get(k, 0) + v
        cursors.update(r.cursors)
    errors = [r.error for r in results if not r.ok and r.error]
    cursor = max((r.cursor for r in results if r.cursor), default=None)
    return SyncResult(source, all(r.ok for r in results), records, cursor, "; ".join(errors) or None, cursors)


def rekey_stored_prs(store: JsonlStore, teams: list[TeamConfig]) -> int:
    """Re-extract `linear_keys` locally for the repos whose configured key set changed since their
    PRs were stored (a team added to a shared repo later). No API calls. Returns PRs rewritten."""
    all_keys = sorted({t.linear_team_key for t in teams})
    repos = sorted({rc.name for t in teams for rc in t.repos})
    recorded = dict(store.read_state(REPO_KEYS_STATE))
    stale = [r for r in repos if recorded.get(r) != all_keys]
    if not stale:
        return 0
    changed = []
    for pr in store.load(PullRequest):
        if pr.repo not in stale:
            continue
        keys = extract_linear_keys(f"{pr.head_ref}\n{pr.title}\n{pr.body}", all_keys)
        if keys != pr.linear_keys:
            changed.append(pr.model_copy(update={"linear_keys": keys}))
    store.upsert(changed)
    recorded.update({r: all_keys for r in stale})
    store.write_state(REPO_KEYS_STATE, recorded)
    return len(changed)


def _sync_source(source: str, client, store: JsonlStore, teams: list[TeamConfig], cursors: dict,
                 now: datetime, full_history: bool = False) -> SyncResult:
    if client is None:
        return SyncResult(source, False, error="missing token")
    results: list[SyncResult] = []
    if source == "github":
        rekey_stored_prs(store, teams)
    # A repo shared by several teams has one PR cursor, so every PR stores every team's keys.
    all_keys = sorted({t.linear_team_key for t in teams})

    def save(fresh: dict[str, str]) -> None:
        if fresh:
            cursors.update(fresh)
            store.write_state(CURSORS_STATE, cursors)

    for team in teams:
        if source == "linear":
            res = sync_linear(client, store, team, cursors, now, full_history=full_history)
            # Ruling R3: cursors persist only for successful results (key as read by sync_linear).
            save({f"linear:{team.linear_team_key}": res.cursor} if res.ok and res.cursor else {})
        else:
            # Each repo's cursor is saved as soon as its PRs are fully stored, even if a later repo
            # fails (I2); a failed result's cursors hold only those.
            res = sync_github(client, store, team, cursors, now, linear_keys=all_keys, save=save,
                               full_history=full_history)
            save(dict(res.cursors))
        results.append(res)
    return _merge(source, results)


def run(
    config_dir: Path,
    data_dir: Path,
    now: datetime,
    linear: LinearClient | None,
    github: GitHubClient | None,
    sources: set[str] = frozenset(SOURCES),  # type: ignore[assignment]
    compute: bool = True,
    full_history: bool = False,
) -> RunRecord:
    """Sync the requested sources (isolating failures), then compute, rebuild the SQLite
    cache and append the run record. `compute=False` syncs and logs only."""
    teams, catalogue, bands_path = load_config(config_dir, data_dir)
    store = JsonlStore(Path(data_dir))
    cursors = dict(store.read_state(CURSORS_STATE))
    clients = {"linear": linear, "github": github}
    results = {s: _sync_source(s, clients[s], store, teams, cursors, now, full_history) for s in SOURCES if s in sources}

    last = last_success(store)
    last.update({s: now for s, r in results.items() if r.ok})
    failed = {s for s, r in results.items() if not r.ok}
    # A source this run did not sync stays failed if its latest sync failed, as in `em compute`.
    stale = failed | (last_failed(store) - set(results))
    rows_changed, proposals = 0, []
    error: Exception | None = None
    if compute:
        try:
            res = compute_all(store, teams, catalogue, now, data_as_of(last), stale, last, bands_path,
                              load_holidays(config_dir, data_dir), after_hours=load_after_hours(config_dir))
            rows_changed, proposals = res.rows_changed, res.proposals
            rebuild(store, Path(data_dir) / "cache.sqlite")
        except Exception as e:  # the sync is already persisted: always log the run, then re-raise
            error = e

    if results and len(failed) == len(results):
        status = "failed"
    elif failed or error is not None:
        status = "partial"
    else:
        status = "ok"
    rec = RunRecord(
        run_id=now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"), started_at=now, finished_at=now,
        status=status, sources=results, rows_changed=rows_changed, proposals=proposals,
        error=f"{type(error).__name__}: {error}" if error is not None else None,
    )
    append_run(store, rec)
    if error is not None:
        raise error
    return rec


# ------------------------------------------------------------------ explicit sync (peer store)


class KeptStore:
    """Hands records to `store` after `keep` maps each to what may be stored (None drops it)."""

    def __init__(self, store: JsonlStore, keep: Callable[[Record], Record | None]):
        self._store, self._keep = store, keep

    def upsert(self, records: Iterable[Record]) -> int:
        return self._store.upsert([k for r in records if (k := self._keep(r)) is not None])

    def load(self, cls):
        return self._store.load(cls)

    def read_state(self, name: str) -> dict:
        return self._store.read_state(name)

    def write_state(self, name: str, data: dict) -> None:
        self._store.write_state(name, data)

    def clear_state(self, name: str) -> None:
        self._store.clear_state(name)


def _pr_activity(client: GitHubClient, repo: str, cursor: str | None, since: str
                 ) -> tuple[list[PullRequest], list[PrReview]]:
    """PR authorship, merge times and reviews only: no files, commits, bodies or deploys."""
    prs: list[PullRequest] = []
    reviews: list[PrReview] = []
    floor = cursor or since
    for p in client.paginate(f"/repos/{repo}/pulls",
                             {"state": "all", "sort": "updated", "direction": "desc", "per_page": 100}):
        updated = p["updated_at"]
        if (cursor and updated < cursor) or updated < floor:  # 1 s resolution: the cursor second is reread (M1)
            break
        pr_id = f"{repo}#{p['number']}"
        prs.append(PullRequest(id=pr_id, repo=repo, number=p["number"],
                               author=(p.get("user") or {}).get("login") or "unknown", title="", body="",
                               head_ref="", created_at=parse_ts(p["created_at"]), merged_at=parse_ts(p.get("merged_at")),
                               additions=0, deletions=0, updated_at=parse_ts(updated)))
        for r in client.paginate(f"/repos/{repo}/pulls/{p['number']}/reviews", {"per_page": 100}):
            if r.get("submitted_at"):  # pending reviews have none
                reviews.append(PrReview(id=f"{pr_id}:rev-{r['id']}", pr_id=pr_id,
                                        author=(r.get("user") or {}).get("login") or "unknown",
                                        state=r["state"], submitted_at=parse_ts(r["submitted_at"])))
    return prs, reviews


def sync_explicit(store: JsonlStore, linear_team_ids: list[str], repos: list[str], now: datetime,
                  linear: LinearClient | None, github: GitHubClient | None, backfill_months: int,
                  keep: Callable[[Record], Record | None] = lambda r: r) -> dict[str, SyncResult]:
    """Read-only sync of an explicit list of Linear team ids and GitHub repos into `store`, with
    cursors in that store's own state. `keep` decides what of each record is stored. GitHub reads
    PRs and their reviews only. Used for the peer store; never touches the team store."""
    cursors = dict(store.read_state(CURSORS_STATE))
    target = KeptStore(store, keep)
    since = backfill_since(now, backfill_months)
    results: dict[str, SyncResult] = {}

    def save(fresh: dict[str, str]) -> None:
        if fresh:
            cursors.update(fresh)
            store.write_state(CURSORS_STATE, cursors)

    if linear_team_ids:
        if linear is None:
            results["linear"] = SyncResult("linear", False, error="missing token")
        else:
            out = []
            for tid in linear_team_ids:
                team = TeamConfig.model_construct(key=tid, linear_team_id=tid, linear_team_key=tid,
                                                  backfill_months=backfill_months)
                res = sync_linear(linear, target, team, cursors, now)  # type: ignore[arg-type]
                save({f"linear:{tid}": res.cursor} if res.ok and res.cursor else {})
                out.append(res)
            results["linear"] = _merge("linear", out)
    if repos:
        if github is None:
            results["github"] = SyncResult("github", False, error="missing token")
        else:
            out = []
            for repo in repos:
                key = f"github:{repo}"
                try:
                    prs, reviews = _pr_activity(github, repo, cursors.get(key), since)
                except (SourceError, KeyError, TypeError, ValueError) as e:
                    msg = str(e) if isinstance(e, SourceError) else f"GitHub payload error: {e!r}"
                    out.append(SyncResult("github", False, {}, None, msg))
                    continue
                target.upsert([*prs, *reviews])
                seen = max((p.updated_at for p in prs), default=None)
                fresh = {key: iso(seen)} if seen is not None else {}
                save(fresh)
                out.append(SyncResult("github", True, {"pull_requests": len(prs), "pr_reviews": len(reviews)},
                                      fresh.get(key), None, fresh))
            results["github"] = _merge("github", out)
    return results
