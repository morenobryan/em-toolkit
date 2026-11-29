"""`em data` commands: sync the data directory with its git data branch."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Annotated

import typer

from em.cliutil import ConfigOpt, DataOpt, fail
from em.config import load_storage
from em.datarepo import DataRepoError, pull, push

data_app = typer.Typer(help="Sync the data directory with its git data branch.", no_args_is_help=True)


def _storage(config: Path, data: Path):
    return load_storage(config / "storage.yaml").model_copy(update={"local_path": data})


@data_app.command("pull")
def data_pull(config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
    """Clone or update the data branch into the data directory."""
    try:
        # EM_DATA_REMOTE overrides the remote URL (tests use a local bare repo).
        path = pull(_storage(config, data), remote_url=os.environ.get("EM_DATA_REMOTE"))
    except (subprocess.CalledProcessError, DataRepoError) as e:
        fail(f"data pull failed: {getattr(e, 'stderr', None) or e}")
    typer.echo(f"data branch ready at {path}")


@data_app.command("push")
def data_push(
    message: Annotated[str, typer.Option("-m", "--message", help="Commit message.")],
    config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
) -> None:
    """Commit everything in the data directory and push it."""
    try:
        pushed = push(_storage(config, data), message)
    except (subprocess.CalledProcessError, DataRepoError) as e:
        fail(f"data push failed: {e}")
    typer.echo("pushed" if pushed else "nothing to push")
