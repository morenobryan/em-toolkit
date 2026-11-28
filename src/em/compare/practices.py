"""Learning-view text: one fixed, factual template per compared metric.

Nothing here is generated from, or mentions, any other team. Each entry is
(why it matters, practice pointer)."""

from __future__ import annotations

PRACTICES: dict[str, tuple[str, str]] = {
    "team.throughput_per_engineer": (
        "Throughput per engineer shows how much finished work each person's time turns into.",
        "Teams in the top quarter usually keep work items small and limit work in progress per person."),
    "flow.cycle_time": (
        "Long cycle times delay feedback and make work harder to plan.",
        "Teams in the top quarter usually split work into small slices and watch items that wait in one state."),
    "dora.deploy_frequency": (
        "Frequent deploys keep each change small and easy to roll back.",
        "Teams in the top quarter usually automate the release path and deploy small changes on demand."),
    "dora.change_failure_rate": (
        "A high change failure rate means more deploys need a fix or a rollback.",
        "Teams in the top quarter usually run automated checks before release and ship in small steps."),
    "dora.recovery_time": (
        "Slow recovery extends the time users are affected by a failure.",
        "Teams in the top quarter usually keep a rehearsed rollback and clear on-call ownership."),
    "commitment.say_do": (
        "Say-do shows how much of what a cycle starts with is finished in that cycle.",
        "Teams in the top quarter usually plan to recent delivery and hold back room for unplanned work."),
    "velocity.cv": (
        "Large swings in cycle velocity make forecasts less reliable.",
        "Teams in the top quarter usually size work consistently and avoid changing scope mid-cycle."),
    "estimation.signal_strength": (
        "Estimates help planning only when larger estimates tend to mean more elapsed time.",
        "Teams in the top quarter usually calibrate estimates against finished work and re-size drifting items."),
    "pr.time_to_first_review": (
        "Long review waits stall work in progress.",
        "Teams in the top quarter usually agree a review rota or a same-day review norm."),
    "pr.time_to_merge": (
        "Pull requests that stay open a long time collect conflicts and delay feedback.",
        "Teams in the top quarter usually keep pull requests small and merge as soon as they are approved."),
}
