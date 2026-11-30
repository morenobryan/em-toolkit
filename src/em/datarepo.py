"""Data repository sync: the JSONL history lives on its own git branch (`claude/data`).

Signing follows StorageConfig.sign_commits (Ruling R9): None respects the git config;
False/True pass -c commit.gpgsign on commit-creating calls. The SQLite cache is excluded via .git/info/exclude.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from em.config import StorageConfig

GIT = ["git"]
# The cache, its SQLite journals, a cache rebuild a crash left behind, and an interrupted atomic_write temp file.
LOCAL_EXCLUDES = ("cache.sqlite", "cache.sqlite.*.tmp", ".*.tmp", "cache.sqlite*-journal",
                  "cache.sqlite*.tmp-journal")
PULL_COMMIT_MESSAGE = "Local data before pull"


class DataRepoError(Exception):
    pass


def _sign_flags(sign: bool | None) -> list[str]:
    return [] if sign is None else ["-c", f"commit.gpgsign={'true' if sign else 'false'}"]


def _git(cwd: Path | None, *args: str, check: bool = True, sign: bool | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([*GIT, *_sign_flags(sign), *args], cwd=cwd, check=check, capture_output=True, text=True)


def _remote_has_branch(path: Path, branch: str) -> bool:
    res = _git(path, "ls-remote", "--exit-code", "--heads", "origin", branch, check=False)
    return res.returncode == 0


def pull(storage: StorageConfig, remote_url: str | None = None) -> Path:
    """Clone (or update) the data repo at `local_path` on `branch`; create the branch as an
    orphan with an empty commit when the remote does not have it yet."""
    path = Path(storage.local_path)
    url = remote_url or f"git@github.com:{storage.owner}/{storage.repo}.git"
    branch = storage.branch
    if not (path / ".git").exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        _git(None, "clone", url, str(path))
    if _remote_has_branch(path, branch):
        _git(path, "fetch", "origin", branch)
        local = _git(path, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
        if local.returncode == 0:
            _git(path, "checkout", branch)
            # A sync may have written data that is not pushed yet (M3): commit it locally, as push
            # does, then rebase it onto the remote. A conflict aborts the rebase, so nothing is
            # lost and no conflict marker is left for the next push to publish.
            _commit_local(path, PULL_COMMIT_MESSAGE, storage.sign_commits)
            try:
                _git(path, "rebase", f"origin/{branch}", sign=storage.sign_commits)  # fetched above
            except subprocess.CalledProcessError as e:
                git_dir = path / ".git"
                if (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists():
                    _git(path, "rebase", "--abort", check=False)
                    raise DataRepoError(f"data repo has local changes that conflict with the remote; "
                                        f"resolve them in {path} and retry") from e
                raise DataRepoError(f"could not update the data repo in {path} from the remote; "
                                    f"local data is kept; retry") from e
        else:
            _git(path, "checkout", "-b", branch, "--track", f"origin/{branch}")
    elif _git(path, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0:
        _git(path, "checkout", branch)
    else:
        _git(path, "checkout", "--orphan", branch)
        _git(path, "rm", "-rf", "--ignore-unmatch", "--quiet", ".")
        _git(path, "commit", "--allow-empty", "-m", "Initialize data branch", sign=storage.sign_commits)
    return path


def _exclude_cache(path: Path) -> None:
    exclude = path / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    current = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    missing = [e for e in LOCAL_EXCLUDES if e not in current.split("\n")]
    if missing:
        exclude.write_text(current + ("" if current.endswith("\n") or not current else "\n")
                           + "\n".join(missing) + "\n", encoding="utf-8")


def _commit_local(path: Path, message: str, sign: bool | None) -> bool:
    """Commit every local change (the cache excluded). True if there was something to commit."""
    _exclude_cache(path)
    _git(path, "add", "-A")
    if not _git(path, "status", "--porcelain").stdout.strip():
        return False
    _git(path, "commit", "-m", message, sign=sign)
    return True


def _fail(action: str, e: subprocess.CalledProcessError) -> DataRepoError:
    return DataRepoError(f"{action} failed: {(e.stderr or e.stdout or str(e)).strip()}")


def push(storage: StorageConfig, message: str) -> bool:
    """Commit everything and push. Returns False when there was nothing to commit and
    nothing to publish. On rejection: `git pull --rebase`, then one more push; a second
    failure raises DataRepoError."""
    path = Path(storage.local_path)
    branch = storage.branch
    try:
        dirty = _commit_local(path, message, storage.sign_commits)
        if not dirty and _remote_has_branch(path, branch):
            # a commit `pull` made of local data is still unpublished
            ahead = _git(path, "rev-list", "--count", f"origin/{branch}..HEAD", check=False)
            if ahead.returncode != 0 or ahead.stdout.strip() == "0":
                return False
            dirty = True
            if _git(path, "log", "-1", "--format=%s", check=False).stdout.strip() == PULL_COMMIT_MESSAGE:
                # the commit `pull` made of local data is still unpublished: it gets the push message
                _git(path, "commit", "--amend", "-m", message, sign=storage.sign_commits)
    except subprocess.CalledProcessError as e:
        raise _fail("commit", e) from e
    try:
        _git(path, "push", "-u", "origin", branch)
    except subprocess.CalledProcessError:
        try:
            _git(path, "pull", "--rebase", "origin", branch, sign=storage.sign_commits)
            _git(path, "push", "-u", "origin", branch)
        except subprocess.CalledProcessError as e:
            _git(path, "rebase", "--abort", check=False)  # never leave the repo mid-rebase
            raise _fail("push", e) from e
    return dirty
