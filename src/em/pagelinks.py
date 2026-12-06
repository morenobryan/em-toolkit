"""The rail's page links: labels and order (core). The URLs come from em.plan.published.page_urls."""

from __future__ import annotations


PAGE_LABELS = {"health": "Team health", "plan": "Planning", "vp": "Team comparison"}


def safe_url(url: object) -> str | None:
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else None


def page_list(current: str, urls: dict[str, str] | None) -> list[tuple[str, str | None, bool]]:
    """(label, url, is_current) for the rail, in a fixed order."""
    urls = urls or {}
    return [(label, urls.get(key), key == current) for key, label in PAGE_LABELS.items()]
