"""Suggested 1:1 questions. Signals may only suggest questions from these template sets.

Templates are open and neutral: they ask, offer help and never judge. `pick` chooses one
deterministically, so the same issue gets the same question on every run.
"""

from __future__ import annotations

import hashlib

STUCK_QUESTIONS: tuple[str, ...] = (
    "Anything slowing down {key}? Want a second pair of eyes?",
    "How is {key} going? Is anything in the way I could help clear?",
    "What's left on {key}, and is there anything you're waiting on?",
    "Has {key} turned out bigger than it looked? Should we split it or pull someone in?",
)

SLIPPING_QUESTIONS: tuple[str, ...] = (
    "How are the last few weeks feeling? Is anything taking more of your time than usual?",
    "Is there anything outside the tickets pulling at your time lately that I should know about?",
    "Is anything getting in your way right now that I could help with?",
    "How is your workload feeling? Anything you'd like to hand off or get help with?",
)


def pick(templates: tuple[str, ...], key: str) -> str:
    """The template chosen by a stable hash of `key`, formatted with `{key}`."""
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return templates[int.from_bytes(digest[:8], "big") % len(templates)].format(key=key)
