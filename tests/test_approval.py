"""The shared approval gate: error text per feature and one truth table for is_approved."""

from datetime import date
from itertools import product

import pytest
from pydantic import ValidationError

from em.approval import ApprovalGate, is_approved
from em.compare.config import CompareConfig
from em.people.config import PeersConfig

FEATURES = [(CompareConfig, "compare"), (PeersConfig, "peers")]


@pytest.mark.parametrize("cls,name", FEATURES)
@pytest.mark.parametrize("approved_on,note", [(None, "ok"), (date(2026, 1, 1), None), (date(2026, 1, 1), "  ")])
def test_enabling_needs_date_and_note(cls, name, approved_on, note):
    with pytest.raises(ValidationError) as exc:
        cls(enabled=True, approved_on=approved_on, approval_note=note)
    assert f"{name} cannot be enabled without approved_on and a non-blank approval_note" in str(exc.value)


@pytest.mark.parametrize("cls,name", FEATURES)
def test_disabled_needs_nothing_and_enabled_with_record_is_fine(cls, name):
    assert not is_approved(cls())
    assert is_approved(cls(enabled=True, approved_on=date(2026, 1, 1), approval_note="VP ok"))


def test_is_approved_truth_table_matches_the_old_checks():
    for enabled, approved_on, note in product([False, True], [None, date(2026, 1, 1)], [None, "", "  ", "ok"]):
        old = bool(enabled and approved_on and (note or "").strip())
        gate = ApprovalGate.model_construct(enabled=enabled, approved_on=approved_on, approval_note=note)
        assert is_approved(gate) is old
