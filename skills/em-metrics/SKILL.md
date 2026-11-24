---
name: em-metrics
description: Use when the user asks about team delivery metrics, cycle time, throughput, velocity, DORA, estimates, forecasts, or whether a metric is getting better or worse.
---

# em-metrics

Goal: answer metric questions strictly from what `em` computed, with enough context to be read correctly.

## Steps

1. Answer only from `uv run em query <metric> --team <KEY> --json` and `uv run em query <metric> --describe --json`. Use `uv run em query --list --json` to find metric ids.
2. For every figure, state: the definition, `n`, coverage, method version, and status.
3. For forecasts, use `uv run em forecast how-many --weeks N --unit items|points --json` or `uv run em forecast when --target X --unit items|points --json`. Quote P50, P85 and P95 together with the backtest calibration. P85 means reached in 85% of trials.

## Statuses and flags

- `low_n`: too few observations to trust; show the value only with that caveat.
- `insufficient_data`: not enough history (or the period has not ended); there is no value to give.
- `not_configured`: a config section is still `needs_review`; no value exists. Suggest em-setup.
- `provisional`: computed, but treat as tentative.
- `extras.open_period`: the current, incomplete period. Do not read it as a drop or a trend point.
- Window rows (rolling windows) have no control limits or signals; do not describe them as in or out of control.

## Hard rules

- Never compute, round differently, average, or extrapolate numbers. If `em` did not produce it, say it is not available.
- Never compare raw points across teams; each team's scale differs. Only cross-team-safe values may be set side by side.
- Never rank people. Individual-level data is private to the user: do not output per-person data unless the user explicitly asks, and never suggest sharing it.
- Do not turn a signal into a verdict; describe what the data shows and its limits.
