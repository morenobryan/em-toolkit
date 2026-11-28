"""Fixtures for the cross-team comparison tests: synthetic team EXA, Europe/Berlin."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from em.compare.config import (CompareConfig, CompareTeam, compare_store, save_compare, team_config_path,
                               writable_compare_path)
from em.compare.sync import compare_keep
from em.compute import build_context
from em.config import TeamConfig, load_catalogue, save_team
from em.metrics.rows import ComputeContext
from em.model import Issue
from em.periods import week_id, week_period
from em.store.jsonl import JsonlStore
from fixtures.synth import CATALOGUE, DATA_AS_OF, REPO, TEAM_ID, TZ, synth_config, synth_store, synth_team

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


# ------------------------------------------------------------------ compare world
@dataclass
class WorldTeam:
    entry: CompareTeam
    cfg: TeamConfig  # the stored neutral team.yaml (linear_team_key = tN, no people)
    store: JsonlStore


def compare_world(n_teams: int, now: datetime, variants: dict | None = None, *, root: Path
                  ) -> tuple[JsonlStore, TeamConfig, dict[str, WorldTeam]]:
    """Our EXA store and `n_teams` comparison stores (t1..tN), each a minimised copy of the synth team.

    `variants` maps a team key to options:
      weeks: int          keep only the last N closed weeks of records (thin data)
      cycles: bool        False turns cycles off in that team's config
      needs_review: list  config sections marked needs_review
      shared: bool        the repo is shared with other teams
      unconfirmed: list   config sections downgraded to `detected` (e.g. "incidents", "repos")
    Returns (our store, our config, {key: WorldTeam}). Compare stores live under root/data/compare."""
    variants = variants or {}
    root = Path(root)
    ours = synth_store(root / "ours")
    ours_cfg = synth_team().config
    data = root / "data"
    teams: dict[str, WorldTeam] = {}
    for n in range(1, n_teams + 1):
        key, v = f"t{n}", variants.get(f"t{n}", {})
        cfg = synth_team().config.model_copy(update={"key": key, "name": key, "linear_team_key": key, "people": []})
        if v.get("cycles") is False:
            cfg.cycles.enabled = False
        for section in v.get("needs_review", []):
            _set_review(cfg, section, "needs_review")
        for section in v.get("unconfirmed", []):
            _set_review(cfg, section, "detected")
        save_team(cfg, team_config_path(data, key))
        entry = CompareTeam(key=key, linear_team_id=cfg.linear_team_id, repos=[cfg.repos[0].name],
                            shared_repos=[cfg.repos[0].name] if v.get("shared") else [])
        store = compare_store(data, key)
        keep = compare_keep(entry, cfg.incidents.hotfix_branch_prefixes, cfg.incidents.hotfix_labels,
                            [*cfg.work_types.labels, *cfg.incidents.linear_labels])
        d = synth_team()
        cutoff = _cutoff(now, v.get("weeks"))
        issues = [i for i in d.issues if _recent(i, cutoff)]
        ids = {i.id for i in issues}
        cycles = [c for c in d.cycles if cutoff is None or c.ends_at >= cutoff]
        records = [*issues, *[e for e in d.events if e.issue_id in ids], *cycles, *d.states,
                   *[p for p in d.prs if cutoff is None or (p.merged_at or p.created_at) >= cutoff],
                   *d.deploys]
        kept_prs = {r.id for r in records if getattr(r, "number", None) is not None}
        records += [r for r in d.reviews if r.pr_id in kept_prs]
        store.upsert([k for r in records if (k := keep(r)) is not None])
        teams[key] = WorldTeam(entry, cfg, store)
    save_compare(CompareConfig.model_validate({
        "enabled": True, "approved_on": "2026-11-01", "approval_note": "VP ok",
        "teams": [t.entry.model_dump(mode="json") for t in teams.values()]}), writable_compare_path(data))
    return ours, ours_cfg, teams


def _set_review(cfg: TeamConfig, section: str, status: str) -> None:
    value = getattr(cfg, section)
    for e in (value if isinstance(value, list) else [value]):
        e.review.status = status


def _cutoff(now: datetime, weeks: int | None) -> datetime | None:
    if weeks is None:
        return None
    return week_period(week_id(now, TZ), TZ).start - timedelta(weeks=weeks)


def _recent(i: Issue, cutoff: datetime | None) -> bool:
    return cutoff is None or i.completed_at is None or i.completed_at >= cutoff


def world_ctx(store: JsonlStore, cfg: TeamConfig, now: datetime) -> ComputeContext:
    return build_context(store, cfg, load_catalogue(CATALOGUE), now, dict(DATA_AS_OF))
