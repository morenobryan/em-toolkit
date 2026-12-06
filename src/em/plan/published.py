"""The published URLs of the three pages, for the rail's page links (each page's `set-url`).

Lives in a feature package because it reads the planning and compare configs; a page whose URL is
unset, unreadable or not http(s) gets no link, and the rail then names it only."""

from __future__ import annotations

from pathlib import Path

from em.pagelinks import safe_url


def page_urls(config: Path, data: Path) -> dict[str, str]:
    """{"health" | "plan" | "vp": url} for each page with a recorded URL. Never raises: a broken config
    only drops that page's link (each page's own build reports its config errors)."""
    from em.compare.config import load_compare
    from em.dashboard_config import load_dashboard
    from em.plan.config import load_planning
    loaders = {"health": lambda: load_dashboard(config, data).artifact_url,
               "plan": lambda: load_planning(config, data).artifact_url,
               "vp": lambda: load_compare(config, data).vp_page.artifact_url}
    out = {}
    for key, get in loaders.items():
        try:
            url = safe_url(get())
        except Exception:  # noqa: BLE001  a link is optional; the page must still build
            url = None
        if url:
            out[key] = url
    return out
