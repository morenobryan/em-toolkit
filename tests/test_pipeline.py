import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import respx

from conftest import NOW
from em.config import load_team, save_team
from em.pipeline import run
from em.runlog import RunRecord, append_run, last_success
from em.sources import SyncResult
from em.sources.linear import LinearClient
from em.store.jsonl import JsonlStore
from test_github import gh, mock_github, mock_github_5xx
from test_linear import P1, P2, mock_linear_pages

ROOT = Path(__file__).resolve().parent.parent


def synth_config_dir(tmp_path: Path) -> Path:
    dst = tmp_path / "config"
    shutil.copytree(ROOT / "config", dst)
    path = dst / "teams" / "example.yaml"
    team = load_team(path)  # map the Linear fixture's workflow states
    team.workflow.states = {"st-todo": "todo", "st-prog": "active", "st-done": "done"}
    team.workflow.names = {"st-todo": "Todo", "st-prog": "In Progress", "st-done": "Done"}
    save_team(team, path)
    return dst


def linear_client():
    return LinearClient("key-123", sleep=lambda s: None)


def read_cursors(data: Path) -> dict:
    return JsonlStore(data).read_state("cursors")


@respx.mock
def test_run_partial_when_github_fails(tmp_path):
    mock_linear_pages(respx, P1, P2)
    mock_github_5xx(respx)
    rec = run(synth_config_dir(tmp_path), tmp_path / "data", NOW, linear_client(), gh(sleep=lambda s: None))
    assert rec.status == "partial" and rec.sources["github"].ok is False
    assert read_cursors(tmp_path / "data").get("github:example-org/app") is None
    assert read_cursors(tmp_path / "data").get("linear:EXA") is not None
    assert set(last_success(JsonlStore(tmp_path / "data"))) == {"linear"}
    assert (tmp_path / "data" / "cache.sqlite").exists()
    assert (tmp_path / "data" / "runs" / "2026-11.jsonl").exists()


@respx.mock
def test_run_ok_persists_both_cursors(tmp_path):
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    rec = run(synth_config_dir(tmp_path), tmp_path / "data", NOW, linear_client(), gh())
    assert rec.status == "ok"
    cur = read_cursors(tmp_path / "data")
    assert cur["github:example-org/app"] == "2026-11-12T10:00:00Z" and "linear:EXA" in cur
    assert set(last_success(JsonlStore(tmp_path / "data"))) == {"linear", "github"}


@respx.mock
def test_run_missing_client_counts_as_failed_missing_token(tmp_path):
    mock_linear_pages(respx, P1, P2)
    rec = run(synth_config_dir(tmp_path), tmp_path / "data", NOW, linear_client(), None)
    assert rec.status == "partial"
    assert rec.sources["github"].ok is False and rec.sources["github"].error == "missing token"


def test_run_all_failed(tmp_path):
    rec = run(synth_config_dir(tmp_path), tmp_path / "data", NOW, None, None)
    assert rec.status == "failed" and rec.rows_changed == 0


@respx.mock
def test_run_logs_even_when_compute_raises(tmp_path, monkeypatch):
    import em.pipeline as pl
    import pytest

    def boom(*a, **k):
        raise RuntimeError("bad bands")

    monkeypatch.setattr(pl, "compute_all", boom)
    mock_linear_pages(respx, P1, P2)
    mock_github(respx)
    with pytest.raises(RuntimeError):
        run(synth_config_dir(tmp_path), tmp_path / "data", NOW, linear_client(), gh())
    store = JsonlStore(tmp_path / "data")
    from em.runlog import read_runs
    runs = read_runs(store)
    assert len(runs) == 1 and runs[0]["status"] == "partial" and "bad bands" in runs[0]["error"]
    assert set(last_success(store)) == {"linear", "github"}  # the sync is not lost


@respx.mock
def test_run_only_requested_sources(tmp_path):
    mock_linear_pages(respx, P1, P2)
    rec = run(synth_config_dir(tmp_path), tmp_path / "data", NOW, linear_client(), None, sources={"linear"})
    assert rec.status == "ok" and set(rec.sources) == {"linear"}


