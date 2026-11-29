from __future__ import annotations

from typing import Any

import yaml

_LOADER = yaml.CSafeLoader if yaml.__with_libyaml__ else yaml.SafeLoader


def safe_load(stream: Any) -> Any:
    """yaml.safe_load, using libyaml's C parser when available."""
    return yaml.load(stream, Loader=_LOADER)
