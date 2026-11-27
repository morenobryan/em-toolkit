"""Dashboard staleness: how many scheduled refreshes were really missed."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from em.ceremonies.workdays import is_working_day
from em.health.config import HealthConfig


@dataclass(frozen=True)
class Staleness:
    stale: bool
    reason: str | None
    last_success: datetime | None
    missed_slots: int


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _at(run: dict) -> datetime:
    return _parse(run.get("finished_at") or run["started_at"])


def _missed(last: datetime, now: datetime, zone: ZoneInfo, cfg: HealthConfig, holidays: list[date]) -> int:
    slots = [time.fromisoformat(s) for s in cfg.slots]
    day = last.astimezone(zone).date()
    end = now.astimezone(zone).date()
    count = 0
    while day <= end:
        if is_working_day(day, holidays):
            for t in slots:
                inst = datetime.combine(day, t, tzinfo=zone)
                if last < inst <= now:
                    count += 1
        day += timedelta(days=1)
    return count


def stale_after(built_at: datetime, tz: str, cfg: HealthConfig, holidays: list[date]) -> datetime | None:
    """When a page built at `built_at` becomes stale if nothing refreshes it (Ruling Q7): the time of
    the `stale_missed_slots`-th scheduled slot strictly after `built_at`, in the team timezone, on
    working days only. The same slots and rule as `staleness`. None when no slot is configured."""
    slots = sorted(time.fromisoformat(s) for s in cfg.slots)
    if not slots or cfg.stale_missed_slots < 1:
        return None
    zone = ZoneInfo(tz)
    day = built_at.astimezone(zone).date()
    seen = 0
    for _ in range(400):  # a year of holidays at most; never loops forever
        if is_working_day(day, holidays):
            for t in slots:
                inst = datetime.combine(day, t, tzinfo=zone)
                if inst > built_at:
                    seen += 1
                    if seen == cfg.stale_missed_slots:
                        return inst
        day += timedelta(days=1)
    return None


def staleness(runs: list[dict], now: datetime, tz: str, cfg: HealthConfig, holidays: list[date]) -> Staleness:
    oks = [r for r in runs if r.get("status") == "ok"]
    if not oks:
        return Staleness(True, "No successful run yet", None, 0)
    last = max(_at(r) for r in oks)
    missed = _missed(last, now, ZoneInfo(tz), cfg, holidays)
    latest = max(runs, key=_at)
    if latest.get("status") != "ok":
        status = latest.get("status")
        reason = {"failed": "Last run failed", "partial": "Last run was partial"}.get(
            status, f"Last run status: {status}")  # type: ignore[arg-type]
        return Staleness(True, reason, last, missed)
    if missed >= cfg.stale_missed_slots:
        return Staleness(True, f"Missed {missed} scheduled refreshes", last, missed)
    return Staleness(False, None, last, missed)
