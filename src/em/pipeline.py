"""The sync -> compute -> cache -> run-log pipeline."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from em.ceremonies.config import ceremonies_path, load_ceremonies
from em.compute import BANDS_FILE, compute_all
from em.config import Catalogue, TeamConfig, load_catalogue, load_teams
from em.health.config import load_after_hours
from em.runlog import RunRecord, append_run, last_success
from em.sources import SyncResult
from em.sources.github import GitHubClient, sync_github
from em.sources.linear import LinearClient, sync_linear
from em.store.jsonl import JsonlStore
from em.store.sqlite import rebuild

SOURCES = ("linear", "github")
CURSORS_STATE = "cursors"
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


def load_config(config_dir: Path, data_dir: Path | None = None) -> tuple[list[TeamConfig], Catalogue, Path]:
    config_dir = Path(config_dir)
    return (load_teams(teams_dir(config_dir, data_dir)), load_catalogue(config_dir / "metrics.yaml"),
            config_dir / BANDS_FILE)


def load_holidays(config_dir: Path, data_dir: Path) -> list[date]:
    """Holidays from the ceremonies config when it loads (Ruling Q3); otherwise none."""
    try:
        return list(load_ceremonies(ceremonies_path(Path(config_dir), Path(data_dir))).holidays)
    except Exception:  # missing or invalid config: after-hours then counts weekends only
        return []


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


def _sync_source(source: str, client, store: JsonlStore, teams: list[TeamConfig], cursors: dict,
                 now: datetime, full_history: bool = False) -> SyncResult:
    if client is None:
        return SyncResult(source, False, error="missing token")
    results: list[SyncResult] = []
    for team in teams:
        if source == "linear":
            res = sync_linear(client, store, team, cursors, now, full_history=full_history)
            # Ruling R3: cursors persist only for successful results (key as read by sync_linear).
            fresh = {f"linear:{team.linear_team_key}": res.cursor} if res.ok and res.cursor else {}
        else:
            res = sync_github(client, store, team, cursors, now)
            fresh = dict(res.cursors) if res.ok else {}
        if fresh:
            cursors.update(fresh)
            store.write_state(CURSORS_STATE, cursors)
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
    rows_changed, proposals = 0, []
    error: Exception | None = None
    if compute:
        try:
            res = compute_all(store, teams, catalogue, now, data_as_of(last), failed, last, bands_path,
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
