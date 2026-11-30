---
name: em-capture
description: Use to capture meetings that just ended - report 1:1s, manager 1:1s, retros and dailies - into Bryan's private Notion action items and notes, run by the two-hourly schedule or on demand, including re-capturing a meeting or pasting notes for one that had none.
---

# em-capture

Goal: turn the notes of finished meetings into validated action items and notes in Bryan's private Notion, and queue everything meant for other people as pending Drafts. Capture never sends anything, never creates a Linear ticket, and never writes to a shared page itself.

## Before you start

- Run `uv run em data pull`, then `uv run em ceremonies show --json`. Note the Notion ids, `person_parent_pages`, `person_one_on_one_dbs`, the notes source settings and the `capabilities` map. For every capability that is not `ok`, apply its fallback below and tell Bryan in the summary.
- If a needed Notion id is missing, stop and point Bryan to `em-ceremonies-setup`.
- Every date or time below comes from an `em` command. Never work out working days, cut-offs, "next working day" or whether a time has passed yourself: "has this time passed" is always `uv run em ceremonies is-past --at <ISO> --json` (field `past`).

## Capability fallbacks (design spec 7.12a)

- `notion_create_under_parent` not ok: write nothing to Notion; show the extracted result in the session for Bryan to place by hand.
- `notion_todo_blocks` not ok: two-way completion is dropped. Do not read to-do states (step 9). Capture still creates the `shared_page_update` drafts; em-approve will deliver them as a message to Bryan to paste into the shared page, not append them. Items are closed only when Bryan says so in a session.
- `granola_search` not ok: use Gemini notes in Drive or manual paste for that meeting type.
- `linear_create_issue` not ok: `linear_ticket` drafts carry the full ticket text for Bryan to create by hand.
- `slack_dm_as_user` and `gmail_send` not ok: these affect delivery of drafts, not capture. Capture still only writes pending Drafts rows; note in the summary that delivery will use Gmail drafts or copy-and-paste.
- `unknown` is treated like not ok.

## Shared-page target and filter (used in step 8)

- A report's shared page for a meeting is the row in that person's `person_one_on_one_dbs` database whose Calendar event id is the meeting's event id. It counts only if its database is that person's `person_one_on_one_dbs` entry and that database's parent is that person's `person_parent_pages` entry; never rely on a Person property.
- Only two kinds of item ever go on a report's page: report-owned items (Owner `report`) whose Person is that report, and Bryan-owned items (Owner `bryan`) from that person's 1:1s (Source type `report_1on1`, Person that report). Items owned by a `team_member`, `other` or the `manager` never go on a report's page.

## Steps

1. Get the fetch window: `uv run em ceremonies capture-window --now <current ISO time> --json` returns `fetch_since`. Fetch the Calendar events that ended since then and before now, save them to a temp JSON file, and run `uv run em meetings classify --events <file> --json` (add `--team <KEY>` if there are several teams). Only classified meetings are processed. Also add every meeting that has a Captured Meetings row with result `waiting`, even if it is older than the window, so nothing ages out silently.
2. Look each event id up in the Captured Meetings database. Skip any with result `ok` or `skipped`, unless Bryan asked to re-capture it or pasted notes for it. Skip any with result `asked` (a failed validation already recorded a question) until Bryan pastes notes or asks to re-capture. Skip `no notes` rows unless Bryan pasted notes for them. Process `waiting` rows again.
3. Find the notes for each remaining meeting. First run `uv run em ceremonies notes-cutoff --ended <event end ISO> --json`: it returns `first_try_at` (the end plus `capture.first_try_minutes`) and `cutoff` (07:00 on the next working day). If `uv run em ceremonies is-past --at <first_try_at> --json` returns `"past": false`, leave the meeting for the next run and write nothing. Otherwise look in the configured source (granola: search by time window and attendees or title; gemini: the "Notes by Gemini" document in Drive attached to the event or matching its title and date; manual: ask Bryan to paste them). If there are no notes: when `uv run em ceremonies is-past --at <cutoff> --json` returns `"past": false`, record or keep a Captured Meetings row with result `waiting` and leave the meeting for the next run; when it returns `"past": true`, set the row to `no notes`, so the brief asks Bryan to paste or skip. Never guess from the calendar alone. Notes Bryan pastes for a `no notes` or `asked` meeting (or handed over by `em-approve` with "paste N") are a normal capture of that event and replace that row's result.
4. Load the relevant open items from the Action Items database, and write them to a temp JSON file as an array of items (id, title, owner_kind, person_id, source_type, source_event, due, status, created, last_nudged). The id is the Action Items ID property as Notion shows it (`A-12` or `A12`). Include ONLY:
   - report 1:1: that person's open items, in both directions;
   - manager 1:1: the open items with the manager;
   - retro: the team's open retro items, if any;
   - daily: the open daily commitments of the team.
   On a re-capture, or a retry after an interrupted run, also include every open item whose Source meeting is this event id, so restated items become updates instead of new rows. Other people's items must not be in this file or in the extraction prompt. The same file is the `--items` input of step 6.
