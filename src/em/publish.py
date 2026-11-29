"""Settings and commands shared by every feature that publishes a page (dashboard, plan, VP page)."""

from pathlib import Path
from typing import Annotated, Any, Callable, Literal

import typer

from em.config import ConfigModel


class PublishSettings(ConfigModel):
    """Where the page is published and whether the sync schedule republishes it."""

    artifact_url: str | None = None
    republish: Literal["auto", "manual"] = "auto"


def add_publish_commands(
    app: typer.Typer,
    *,
    load: Callable[[Path, Path], Any],
    save: Callable[[Any, dict, Path], Any],
    url_doc: str,
    republish_doc: str,
    url_help: str | None = None,
    mode_help: str = "auto | manual",
    url_message: str | None = None,
    strip_url: bool = False,
    check_mode: bool = True,
) -> None:
    """Register `set-url` and `set-republish` on `app`.

    `load(config, data)` returns the feature's config, failing in the feature's own way.
    `save(cfg, updates, data)` writes `updates` (publish-settings keys only) into the data repo.
    The remaining arguments keep each feature's own help and output text.
    """
    from em.cliutil import ConfigOpt, DataOpt, fail

    def set_url(url: Annotated[str, typer.Argument(help=url_help)],
                config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        value = url.strip() if strip_url else url
        save(load(config, data), {"artifact_url": value}, data)
        typer.echo(url_message or f"artifact_url: {value}")

    def set_republish(mode: Annotated[str, typer.Argument(help=mode_help)],
                      config: ConfigOpt = Path("config"), data: DataOpt = Path("data")) -> None:
        if check_mode and mode not in ("auto", "manual"):
            fail("mode must be auto or manual")
        save(load(config, data), {"republish": mode}, data)
        typer.echo(f"republish: {mode}")

    set_url.__doc__ = url_doc
    set_republish.__doc__ = republish_doc
    app.command("set-url")(set_url)
    app.command("set-republish")(set_republish)
