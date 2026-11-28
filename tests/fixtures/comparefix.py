"""Fixtures for the cross-team comparison tests: synthetic team EXA, Europe/Berlin."""

from __future__ import annotations

from pathlib import Path

from em.compare.config import CompareConfig, CompareTeam, save_compare, team_config_path, writable_compare_path
from em.config import save_team
from fixtures.synth import REPO, TEAM_ID, synth_config

REAL_KEY = "EXA"  # the real Linear key: must never reach <data>/compare


def write_compare(data: Path, *, enabled: bool = True, shared: bool = False, key: str = "t1") -> CompareConfig:
    """Compare config with one team `key` (real Linear team id TEAM_ID) and its neutral team.yaml."""
    extra = {"approved_on": "2026-11-01", "approval_note": "VP ok"} if enabled else {}
    cfg = CompareConfig.model_validate({
        "enabled": enabled, **extra,
        "teams": [CompareTeam(key=key, linear_team_id=TEAM_ID, repos=[REPO],
                              shared_repos=[REPO] if shared else []).model_dump(mode="json")]})
    save_compare(cfg, writable_compare_path(data))
    team = synth_config().model_copy(update={"key": key, "name": key, "linear_team_key": key, "people": []})
    save_team(team, team_config_path(data, key))
    return cfg