5. Extract from the notes into a CaptureResult JSON file: event_id, meeting_type, decisions, new_items (title, owner_kind, person_id, due, confidence, evidence), updates to the loaded items (item_id, status done/dropped/open, due, note, evidence), blockers (dailies only), observations (1:1s only), growth_mentions (report 1:1s only), impact (report 1:1s and retros only), and for retros a retro part (went_well, didnt, themes). Rules:
   - owner must be explicit or unambiguous, otherwise confidence is low;
   - in a report 1:1, a Bryan-owned item carries that report as person_id ("Bryan's to them");
   - due comes from the notes; otherwise report 1:1 items default to the next scheduled 1:1 with that person, and daily items to the next working day, taken from `uv run em ceremonies next-working-day --date <YYYY-MM-DD> --json` (field `date`);
   - a restated open item is an update to its id, never a new item; at most one update per item id (the validator rejects more);
   - new items carry no id: Notion assigns it;
   - dailies: only blockers and commitments with a named owner;
   - impact: work of a team member that shows delivery, leadership, collaboration or growth, as `person_id`, `theme` (delivery, leadership, collaboration or growth), `title` (one line, at most 120 characters) and `evidence` (a short quote, never empty); only what the notes actually say, never inferred;
   - every evidence quote is at most 200 characters (shorten it; never paste more), and every other free-text field at most 300;
   - do not copy notes or transcripts into any field.
6. Run `uv run em ceremonies validate-capture --file <result.json> --items <open_items.json> --json`. On a non-zero exit the capture is invalid: write nothing for that meeting except its Captured Meetings row with result `asked`, Questions set to one numbered line (what was rejected and why, no notes content) and Questions open ticked. Because the row is `asked`, later runs do not re-extract that meeting until Bryan pastes notes or asks for a re-capture. Never loosen the validator's limits. On success use the returned `result` (not your draft). Each entry of `low_confidence` is one question: its `question` text plus its `item` (title, owner_kind, person_id, due, evidence); low-confidence items are never added as items.
7. Make the writes retry-safe and re-capture-safe. Before writing anything for an event, look for existing Action Items and Drafts whose Source meeting is this event id:
   - Action Items are updated in place, never deleted and recreated, so their ids and `[A<n>]` tags stay valid. A restated item is already an update from step 6. Earlier items of this event that the new capture does not mention are left as they are.
   - Drafts: replace only `pending` Drafts of this event. Drafts that are `approved`, `sent`, `skipped` or `expired` are never recreated: leave out the items or tickets they already cover.
