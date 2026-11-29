"""Facts for one person's private calibration packet over a date range.

Accepted evidence by theme, output per calendar quarter (ramp-up weeks and weeks with unknown time
off left out of the median and counted as `ramp_weeks` and `unknown_weeks`; weeks after the last sync left
out and counted as `stale_weeks`, with a top-level `data_as_of`), the peer-level
comparison (or its disabled shape, labelled with its own date range), and context (time off, ramp period, role changes). A later skill writes these to Bryan's
private Notion. Signals (stuck, waiting, slipping, questions) are never part of it.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

from em.metrics.rows import ComputeContext
from em.model import TimeOffCoverage
from em.people.config import PeopleConfig
from em.people.evidence import EvidenceEntry
from em.people.peers import compare
from em.people.roles import RoleChange, normalised_levels, baseline_start, ramp_end
from em.people.slipping import output_series
from em.people.stuck import data_fresh_until, synced_on
from em.plan.timeoff import TimeOff
from em.stats.summary import percentile
from em.store.jsonl import JsonlStore
from em.team import local_dates

THEMES = ("delivery", "leadership", "collaboration", "growth")
_KEEP = ("id", "date", "theme", "kind", "title", "link", "source", "note", "counts")


def _quarter(d: date) -> tuple[int, int]:
    return d.year, (d.month - 1) // 3 + 1


def _quarter_end(year: int, q: int) -> date:
    nxt = date(year + (q == 4), 1 if q == 4 else q * 3 + 1, 1)
    return nxt - timedelta(days=1)


def _evidence(store: JsonlStore, person: str, start: date, end: date) -> dict[str, list[dict]]:
    rows = [e for e in store.load(EvidenceEntry)
            if e.person == person and e.status == "accepted" and start <= e.date <= end]
    rows.sort(key=lambda e: (e.date, e.id))
    return {t: [{k: v for k, v in e.model_dump(mode="json").items() if k in _KEEP} for e in rows if e.theme == t]
            for t in THEMES}


def _output(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, person: str, start: date, end: date,
            holidays: list[date], time_off: list[TimeOff], coverage: Iterable[TimeOffCoverage],
            changes: list[RoleChange]) -> list[dict]:
    ser = output_series(ctx, store, cfg, person, holidays, time_off, coverage, changes)
    if not ser.who.linear_id:
        return []
    tz, sc = ctx.team.timezone, cfg.slipping
    fresh_until = data_fresh_until(ctx)
    # Closed weeks the last sync does not cover would read as zero output: they are counted as stale
    # and kept out of every median and baseline.
    closed = [(local_dates(p, tz)[0], p.end <= fresh_until, ser.week(p)) for p in ctx.weeks if p.end <= ctx.now]
    weeks = [(d, w) for d, ok, w in closed if ok]
    base_from = baseline_start(ser.who, ctx.team, changes)
    ramp = ramp_end(ser.who, ctx.team)
    out = []
    for key in sorted({_quarter(d) for d, _, _ in closed if start <= d <= end}):
        stale = sum(1 for d, ok, _ in closed if not ok and _quarter(d) == key and start <= d <= end)
        mine = [(d, w) for d, w in weeks if _quarter(d) == key and start <= d <= end]
        # Ramp-up weeks and weeks with unknown time off are left out of the median, and counted.
        in_ramp = [w for d, w in mine if d < ramp]
        unknown = [w for d, w in mine if d >= ramp and not w.known]
        vals = [w.value for d, w in mine if d >= ramp and w.known and not w.excluded]
        upto = [(d, w) for d, w in weeks if d <= _quarter_end(*key)]
        base = [w.value for d, w in upto[:-sc.window_weeks] if d >= base_from and not w.excluded]
        out.append({"quarter": f"{key[0]}-Q{key[1]}", "median_per_available_week": percentile(vals, 50),
                    "baseline_median": percentile(base, 50) if len(base) >= sc.min_baseline_weeks else None,
                    "weeks": len(vals), "ramp_weeks": len(in_ramp), "unknown_weeks": len(unknown),
                    "stale_weeks": stale,
                    "unit": ser.unit})
    return out


def _time_off_days(person: str, start: date, end: date, time_off: list[TimeOff], holidays: set[date]) -> float:
    """Weekdays off in the range (half days count 0.5), each day once."""
    days: dict[date, float] = {}
    for r in time_off:
        if r.person != person or r.removed:
            continue
        d = max(r.start, start)
        while d <= min(r.end, end):
            if d.weekday() < 5 and d not in holidays:
                days[d] = max(days.get(d, 0.0), 0.5 if r.half_day else 1.0)
            d += timedelta(days=1)
    return sum(days.values())


def packet(ctx: ComputeContext, store: JsonlStore, cfg: PeopleConfig, person: str, start: date, end: date,
           peer_store: JsonlStore, holidays: Iterable[date], time_off: Iterable[TimeOff],
           coverage: Iterable[TimeOffCoverage], changes: list[RoleChange]) -> dict:
    """The calibration facts for one team-config person. Raises KeyError for an unknown person.

    Holds accepted evidence only, no signals, and nothing about any other person."""
    holidays, time_off = list(holidays), list(time_off)
    who = next(p for p in ctx.team.people if p.id == person)
    ramp = ramp_end(who, ctx.team)
    out = {
        "person": person,
        "data_as_of": synced_on(ctx),
        "range": {"from": start.isoformat(), "to": end.isoformat()},
        "evidence": _evidence(store, person, start, end),
        "output": _output(ctx, store, cfg, person, start, end, holidays, time_off, coverage, changes),
        "peers": compare(person, peer_store, store, ctx.team, cfg, normalised_levels(store), ctx.now, holidays),
        "context": {
            "time_off_days": _time_off_days(person, start, end, time_off, set(holidays)),
            "ramp": {"start": who.team_start.isoformat(), "end": ramp.isoformat(),
                     "in_range": who.team_start <= end and ramp >= start},
            "role_changes": [{"on": c.on.isoformat(), "allocation": c.allocation, "level": c.level, "note": c.note}
                             for c in sorted(changes, key=lambda c: c.on)
                             if c.person == person and start <= c.on <= end],
        },
    }
    return dict(sorted(out.items()))
