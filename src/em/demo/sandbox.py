"""Write the sandbox: configs, team YAMLs, every record, a run log and metric snapshots at `now`.

Everything stamped derives from `now` (the run log, `computed_at`, `data_as_of`), never the wall clock."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path

from em.ceremonies.config import CeremoniesConfig, save_ceremonies
from em.compute import compute_all
from em.config import save_team
from em.demo.projects import tracked_projects
from em.demo.stories import DEMO_TZ
from em.demo.world import TeamWorld
from em.people.config import PeopleConfig, save_people, writable_people_path
from em.pipeline import load_config
from em.plan.config import PlanningConfig, save_planning, writable_planning_path
from em.runlog import RunRecord, append_run
from em.sources import SyncResult
from em.store.jsonl import JsonlStore
from em.workweek import DATA_CEREMONIES, load_after_hours, load_holidays

REPO_CONFIG = Path(__file__).resolve().parents[3] / "config"
COPIED = ("metrics.yaml", "dora_bands_2024.yaml", "health.yaml")


def write_config_dir(config_out: Path) -> None:
    config_out = Path(config_out)
    config_out.mkdir(parents=True, exist_ok=True)
    for name in COPIED:
        shutil.copyfile(REPO_CONFIG / name, config_out / name)


def write_team_configs(data: Path, worlds: list[TeamWorld]) -> None:
    for w in worlds:
        save_team(w.team, Path(data) / "config" / "teams" / f"{w.team.key.lower()}.yaml")


def write_data_configs(data: Path, worlds: list[TeamWorld]) -> None:
    data = Path(data)
    save_planning(PlanningConfig(projects=[tp for w in worlds for tp in tracked_projects(w)]),
                  writable_planning_path(data))
    save_ceremonies(CeremoniesConfig(team="demo", bryan_email="you@demo.invalid",
                                     manager_email="manager@demo.invalid", timezone=DEMO_TZ),
                    data / DATA_CEREMONIES)
    save_people(PeopleConfig(), writable_people_path(data))


def write_records(data: Path, worlds: list[TeamWorld]) -> int:
    return JsonlStore(Path(data)).upsert([r for w in worlds for r in w.records()])


def log_run(data: Path, at: datetime, worlds: list[TeamWorld]) -> None:
    issues = sum(len(w.issues) for w in worlds)
    prs = sum(len(w.prs) for w in worlds)
    append_run(JsonlStore(Path(data)), RunRecord(
        run_id=at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"), started_at=at, finished_at=at, status="ok",
        sources={"linear": SyncResult("linear", True, {"issues": issues}),
                 "github": SyncResult("github", True, {"pull_requests": prs})}))


def compute_now(config: Path, data: Path, now: datetime) -> None:
    teams, catalogue, bands = load_config(config, data)
    compute_all(JsonlStore(Path(data)), teams, catalogue, now, {"linear": now, "github": now}, set(),
                {"linear": now, "github": now}, bands, load_holidays(config, data),
                after_hours=load_after_hours(config))
