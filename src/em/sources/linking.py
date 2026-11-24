"""Link PRs/commits to Linear issues and to the commits they revert."""

from __future__ import annotations

import re

_REVERT_SHA = re.compile(r"This reverts commit ([0-9a-fA-F]{7,40})")
_REVERT_PR = re.compile(r"Reverts [\w.-]+/[\w.-]+#(\d+)")


def extract_linear_keys(text: str, team_keys: list[str]) -> list[str]:
    if not team_keys:
        return []
    alt = "|".join(re.escape(k) for k in team_keys)
    found = {f"{k.upper()}-{n}" for k, n in re.findall(rf"\b({alt})-(\d+)\b", text, re.IGNORECASE)}
    return sorted(found)


def parse_revert(title: str, body: str) -> tuple[list[str], int | None]:
    if not title.startswith('Revert "'):
        return [], None
    shas = _REVERT_SHA.findall(body or "")
    m = _REVERT_PR.search(body or "")
    return shas, int(m.group(1)) if m else None
