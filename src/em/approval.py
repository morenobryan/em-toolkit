"""The approval gate shared by the opt-in cross-population features (peers, compare)."""

from datetime import date
from typing import ClassVar

from pydantic import model_validator

from em.config import ConfigModel


class ApprovalGate(ConfigModel):
    """A feature that stays off until an approval date and a note are on record.

    Subclasses set GATE_NAME, which the error message names.
    """

    GATE_NAME: ClassVar[str] = "feature"

    enabled: bool = False
    approved_on: date | None = None
    approval_note: str | None = None

    @model_validator(mode="after")
    def _approval_required(self):
        if self.enabled and not _on_record(self):
            raise ValueError(f"{self.GATE_NAME} cannot be enabled without approved_on and a non-blank approval_note")
        return self


def _on_record(gate: ApprovalGate) -> bool:
    return bool(gate.approved_on and (gate.approval_note or "").strip())


def is_approved(gate: ApprovalGate) -> bool:
    """The one approval gate: the feature is on and approval is on record."""
    return bool(gate.enabled and _on_record(gate))
