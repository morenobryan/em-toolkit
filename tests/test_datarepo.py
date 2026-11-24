import subprocess
from pathlib import Path

import pytest

from em.config import StorageConfig
from em.datarepo import DataRepoError, pull, push

BRANCH = "claude/data"


@pytest.fixture(autouse=True)
def git_env(monkeypatch, tmp_path):
    """Isolate git from the user's config; identity and signing are set via env only."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "nogitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for k, v in (("NAME", "Test"), ("EMAIL", "test@example.com")):
        monkeypatch.setenv(f"GIT_AUTHOR_{k}", v)
        monkeypatch.setenv(f"GIT_COMMITTER_{k}", v)


def git(cwd, *args):
    return subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


def commit_file(repo: Path, name: str):
    (repo / name).write_text(name)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", name)


def bare_repo(tmp_path: Path, with_branch: bool = True) -> Path:
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    if with_branch:
        seed = tmp_path / "seed"
        git(tmp_path, "clone", str(remote), str(seed))
        git(seed, "checkout", "-b", BRANCH)
        commit_file(seed, "README")
        git(seed, "push", "origin", BRANCH)
    return remote


def clone(remote: Path, dest: Path) -> Path:
    git(dest.parent, "clone", "-b", BRANCH, str(remote), str(dest))
    return dest


def storage_at(path: Path) -> StorageConfig:
    return StorageConfig(owner="o", repo="r", branch=BRANCH, local_path=path)


def remote_files(remote: Path) -> set[str]:
    return set(git(remote, "ls-tree", "-r", "--name-only", BRANCH).split())


def test_pull_clones_existing_branch(tmp_path):
    remote = bare_repo(tmp_path)
    path = pull(storage_at(tmp_path / "data"), remote_url=str(remote))
    assert path == tmp_path / "data" and (path / "README").exists()
    assert git(path, "rev-parse", "--abbrev-ref", "HEAD").strip() == BRANCH


def test_pull_creates_orphan_branch_with_empty_commit(tmp_path):
    remote = bare_repo(tmp_path, with_branch=False)
    path = pull(storage_at(tmp_path / "data"), remote_url=str(remote))
    assert git(path, "rev-parse", "--abbrev-ref", "HEAD").strip() == BRANCH
    assert git(path, "rev-list", "--count", "HEAD").strip() == "1"
    assert git(path, "ls-files").strip() == ""
    assert push(storage_at(path), "x") is False  # nothing to commit, but the branch is published
    assert BRANCH in git(remote, "branch", "--list", BRANCH)


def test_pull_updates_existing_checkout(tmp_path):
    remote = bare_repo(tmp_path)
    a = clone(remote, tmp_path / "a")
    path = pull(storage_at(tmp_path / "data"), remote_url=str(remote))
    commit_file(a, "new")
    git(a, "push", "origin", BRANCH)
    pull(storage_at(path), remote_url=str(remote))
    assert (path / "new").exists()


def test_push_noop_returns_false(tmp_path):
    remote = bare_repo(tmp_path)
    a = clone(remote, tmp_path / "a")
    assert push(storage_at(a), "m") is False


def test_push_commits_and_pushes(tmp_path):
    remote = bare_repo(tmp_path)
    a = clone(remote, tmp_path / "a")
    (a / "f").write_text("1")
    assert push(storage_at(a), "add f") is True
    assert "f" in remote_files(remote)
    assert git(remote, "log", "-1", "--format=%s", BRANCH).strip() == "add f"


def test_push_rebases_once_on_conflict(tmp_path):
    remote = bare_repo(tmp_path)
    a, b = clone(remote, tmp_path / "a"), clone(remote, tmp_path / "b")
    commit_file(b, "x")
    git(b, "push", "origin", BRANCH)
    (a / "y").write_text("y")
    assert push(storage_at(a), "m") is True
    assert {"x", "y"} <= remote_files(remote)


def test_push_raises_after_second_failure(tmp_path):
    remote = bare_repo(tmp_path)
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    a = clone(remote, tmp_path / "a")
    (a / "y").write_text("y")
    with pytest.raises(DataRepoError):
        push(storage_at(a), "m")