8. Write the validated result, per meeting type. After creating each new Action Items row, read its ID back from Notion and use only that id (in tags, Related items and the summary); never invent or predict an id.
   - report 1:1: new items and updates to Action Items (updates apply immediately); observations and decisions to Private Notes; Growth Plans "last discussed" for each growth mention; for the agreed actions, one pending Drafts row of kind `shared_page_update` per 1:1 (recipient: that report; channel `notion`; text: the to-dos, each ending with its `[A<n>]` tag; Related items: the item ids; only items allowed by the filter above). Its target is the held meeting's row (see above), looked up by Calendar event id: set Target page id to that row and Target database id to that person's `person_one_on_one_dbs` entry. If no such row exists, leave both empty: the target is unset, `em-brief` sets it when it creates the next page, and `em-approve` refuses it until then. Never append to the shared page yourself;
   - impact (report 1:1s and retros): write each item's `evidence` quote into Bryan's Private Notes, next to the observations, and set its `private_note_link` to that note's link. Then write a JSON file of `{person, date, theme, title, link, source_ref}` per item, where `date` is the meeting's local date, `link` is the private note link and `source_ref` is the event id; it gets never the quote. Each item needs its own `title` (an entry's id comes from the person, `source_ref`, `theme` and `title`, so several items from one meeting stay separate); two rows with the same person, `source_ref` and `title` make the import fail. Run `uv run em person evidence import --source manual --file <that file>`; the entries land as suggestions for `em-person-evidence`. Then run `uv run em data push -m "capture: impact <event id>"`. Delete the file when done. If the import exits non-zero, nothing is recorded and the reason goes to Bryan as a question;
   - manager 1:1: Action Items and Private Notes;
   - retro: a Retro Summaries page; one pending Drafts row of kind `linear_ticket` per action item (team's Linear team from the team config, label from `retro.label`, no cycle, priority, estimate or due date, description linking the retro summary, assignee mapped through the team identity map or "unassigned"). Never create the ticket;
   - retro health check: when the retro notes or board contain a team health check, add one `health_check` entry per rated topic to the CaptureResult (topic, rating green/yellow/red, trend up/flat/down, evidence as a short quote). Use only the topics from `uv run em dashboard show-config --json` (`health.health_check_topics`), spelled as configured. Never infer a rating from tone: a topic the team did not rate is not recorded. After the validation in step 6 succeeds, get the retro's local date from `uv run em ceremonies local-date --at <retro start ISO> --json` and run `uv run em dashboard health-check --file <result.json> --rated-on <that date>`; if it exits non-zero, nothing is recorded and the reason goes to Bryan as a question. When it succeeds, run `uv run em data push -m "capture: health check <event id>"` straight away, so the rows reach the data repo. Health-check ratings are team-level and never go on a shared 1:1 page;
   - daily: blockers to Private Notes for the next brief; commitments to Action Items with source daily.
   Every written row carries the event id as its Source meeting.
9. If `notion_todo_blocks` is `ok`: for each report, read the recent rows of that person's `person_one_on_one_dbs` database, first confirming that database's parent is that person's configured `person_parent_pages` entry; never rely on a Person property. If it is not, skip that person and list them for Bryan. Then read the to-do states. For every ticked to-do, take the trailing tag (`[A12]` or `[A-12]`) and find the Action Item. Close it only if the item is allowed on that person's page by the filter above. If the tag was edited away, match on the to-do text under the same rule. Anything else, or anything unmatched, is listed for Bryan and not closed.
10. Record or update one Captured Meetings row per event id: Event id, Type, Captured at, Notes source, Result (`ok`, `waiting`, `no notes`, `asked`). For an `ok` capture with `low_confidence` entries, write them to the row's Questions as a numbered list (each line: the question, then the item's owner, person, due and evidence quote) and tick Questions open; with none, leave Questions empty and Questions open unticked. On a re-capture, replace the row's Questions instead of adding to them. Write `ok` last, so an interrupted run is retried.
11. Summarize: meetings captured, meetings waiting for notes, no-notes rows, rejected captures (asked), open questions for Bryan, and any capability fallback in use. Report numbers only as `uv run em` returns them. If the config changed, run `uv run em data push -m "ceremonies: capture config"`. Health-check rows were already pushed in step 8; otherwise do not push.

## Entering a health check directly

Bryan can also give the team's health-check ratings in a session instead of through retro notes. Take each topic from `uv run em dashboard show-config --json` (`health.health_check_topics`), with its rating, trend and a short evidence quote from Bryan (at most 200 characters). Never infer a rating Bryan did not state. Ask which retro it belongs to, put its event id and meeting type `retro` in a CaptureResult file with only the `health_check` entries, get the local date from `uv run em ceremonies local-date --at <retro start ISO> --json`, and run `uv run em dashboard health-check --file <result.json> --rated-on <that date>`, which validates it before writing. A non-zero exit records nothing. When it succeeds, run `uv run em data push -m "capture: health check <event id>"` straight away, so the rows reach the data repo.

## Rules

- Nothing is written for a meeting whose capture failed validation, apart from its `asked` row and its question.
- When run non-interactively, record anything that needs Bryan as a question on the meeting's Captured Meetings row and carry on.
- Never send Slack messages or email, never create Linear tickets, never write to shared pages: those are pending Drafts for `em-approve`.

## Privacy rules

1. Before writing to a shared 1:1 page, verify that it is a row of that person's configured `person_one_on_one_dbs` database and that this database's parent is that person's configured `person_parent_pages` entry (never rely on a Person property), and write only that person's agreed items. Capture queues those writes as `shared_page_update` drafts and does not make them.
2. Private Notes, observations and briefs are never written to shared pages, Slack (except Bryan's DM to himself) or email.
3. Notes or transcripts are never copied anywhere. Only extracted items and short evidence quotes (max 200 characters) are stored, in Bryan's private Notion.
4. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and delete them when done.
