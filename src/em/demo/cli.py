"""`em demo generate`: write a fake sandbox for trying the toolkit without Linear or GitHub."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from em.cliutil import fail, now_or
from em.demo.generate import generate
from em.demo.safety import DemoTargetError

demo_app = typer.Typer(help="Fake demo sandbox for trying the toolkit without Linear or GitHub access.",
                       no_args_is_help=True)


@demo_app.command("generate")
def demo_generate(
    out: Annotated[Path, typer.Option("--out", help="Sandbox folder to write (config/, data/, TOUR.md).")] = Path("demo"),
    seed: Annotated[int, typer.Option("--seed", help="Seed for the fake details; the stories stay the same.")] = 1,
    now: Annotated[Optional[str], typer.Option("--now", help="End the fake history at this time (ISO 8601; default: now).")] = None,
    force: Annotated[bool, typer.Option("--force", help="Replace an earlier demo sandbox in --out.")] = False,
    config: Annotated[Path, typer.Option("--config", help="Config directory (its storage.yaml names the data repo to protect).")] = Path("config"),
) -> None:
    """Write a demo sandbox with a fake year of history for four teams, plus TOUR.md."""
    try:
        when = now_or(now)
    except ValueError:
        fail(f"not an ISO 8601 time: {now!r}")
    if now is None:
        when = when.replace(microsecond=0)
    try:
        result = generate(out, seed, when, force, config, now_arg=now)
    except DemoTargetError as exc:
        fail(str(exc))
    typer.echo(f"wrote {result.config}, {result.data} and {result.tour}")
    typer.echo(f"next: open {result.tour}")
