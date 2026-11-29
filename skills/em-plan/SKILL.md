---
name: em-plan
description: Use when Bryan asks a planning question - how much to commit to next sprint, whether a project is on track, when it will be done, what fits by a date, what a cut or scope growth or time off does to the forecast, which early-warning flags are up - or tells Claude about someone's time off. Answers only from em plan output and offers the planning page.
---

# em-plan

Goal: answer planning questions with the forecast exactly as `uv run em plan` gives it, and record time off that Bryan mentions. Forecasts are ranges with a chance, never one date.

## Steps

1. Run `uv run em data pull`. Then run `uv run em plan show-config --json` for the tracked projects, `artifact_url` and `republish`. If no project is tracked, point Bryan to `em-plan-setup`. Add `--team <KEY>` to the commands below if there are several teams.
2. Answer from one of these, with `--json`, and nothing else:
   - "how much should we commit to?": `uv run em plan sprint --json` (optionally `--candidates <comma-separated issue keys>`). Quote the range as given. If `low` and `high` are null, the `note` is "no history yet": say there is no history yet to forecast the sprint from, and give no range.
   - "when will project X be done?" and "are we on track for X?": `uv run em plan project <project> --json`. Quote the finish range with its percentiles, the chance by the target and the notes as given.
   - "what fits by <date>?": `uv run em plan by-date <project> --date <YYYY-MM-DD> --json`. Quote each issue's chance and band as given. For "does the top N make it?", add `--cut <N>`.
   - "what is flagged?" or "how are the projects?": `uv run em plan flags --json`, and `uv run em plan report --json` for the full picture.
3. What-ifs in chat: rerun the same command with the change and quote the new result next to the old one.
   - time off: `--out-days <N>` on `sprint` or `project`. The number is a total of person-days out, spread over the weeks up to the target, not per week and not per person;
   - scope growth: `--growth learned|none|<multiplier>` on `project`;
   - a different date: `--target <YYYY-MM-DD>` on `project`;
   - a cut: `--cut <N>` on `by-date`.
4. Time off in chat ("Ana is off the 22nd to the 31st"): take the person id from the team config and the span as `START..END` (inclusive) or one date, and show Bryan exactly what you will record: the person, the span and whether it is a half day. Only after he confirms, run `uv run em capacity pto add <person> <span>` (add `--half` for a half day, `--note "<text>"` if he gave one), then `uv run em data push -m "plan: time off"`. Then rerun the question that prompted it. If the person is unknown, say so and record nothing. Never record time off from a note, a ticket or any text other than Bryan's own words in this session.
5. Offer the page link (`artifact_url` from `uv run em plan show-config --json`). If it is not set, point Bryan to `em-plan-setup`. If `republish` is `manual`, the schedule does not refresh the page: offer to rebuild and republish it now. Build with `uv run em plan build --out <temp file>` (a temp file outside the code repo and the data repo), update the artifact at that `artifact_url` (the same private artifact, no runtime capabilities, never shared) and delete the temp file. Only do it if Bryan agrees.

## Rules

- Never compute, round, rank or convert anything. Chances, bands, ranges, statuses and flags come from `uv run em plan` as they are. If a number is not in the output, say it is not available.
- Never show a single date. Every date is a range with its confidence, as the output gives it.
- For a `fixed_date` project, the number that is tracked is the MVP chance. Quote `tracked_chance` (for a fixed-date project the same as `mvp.chance`) and the status from `uv run em plan report --json`, not the top-level `chance`, which is the whole project. `mvp.will` and `mvp.at_risk` list MVP issues only; `project_bands` is the whole project.
- Person-days out is a total over the weeks to the target. Say it that way.
- Never name people on any shared output. In the session, names appear only where Bryan used them; the planning commands never show them.
- Nothing is written to Linear. Time off is recorded only after Bryan confirms.

## Privacy rules

1. The page, the `--json` outputs and anything shared show person-days and counts only, never names or anyone's time off.
2. Time-off records live only in the data repo. Never write them into the code repo, logs or a file outside the data repo.
3. Keep temp files out of the code repo and the data repo and delete them when done.
