---
name: em-person-packet
description: Use before calibration to prepare a report's private calibration packet - accepted evidence by theme, output per quarter, the peer-level range if enabled, and context - saved to Bryan's private Briefs database. Run on demand ("calibration packet for Sam for this half").
---

# em-person-packet

Goal: restate the facts of `uv run em person packet` as a private page for Bryan. The packet is for Bryan only. It is saved to the Briefs database and never to a shared page, Slack, email or a claude.ai page.

## Steps

1. Run `uv run em data pull`, then `uv run em ceremonies show --json` for the Briefs database id and the `capabilities` map. If the Briefs id is missing, stop and point Bryan to `em-ceremonies-setup`. If `notion_create_under_parent` is not `ok`, show the packet in the session instead of saving it.
2. Ask for the person and the date range (first and last day). Today's date is `uv run em ceremonies today --json` (field `date`); never work out dates yourself.
3. Run `uv run em person packet --person <ID> --from <YYYY-MM-DD> --to <YYYY-MM-DD> --json` (add `--team <KEY>` if the person is in several teams).
4. Write the page from that output only. It adds no claims: it restates entries only, and every line links its source.
   - **Evidence**, by theme (delivery, leadership, collaboration, growth): each accepted entry's date and title, linked to its `link`. A theme with none says "none".
   - **Output**, per quarter: the quarter, `unit`, `median_per_available_week`, `baseline_median` and `weeks`, quoted as returned, and when they are not 0, `ramp_weeks`, `unknown_weeks` and `stale_weeks` as the weeks left out (ramp-up, unknown availability, after the last Linear/GitHub sync). Also quote the top-level `data_as_of` (the date the data was last synced; it can be the text `never`, which you quote as "data never synced" and never turn into a date) and, when any `stale_weeks` is above 0, say that those weeks are not yet synced, so the output for them is unknown and not zero. A `null` value is "n/a".
   - **Peers**: if `status` is `disabled`, write its `reason` and nothing else. Otherwise label the comparison with its own dates (`window.from` to `window.to`), then quote each range's status and position as returned ("within", "above", "below", "not enough peers" with its `detail`), then `note` exactly as given when it is set, then the caveat. Never name or describe any peer, and never give a peer count other than as returned.
   - **Context**: time off days, ramp period and role changes, as returned.
5. Never add a summary, rating, recommendation, comparison between people, ratio, or wording such as "strong" or "weak". Never compute anything.
6. Create one page in the Briefs database: Date (today), Kind `calibration`, and the person and range in the title. If one exists for the same person and range, replace it. Return the page link.

## Rules

- A packet is for Bryan only: never write it to a shared page, Slack, email or a claude.ai page.
- Signals (stuck, waiting, slipping, suggested questions) are not part of a packet.
- Anything missing is "none"; do not invent content.

## Privacy rules

1. Signals, evidence and packets are for Bryan only. They go to his private Notion Briefs database or stay in the session, and never to a shared page, Slack, email or a claude.ai page.
2. Never rank people and never call anyone a low performer or disengaged. Quote what `uv run em` returns.
3. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and delete them when done.
