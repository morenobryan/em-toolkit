"""Settings shared by every feature that publishes a page (dashboard, plan, VP page).

The `set-url` / `set-republish` command factory lives in `em.cliutil` (`add_publish_commands`).
"""

from typing import Literal

from em.config import ConfigModel


class PublishSettings(ConfigModel):
    """Where the page is published and whether the sync schedule republishes it."""

    artifact_url: str | None = None
    republish: Literal["auto", "manual"] = "auto"
