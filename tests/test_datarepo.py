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
    return StorageConfig(owner="o", repo="r", branch=BRANCH, local_path=path, sign_commits=False)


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


def test_push_conflicting_rebase_is_aborted(tmp_path):
    remote = bare_repo(tmp_path)
    a, b = clone(remote, tmp_path / "a"), clone(remote, tmp_path / "b")
    (b / "runs.jsonl").write_text("b\n")
    git(b, "add", "-A")
    git(b, "commit", "-m", "b")
    git(b, "push", "origin", BRANCH)
    (a / "runs.jsonl").write_text("a\n")
    with pytest.raises(DataRepoError):
        push(storage_at(a), "m")
    assert not (a / ".git" / "rebase-merge").exists() and not (a / ".git" / "rebase-apply").exists()
    assert git(a, "rev-parse", "--abbrev-ref", "HEAD").strip() == BRANCH


def test_sign_flags():
    from em.datarepo import _sign_flags
    assert _sign_flags(None) == []
    assert _sign_flags(False) == ["-c", "commit.gpgsign=false"]
    assert _sign_flags(True) == ["-c", "commit.gpgsign=true"]


def test_none_adds_no_signing_flag_and_false_does_(tmp_path, monkeypatch):
    import em.datarepo as dr
    seen = []
    real = subprocess.run

    def spy(cmd, **kw):
        seen.append(cmd)
        return real(cmd, **kw)

    monkeypatch.setattr(dr.subprocess, "run", spy)
    for i, sign in enumerate((None, False)):
        (tmp_path / f"r{i}").mkdir()
        remote = bare_repo(tmp_path / f"r{i}", with_branch=False)
        seen.clear()
        st = StorageConfig(owner="o", repo="r", branch=BRANCH, local_path=tmp_path / f"d{i}",
                           sign_commits=sign)
        pull(st, remote_url=str(remote))
        commits = [c for c in seen if "--allow-empty" in c]
        assert len(commits) == 1
        has = any("commit.gpgsign=false" in c for c in commits[0])
        assert has is (sign is False)
        assert not any("commit.gpgsign" in " ".join(c) for c in seen if "clone" in c)


def test_push_raises_after_second_failure(tmp_path):
    remote = bare_repo(tmp_path)
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    a = clone(remote, tmp_path / "a")
    (a / "y").write_text("y")
    with pytest.raises(DataRepoError):
        push(storage_at(a), "m")


def test_pull_keeps_local_uncommitted_changes(tmp_path):
    """M3: a sync writes into the checkout before it is pushed; pulling then must not fail on the
    dirty tree."""
    remote = bare_repo(tmp_path)
    a = clone(remote, tmp_path / "a")
    path = pull(storage_at(tmp_path / "data"), remote_url=str(remote))
    (path / "README").write_text("local edit")
    commit_file(a, "new")
    git(a, "push", "origin", BRANCH)
    pull(storage_at(path), remote_url=str(remote))
    assert (path / "new").exists() and (path / "README").read_text() == "local edit"
    # pull committed the local data; the next push still publishes it
    assert push(storage_at(path), "sync") is True
    assert git(remote, "show", f"{BRANCH}:README") == "local edit"


def test_pull_conflicting_local_changes_fails_loudly_and_loses_nothing(tmp_path):
    """Review fix (M3): --autostash could leave conflict markers that the next push published.
    pull now commits local changes first and aborts a conflicting rebase."""
    remote = bare_repo(tmp_path)
    a = clone(remote, tmp_path / "a")
    path = pull(storage_at(tmp_path / "data"), remote_url=str(remote))
    (a / "README").write_text("remote edit")
    git(a, "commit", "-am", "remote")
    git(a, "push", "origin", BRANCH)
    (path / "README").write_text("local edit")
    with pytest.raises(DataRepoError, match="conflict with the remote"):
        pull(storage_at(path), remote_url=str(remote))
    assert not (path / ".git" / "rebase-merge").exists() and not (path / ".git" / "rebase-apply").exists()
    for f in path.rglob("*"):
        if f.is_file() and ".git" not in f.parts:
            assert "<<<<<<<" not in f.read_text(errors="ignore"), f
    assert (path / "README").read_text() == "local edit"
    assert git(path, "show", "HEAD:README") == "local edit"  # the local commit is still there
    assert git(path, "status", "--porcelain").strip() == ""


def test_interrupted_temp_files_are_never_committed(tmp_path):
    """An interrupted atomic_write leaves .<name>.<random>.tmp next to the file; push skips it."""
    remote = bare_repo(tmp_path)
    a = clone(remote, tmp_path / "a")
    (a / "state").mkdir()
    (a / "state" / ".cursors.json.abc123.tmp").write_text("half")
    (a / ".cache.sqlite.42.tmp").write_text("x")
    (a / "state" / "cursors.json").write_text("{}\n")
    assert push(storage_at(a), "m") is True
    files = remote_files(remote)
    assert "state/cursors.json" in files and not any(f.endswith(".tmp") for f in files)


def test_pull_failure_without_a_conflict_is_reported_generically(tmp_path, monkeypatch):
    """A failed rebase that leaves no rebase in progress is not called a conflict."""
    import em.datarepo as datarepo
    remote = bare_repo(tmp_path)
    path = pull(storage_at(tmp_path / "data"), remote_url=str(remote))
    real = datarepo._git
    calls = []

    def failing(cwd, *args, **kw):
        calls.append(args)
        if args and args[0] == "rebase" and "--abort" not in args:
            raise subprocess.CalledProcessError(1, ["git", *args], stderr="fatal: something else")
        return real(cwd, *args, **kw)

    monkeypatch.setattr(datarepo, "_git", failing)
    with pytest.raises(DataRepoError) as err:
        pull(storage_at(path), remote_url=str(remote))
    assert "conflict" not in str(err.value) and "could not update the data repo" in str(err.value)
    assert ("rebase", f"origin/{BRANCH}") in calls  # rebased onto the fetched branch


def test_push_gives_the_pull_commit_the_push_message(tmp_path):
    """M7: local data `pull` committed ("Local data before pull") is published under the push message."""
    remote = bare_repo(tmp_path)
    path = pull(storage_at(tmp_path / "data"), remote_url=str(remote))
    (path / "local").write_text("data")
    pull(storage_at(path), remote_url=str(remote))
    assert git(path, "log", "-1", "--format=%s").strip() == "Local data before pull"
    assert push(storage_at(path), "sync: 2026-11-30") is True
    assert git(remote, "log", "-1", "--format=%s", BRANCH).strip() == "sync: 2026-11-30"
    assert "Local data before pull" not in git(remote, "log", "--format=%s", BRANCH)


def test_sqlite_journals_are_never_committed(tmp_path):
    """M8: a crash can leave the cache's journal files behind; push skips them."""
    remote = bare_repo(tmp_path)
    a = clone(remote, tmp_path / "a")
    for name in ("cache.sqlite-journal", "cache.sqlite.123.tmp-journal", "cache.sqlite.123.tmp"):
        (a / name).write_text("x")
    (a / "state.json").write_text("{}\n")
    assert push(storage_at(a), "m") is True
    assert remote_files(remote) == {"README", "state.json"}