def test_last_success_takes_latest_ok_finish_per_source(tmp_path):
    store = JsonlStore(tmp_path)
    t1, t2 = datetime(2026, 10, 30, tzinfo=UTC), datetime(2026, 11, 2, tzinfo=UTC)
    append_run(store, RunRecord("a", t1, t1, "ok", {"linear": SyncResult("linear", True),
                                                    "github": SyncResult("github", True)}, 0, []))
    append_run(store, RunRecord("b", t2, t2, "partial", {"linear": SyncResult("linear", True),
                                                         "github": SyncResult("github", False, error="x")}, 0, []))
    assert last_success(store) == {"linear": t2, "github": t1}
    assert (tmp_path / "runs" / "2026-10.jsonl").exists() and (tmp_path / "runs" / "2026-11.jsonl").exists()
    line = (tmp_path / "runs" / "2026-11.jsonl").read_text().strip()
    assert json.loads(line)["sources"]["github"]["error"] == "x"


def test_last_failed_reads_each_sources_latest_run(tmp_path):
    from em.runlog import last_failed
    store = JsonlStore(tmp_path)
    assert last_failed(store) == set()
    t1, t2, t3 = (datetime(2026, 11, d, tzinfo=UTC) for d in (1, 2, 3))
    append_run(store, RunRecord("a", t1, t1, "failed", {"linear": SyncResult("linear", False),
                                                       "github": SyncResult("github", False)}))
    append_run(store, RunRecord("b", t2, t2, "ok", {"linear": SyncResult("linear", True)}))  # sync --source linear
    assert last_failed(store) == {"github"}
    append_run(store, RunRecord("c", t3, t3, "ok", {"github": SyncResult("github", True)}))
    assert last_failed(store) == set()


@respx.mock
def test_run_of_some_sources_keeps_an_unsynced_sources_latest_failure(tmp_path, monkeypatch):
    """Review fix (M2): `run(sources={"linear"})` treats GitHub as failed when its latest sync
    failed, as `em compute` does."""
    import em.pipeline as pipeline_mod
    config, data = synth_config_dir(tmp_path), tmp_path / "data"
    mock_linear_pages(respx, P1, P2)
    mock_github_5xx(respx)
    run(config, data, NOW, linear_client(), gh(sleep=lambda s: None))
    seen = []
    real = pipeline_mod.compute_all

    def spy(store, teams, catalogue, now, as_of, failed, *a, **kw):
        seen.append(set(failed))
        return real(store, teams, catalogue, now, as_of, failed, *a, **kw)

    monkeypatch.setattr(pipeline_mod, "compute_all", spy)
    respx.reset()
    mock_linear_pages(respx, P1, P2)
    rec = run(config, data, NOW, linear_client(), None, sources={"linear"})
    assert seen == [{"github"}]
    assert rec.status == "ok"  # the run itself only synced Linear, and that worked


def _shared_repo_teams():
    from conftest import example_team
    a = example_team()
    b = a.model_copy(update={"linear_team_key": "OTH", "linear_team_id": "team-oth"})
    return a, b


def _stored_pr(n, text):
    from em.model import PullRequest
    return PullRequest(id=f"o/shared#{n}", repo="o/shared", number=n, author="a", title=text, body="", head_ref="b",
                       created_at=NOW, additions=1, deletions=0, updated_at=NOW, linear_keys=[])


def test_a_team_added_later_to_a_shared_repo_gets_its_keys_on_stored_prs(tmp_path):
    """The configured key set is recorded per repo; when it changes, stored PRs are re-keyed locally (S18)."""
    from em.model import PullRequest
    from em.pipeline import rekey_stored_prs
    a, b = _shared_repo_teams()
    for t in (a, b):
        t.repos = [t.repos[0].model_copy(update={"name": "o/shared"})]
    store = JsonlStore(tmp_path)
    store.upsert([_stored_pr(1, f"{a.linear_team_key}-1 and OTH-2"), _stored_pr(2, "nothing")])
    assert rekey_stored_prs(store, [a]) == 1  # only the own key at first
    assert {p.number: p.linear_keys for p in store.load(PullRequest)} == {1: [f"{a.linear_team_key}-1"], 2: []}
    assert rekey_stored_prs(store, [a]) == 0  # unchanged key set: nothing to do
    assert rekey_stored_prs(store, [a, b]) == 1  # OTH added later
    assert {p.number: p.linear_keys for p in store.load(PullRequest)}[1] == sorted([f"{a.linear_team_key}-1", "OTH-2"])
    assert rekey_stored_prs(store, [a, b]) == 0
