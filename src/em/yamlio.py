from __future__ import annotations

import io
from typing import Any

import yaml

_LOADER = yaml.CSafeLoader if yaml.__with_libyaml__ else yaml.SafeLoader


def safe_load(stream: Any) -> Any:
    """yaml.safe_load, using libyaml's C parser when available.

    On a parse error the input is re-parsed with the pure-Python `yaml.SafeLoader`, so the error that
    propagates (message, excerpt and caret) is exactly the one `yaml.safe_load` raises, and input only
    libyaml rejects still loads as `yaml.safe_load` loads it. A file-like
    argument is read to text first and keeps its `name` in the error marks.
    """
    name = None
    if not isinstance(stream, (str, bytes)):
        name = getattr(stream, "name", "<file>")
        stream = stream.read()
    try:
        return yaml.load(stream, Loader=_LOADER)
    except yaml.YAMLError:
        if _LOADER is yaml.SafeLoader:
            raise
        retry: Any = stream
        if name is not None:
            retry = io.BytesIO(stream) if isinstance(stream, bytes) else io.StringIO(stream)
            retry.name = name
        # Raises pyyaml's own error; if the pure parser accepts what libyaml rejected, its result is
        # what `yaml.safe_load` returns, so return it.
        return yaml.load(retry, Loader=yaml.SafeLoader)
