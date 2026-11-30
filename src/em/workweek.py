"""The team's working week: holidays and the after-hours window, read from config files.

Core metrics need both, but the files are owned by the private tier (ceremonies.yaml, health.yaml),
so this module reads only the keys it needs and never imports those packages.
"""

from __future__ import annotations

from datetime import date, time
from pathlib import Path

from pydantic import TypeAdapter, field_validator, model_validator

from em.config import ConfigModel
from em.yamlio import safe_load

DATA_CEREMONIES = Path("config") / "ceremonies.yaml"
EXAMPLE_FILE = "ceremonies.example.yaml"


class AfterHours(ConfigModel):
    """Working window [start, end) in the team timezone; events outside it count as after hours."""
    start: str = "08:00"
    end: str = "19:00"

    @field_validator("start", "end")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        try:
            time.fromisoformat(v)
        except ValueError:
            raise ValueError(f"after_hours time must be HH:MM, got {v!r}") from None
        return v

    @model_validator(mode="after")
    def _ordered(self) -> AfterHours:
        if time.fromisoformat(self.start) >= time.fromisoformat(self.end):
            raise ValueError(f"after_hours start {self.start} must be before end {self.end}")
        return self

    def window(self) -> tuple[time, time]:
        return time.fromisoformat(self.start), time.fromisoformat(self.end)


def load_after_hours(config_dir: Path) -> tuple[time, time]:
    """The working window from <config>/health.yaml `after_hours`; 08:00-19:00 when the file or the
    section is absent. Only that section is read, so the metric pipeline does not depend on the
    dashboard areas being valid; an invalid window still fails loudly."""
    path = Path(config_dir) / "health.yaml"
    raw = (safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    return AfterHours.model_validate(raw.get("after_hours") or {}).window()


# The keys CeremoniesConfig requires (tests/test_workweek.py checks the two agree). Holidays count only
# from a file that has them, as when the whole ceremonies config had to load.
CEREMONIES_REQUIRED = ("team", "bryan_email", "timezone")


def load_holidays(config_dir: Path, data_dir: Path) -> list[date]:
    """Holidays from the ceremonies config (Ruling Q3, A4): <data>/config/ceremonies.yaml; without it
    there are none (the synthetic example's holidays are never used). The `holidays` key counts only when the file also has the
    required ceremonies keys (`CEREMONIES_REQUIRED`, as strings); a missing or unreadable file, one
    without those keys or an invalid list gives none, so after-hours then counts weekends only. The
    rest of the file is not validated here."""
    real = Path(data_dir) / DATA_CEREMONIES
    if not real.exists():
        return []  # the example file's holidays are not real ones
    path = real
    try:
        raw = safe_load(path.read_text()) or {}
        if not all(isinstance(raw.get(k), str) for k in CEREMONIES_REQUIRED):
            return []
        return list(TypeAdapter(list[date]).validate_python(raw.get("holidays") or []))
    except Exception:
        return []
