---
name: em-health
description: Use when the user asks how the team is doing or about team health, the health dashboard, which areas are red or yellow, what to address first, or wants a fresh copy of the health page.
---

# em-health

Goal: answer "how is the team doing?" from the dashboard model, exactly as the page shows it. The page is team-level and visible only to Bryan.

## Steps

1. Run `uv run em data pull`, then `uv run em dashboard build --json` (add `--team <KEY>` if there are several teams). This is the only source for the answer.
2. Report the overall light, the counts of red and yellow areas and the stale banner if the model has one.
3. Name the "Address first" entries (`address_first`) in the order the model lists them, by their `rank`. For each, quote its colour, reason, `n` and `period` exactly as given.
4. For each area Bryan asks about, quote its colour and the reasons for it. Health-check results are the team's own rating: say so, with the date it was rated and its trend as given.
5. Offer the page link from `uv run em dashboard show-config --json` (`artifact_url`). If `artifact_url` is not set, point Bryan to `em-health-setup`.
6. If `republish: manual` is shown by `uv run em dashboard show-config --json`, the schedule does not refresh the page. Offer to rebuild and republish it now: build with `uv run em dashboard build --out <temp file>` (a temp file outside the code repo and the data repo), update the artifact at that `artifact_url` (the same private artifact, no runtime capabilities, never shared), and delete the temp file. Only do it if Bryan agrees.
7. If Bryan gives the team's health-check ratings in the session, hand over to the `em-capture` skill (section "Entering a health check directly"): every rating needs an evidence quote and goes through `uv run em dashboard health-check`.

## Rules

- Never compute, rank or recolour anything. Colours, reasons, n, dates and order come from the model as they are. If a number is not in the output, say it is not available.
- Never show per-person data, and never publish or share the page: it is private to Bryan.
- Never change `dashboard.yaml` by hand.

## Privacy rules

1. The answer holds team-level data only. If Bryan asks about one person, say the dashboard has no per-person view.
2. The page is visible only to Bryan; never share it.
3. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and the data repo and delete them when done.
