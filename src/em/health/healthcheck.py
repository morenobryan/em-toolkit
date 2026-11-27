"""Health-check ingestion (spec §7.5): the team's own retro ratings as point-in-time rows.

green=2, yellow=1, red=0, with the trend, rating date and source event in extras. These are a
team's own rating, not a measured score. Written without `extras.open_period`."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from em.ceremonies.capture import CaptureResult
from em.config import TeamConfig
from em.health.config import HealthConfig, topic_slug
from em.health.followthrough import point_in_time_row
from em.metrics.rows import MetricRow

RATING_VALUE = {"green": 2, "yellow": 1, "red": 0}


def health_check_rows(result: CaptureResult, rated_on: date, team: TeamConfig, cfg: HealthConfig,
                      now: datetime | None = None) -> list[MetricRow]:
    now = now or datetime.now(UTC)
    today = now.astimezone(ZoneInfo(team.timezone)).date()
    if rated_on > today:
        raise ValueError(f"--rated-on {rated_on} is later than today ({today}, {team.timezone})")
    allowed = {topic_slug(t) for t in cfg.health_check_topics}
    rows = []
    for e in result.health_check:
        slug = topic_slug(e.topic)
        if slug not in allowed:
            raise ValueError(f"health topic not configured: {e.topic!r}")
        rows.append(point_in_time_row(
            f"health_check.{slug}", team, rated_on, RATING_VALUE[e.rating], 1, now,
            {"trend": e.trend, "rated_on": rated_on.isoformat(), "event_id": result.event_id}))
    return rows
