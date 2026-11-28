---
name: em-compare
description: Use when Bryan asks how his team compares with the rest of the company - where a metric sits against the company range, what the biggest gaps are, what to learn from them, or how the VP page looks. Answers only from em compare report output and never names, ranks or lists other teams.
---

# em-compare

Goal: answer "how do we compare?" with the report exactly as `uv run em compare report --json` gives it. The comparison is Bryan's team against the company range; no other team appears anywhere.

## Steps

1. Run `uv run em data pull`, then `uv run em compare report --json` (add `--team <KEY>` if there are several teams). Answer from that output and nothing else.
2. If `status` is `disabled`, say the reason as given ("Cross-team comparison is off until access and approval are confirmed") and point Bryan to `em-compare-setup`. Quote `ours` only if he asks for our own values.
3. For each metric Bryan asks about, quote from the output exactly: our value, the company range and median, `n_teams`, the position (`within`, `better`, `worse`, `not_comparable`, `not_enough_teams` or `no_data`) and the trend, with the window (`window_weeks`) and `data_as_of`. Quote every `text` as given, for example "fewer than 5 teams to compare" or "not measured the same way".
4. "What should we work on?" Quote `gaps` and `diverging` as given, with their reason and practice text. They come from fixed text in code; add nothing to it.
5. Offer the VP page link (`vp_page.artifact_url` and `vp_page.republish` from `uv run em compare status --json`, which prints no labels). If it is not set, point Bryan to `em-compare-setup`. If `republish` is `manual`, offer to rebuild it now: `uv run em compare build-vp --out <temp file>` (a temp file outside the code repo and the data repo), update the artifact at that URL (the same private artifact, no runtime capabilities, never shared) and delete the temp file. Only do it if Bryan agrees.

## Rules

- Never name, rank or list teams. Never say how many teams are above or below us, and never give another team's value, minimum or maximum. If asked "who is best at this?", say the comparison does not name teams.
- Never compute, round, average or convert anything. Positions, ranges, medians, gaps and `n_teams` come from `uv run em compare report --json` as they are. If a number is not in the output, say it is not available.
- Quote the positions, ranges and `n_teams` exactly. A range always comes with the number of teams behind it.
- Describe a gap as a fact plus context, never as a judgement of the team or its people.
- No per-person content. The comparison has none; do not add any, and do not mix in Project 5 signals.
- Nothing is written to Linear or Notion, and nothing is sent anywhere.

## Privacy rules

1. Team-level data only. Never name an engineer next to a comparison result.
2. The report holds no other team's identity; never try to work one out from ranges, repos or counts.
3. Keep temp files out of the code repo and the data repo and delete them when done.
