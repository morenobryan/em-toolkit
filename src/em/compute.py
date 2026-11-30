"""Compute orchestration: build contexts from the store, run every metric module,
annotate XmR limits and DORA bands, drop stale rows and upsert metric snapshots."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from em.config import Catalogue, CatalogueParams, ProcessChange, TeamConfig
from em.metrics.attribution import team_prs
from em.metrics.dora import compute_dora
from em.metrics.engineers import compute_engineers
from em.metrics.estimation import compute_estimation
from em.metrics.flow import compute_flow
from em.metrics.forecast import compute_forecast_rows
from em.metrics.pr import compute_pr
from em.metrics.rows import DEFAULT_AFTER_HOURS, VOLATILE, ComputeContext, MetricRow
from em.metrics.timeline import build_timelines
from em.metrics.velocity import compute_velocity
from em.metrics.wellbeing import compute_wellbeing
from em.model import Cycle, Deploy, Issue, IssueEvent, PrReview, PullRequest, State
from em.periods import Period, cycle_periods, team_periods, week_id, week_period, weeks_between
from em.stats.bands import Bands, band, load_bands
from em.stats.xmr import xmr
from em.store.jsonl import JsonlStore, dumps
from em.team import composition_proposals

SNAPSHOT_DIR = "snapshots/metrics"
BANDS_FILE = "dora_bands_2024.yaml"
DEFAULT_BANDS = Path(__file__).resolve().parents[2] / "config" / BANDS_FILE
BANDED = {
    "dora.deploy_frequency": "deploy_frequency",
    "dora.lead_time": "lead_time",
    "dora.change_failure_rate": "change_failure_rate",
    "dora.recovery_time": "recovery_time",
}
XMR_FLOOR = 0.0


@dataclass
class ComputeResult:
    rows_changed: int
    proposals: list[ProcessChange]


# ------------------------------------------------------------------ context


SERIES_STATE = "series_start"
ISSUE_AREAS = ("flow", "estimation", "velocity", "engineers", "forecast")


def _observed_starts(ctx: ComputeContext) -> dict[str, str | None]:
    """Ruling R7: first week (team tz) with a done issue / a merged team PR."""
    tz = ctx.team.timezone
    done = [t.done_at for t in ctx.timelines.values() if t.done_at is not None and not t.canceled]
    merged = [p.merged_at for p in team_prs(ctx) if p.merged_at is not None]
    issue_start = week_id(min(done), tz) if done else None
    out: dict[str, str | None] = dict.fromkeys(ISSUE_AREAS, issue_start)
    out["pr"] = week_id(min(merged), tz) if merged else None
    return out


def series_starts(store: JsonlStore, ctx: ComputeContext) -> dict[str, str | None]:
    """Persisted per-area series starts, recording any area seen for the first time.
    A persisted start never moves, even when a later sync reveals older activity."""
    state = store.read_state(SERIES_STATE)
    saved = dict(state.get(ctx.team.key, {}))
    starts: dict[str, str | None] = {}
    for area, observed in _observed_starts(ctx).items():
        starts[area] = saved.get(area, observed)
        if area not in saved and observed is not None:
            saved[area] = observed
    if saved != state.get(ctx.team.key, {}):
        store.write_state(SERIES_STATE, {**state, ctx.team.key: saved})
    return starts


def build_context(
    store: JsonlStore,
    team: TeamConfig,
    catalogue: Catalogue,
    now: datetime,
    data_as_of: dict[str, datetime],
    holidays: Iterable[date] = (),
    after_hours: tuple[time, time] = DEFAULT_AFTER_HOURS,
) -> ComputeContext:
    """Load the team's records and bucket them into weeks (team timezone) and cycles.

    Weekly series start per area (Ruling R7): starts are persisted in
    `state/series_start.json` on first sight and reused. `weeks` runs from the earliest
    area start (or first deploy week, DORA's own rule) up to `now`."""
    issues = [i for i in store.load(Issue) if i.team_id == team.linear_team_id]
    ids = {i.id for i in issues}
    events = [e for e in store.load(IssueEvent) if e.issue_id in ids]
    cycles = [c for c in store.load(Cycle) if c.team_id == team.linear_team_id]
    all_states = store.load(State)
    states = [s for s in all_states if s.team_id == team.linear_team_id]
    repos = {r.name.lower() for r in team.repos}
    prs = [p for p in store.load(PullRequest) if p.repo.lower() in repos]
    pr_ids = {p.id for p in prs}
    reviews = [r for r in store.load(PrReview) if r.pr_id in pr_ids]
    deploys = [d for d in store.load(Deploy) if d.repo.lower() in repos]
    ctx = ComputeContext(
        team=team, catalogue=catalogue, issues=issues, events=events, cycles=cycles,
        states=states, prs=prs, reviews=reviews, deploys=deploys,
        timelines=build_timelines(issues, events, team, now=now, states=all_states),
        weeks=[],
        cycle_periods=cycle_periods(cycles) if team.cycles.enabled else [],
        now=now, data_as_of=dict(data_as_of), holidays=tuple(holidays),
        day_start=after_hours[0], day_end=after_hours[1],
    )
    ctx.series_start = series_starts(store, ctx)
    firsts = [week_period(w, team.timezone).start for w in ctx.series_start.values() if w]
    if deploys:
        firsts.append(min(d.at for d in deploys))
    ctx.weeks = weeks_between(min(firsts), now, team.timezone) if firsts else []
    return ctx


# ------------------------------------------------------------------ compute

def compute_team(
    ctx: ComputeContext,
    bands: Bands | None = None,
    failed_sources: set[str] | frozenset[str] = frozenset(),
    last_success: dict[str, datetime] | None = None,
) -> list[MetricRow]:
    """All rows for one team. Stale rows (see `filter_stale`) are dropped before XmR so
    incomplete values never enter a baseline."""
    fns = [compute_flow, compute_estimation, compute_velocity, compute_pr,
           compute_dora, compute_engineers, compute_forecast_rows, compute_wellbeing]
    known = {m.id for m in ctx.catalogue.metrics}
    rows: list[MetricRow] = []
    for fn in fns:
        try:
            rows += fn(ctx)
        except KeyError as e:  # make_row raises KeyError for a metric without a catalogue entry
            key = e.args[0] if e.args else None
            if isinstance(key, str) and "." in key and key not in known:
                raise ValueError(f"metric missing from the catalogue: {key}") from e
            raise
    missing = sorted({r.metric_id for r in rows} - known)
    if missing:
        raise ValueError(f"metrics missing from the catalogue: {', '.join(missing)}")
    rows = filter_stale(rows, set(failed_sources), ctx.catalogue, last_success or {}, _period_ends(ctx))
    rows = annotate_xmr(rows, ctx.team.process_changes, ctx.catalogue.params, tz=ctx.team.timezone)
    return attach_bands(rows, bands or load_bands(DEFAULT_BANDS))


def _applies(change: ProcessChange, metric_id: str) -> bool:
    return not change.proposed and (change.metrics == "all" or metric_id in change.metrics)


def _xmr_eligible(r: MetricRow) -> bool:
    """Ruling R5: only closed, ok, valued rows enter baselines and get signals."""
    return r.status == "ok" and r.value is not None and not r.extras.get("open_period")


def annotate_xmr(
    rows: list[MetricRow],
    process_changes: list[ProcessChange],
    params: CatalogueParams,
    tz: str = "UTC",
) -> list[MetricRow]:
    """Set XmR centre/limits/signals per (metric, segment, period kind) series, restarting
    limits at each confirmed process change. Window rows are left as is (Ruling R8)."""
    zone = ZoneInfo(tz)
    groups: dict[tuple, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        if r.period_kind != "window":  # Ruling R8: rolling windows carry no limits/signals
            groups[(r.metric_id, r.segment, r.period_kind)].append(i)
    out = list(rows)
    for (metric_id, _, _), idxs in groups.items():
        idxs.sort(key=lambda i: rows[i].period_start)
        cuts = sorted({c.date for c in process_changes if _applies(c, metric_id)})
        eras: dict[int, list[int]] = defaultdict(list)
        for i in idxs:
            local = rows[i].period_start.astimezone(zone).date()
            eras[sum(1 for c in cuts if local >= c)].append(i)
        for era in eras.values():
            for i, r in zip(era, _annotate_era([rows[i] for i in era], params)):
                out[i] = r
    return out


def _annotate_era(era: list[MetricRow], params: CatalogueParams) -> list[MetricRow]:
    eligible = [j for j, r in enumerate(era) if _xmr_eligible(r)]
    res = xmr([era[j].value for j in eligible], params.xmr_baseline_max, params.xmr_min_points,
              XMR_FLOOR)
    if res is None:
        return [r.model_copy(update={"status": "insufficient_data"}) if r.status == "ok" else r
                for r in era]
    signals = {j: res.signals.get(k, []) for k, j in enumerate(eligible)}
    return [
        r.model_copy(update={
            "centre": res.centre, "upper": res.upper, "lower": res.lower,
            "provisional": res.provisional, "signals": list(signals.get(j, [])),
        })
        for j, r in enumerate(era)
    ]


def attach_bands(rows: list[MetricRow], bands: Bands) -> list[MetricRow]:
    out = []
    for r in rows:
        metric = BANDED.get(r.metric_id)
        if metric is not None:
            r = r.model_copy(update={"band": None if r.value is None else band(bands, metric, r.value)})
        out.append(r)
    return out


def _approx_end(r: MetricRow) -> datetime | None:
    """Period end when no exact end is known: weeks and windows end a week after start."""
    if r.period_kind in ("week", "window"):
        return r.period_start + timedelta(days=7)
    return None


def filter_stale(
    rows: list[MetricRow],
    failed_sources: set[str],
    catalogue: Catalogue,
    last_success: dict[str, datetime],
    period_ends: dict[tuple[str, str], datetime] | None = None,
) -> list[MetricRow]:
    """Drop rows that read a failed source and whose period ends after that source's last
    successful sync. `period_ends` maps (period_kind, period) to exact ends; otherwise weeks
    and windows end 7 days after their start and cycles of unknown end count as stale."""
    if not failed_sources:
        return list(rows)
    ends = period_ends or {}
    out = []
    for r in rows:
        failed = [s for s in catalogue.get(r.metric_id).sources if s in failed_sources]
        if failed:
            end = ends.get((r.period_kind, r.period)) or _approx_end(r)
            if any(s not in last_success or end is None or end > last_success[s] for s in failed):
                continue
        out.append(r)
    return out


# ---------------------------------------------------------------- snapshots


def snapshot_id(r: MetricRow) -> str:
    return dumps(list(r.key()))


def _content(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k != "id" and k not in VOLATILE}


def _partition_start(r: MetricRow) -> datetime:
    """The date a row is partitioned by: its period_start, except a window row, whose start moves
    with the series start, so it goes by its week's Monday (Ruling S11)."""
    if r.period_kind != "window":
        return r.period_start
    try:
        year, week = r.period.split("-W")
        return datetime.combine(date.fromisocalendar(int(year), int(week), 1), time.min, tzinfo=UTC)
    except ValueError:  # not a week id: keep the row's own start
        return r.period_start


def write_snapshots(store: JsonlStore, rows: list[MetricRow]) -> int:
    """Upsert rows into snapshots/metrics/<YYYY-MM of period_start (UTC)>.jsonl by key();
    an existing row is replaced only when its content (all but computed_at, data_as_of) differs.
    A window row is partitioned by its week's start, and the same key is dropped from any other
    partition, so a store written before that heals (Ruling S11)."""
    parts: dict[str, dict[str, MetricRow]] = defaultdict(dict)
    for r in rows:
        month = _partition_start(r).astimezone(UTC).strftime("%Y-%m")
        part, sid = parts[f"{SNAPSHOT_DIR}/{month}.jsonl"], snapshot_id(r)
        if sid in part:
            raise ValueError(f"duplicate metric row key in one run: {r.key()}")
        part[sid] = r
    changed = 0
    for rel in sorted(parts):
        current = store.read_partition(rel)
        diff = 0
        for sid, r in parts[rel].items():
            old = current.get(sid)
            if old is not None and _content(old) == r.content():
                continue
            current[sid] = {"id": sid, **r.model_dump(mode="json")}
            diff += 1
        if diff:
            store.write_partition(rel, current)
            changed += diff
    changed += _drop_moved_windows(store, parts)
    return changed


def _drop_moved_windows(store: JsonlStore, parts: dict[str, dict[str, MetricRow]]) -> int:
    """Remove window rows just written from every other partition they were stored in before."""
    windows = {rel: {sid for sid, r in part.items() if r.period_kind == "window"} for rel, part in parts.items()}
    if not any(windows.values()):
        return 0
    wanted = {sid: rel for rel, sids in windows.items() for sid in sids}
    dropped = 0
    snap = store.root / SNAPSHOT_DIR
    for path in sorted(snap.glob("*.jsonl")) if snap.exists() else []:
        rel = f"{SNAPSHOT_DIR}/{path.name}"
        current = store.read_partition(rel)
        gone = [sid for sid in current if wanted.get(sid, rel) != rel]
        if not gone:
            continue
        for sid in gone:
            del current[sid]
        if current:
            store.write_partition(rel, current)
        else:
            path.unlink()
        dropped += len(gone)
    return dropped


# --------------------------------------------------------------------- all


def _period_ends(ctx: ComputeContext) -> dict[tuple[str, str], datetime]:
    ends = {("week", p.id): p.end for p in ctx.weeks}
    ends.update({("window", p.id): p.end for p in ctx.weeks})  # windows end with their week
    ends.update({("cycle", p.id): p.end for p in ctx.cycle_periods})
    return ends


def _team_periods(ctx: ComputeContext) -> list[Period]:
    if not ctx.weeks:
        return []
    return team_periods(ctx.team, ctx.cycles, ctx.weeks[0].start, ctx.now)


def compute_all(
    store: JsonlStore,
    teams: list[TeamConfig],
    catalogue: Catalogue,
    now: datetime,
    data_as_of: dict[str, datetime],
    failed_sources: set[str],
    last_success: dict[str, datetime],
    bands_path: Path | None = None,
    holidays: Iterable[date] = (),
    after_hours: tuple[time, time] = DEFAULT_AFTER_HOURS,
) -> ComputeResult:
    bands = load_bands(bands_path or DEFAULT_BANDS)
    rows: list[MetricRow] = []
    proposals: list[ProcessChange] = []
    for team in teams:
        ctx = build_context(store, team, catalogue, now, data_as_of, holidays, after_hours)
        rows += compute_team(ctx, bands, failed_sources, last_success)
        proposals += composition_proposals(team, _team_periods(ctx), catalogue.params.composition_threshold)
    return ComputeResult(rows_changed=write_snapshots(store, rows), proposals=proposals)
