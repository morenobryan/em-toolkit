---
name: em-capture
description: Use to capture meetings that just ended - report 1:1s, manager 1:1s, retros and dailies - into Bryan's private Notion action items and notes, run by the two-hourly schedule or on demand, including re-capturing a meeting or pasting notes for one that had none.
---

# em-capture

Goal: turn the notes of finished meetings into validated action items and notes in Bryan's private Notion, and queue everything meant for other people as pending Drafts. Capture never sends anything, never creates a Linear ticket, and never writes to a shared page itself.

## Before you start

- Run `uv run em data pull`, then `uv run em ceremonies show --json`. Note the Notion ids, `person_parent_pages`, the notes source settings and the `capabilities` map. For every capability that is not `ok`, apply its fallback below and tell Bryan in the summary.
- If a needed Notion id is missing, stop and point Bryan to `em-ceremonies-setup`.
- Every date or time below comes from an `em` command. Never work out working days, cut-offs or "next working day" yourself.

## Capability fallbacks (design spec 7.12a)

- `notion_create_under_parent` not ok: write nothing to Notion; show the extracted result in the session for Bryan to place by hand.
- `notion_todo_blocks` not ok: two-way completion is dropped. Do not read to-do states (step 9). Capture still creates the `shared_page_update` drafts; em-approve will deliver them as a message to Bryan to paste into the shared page, not append them. Items are closed only when Bryan says so in a session.
- `granola_search` not ok: use Gemini notes in Drive or manual paste for that meeting type.
- `linear_create_issue` not ok: `linear_ticket` drafts carry the full ticket text for Bryan to create by hand.
- `slack_dm_as_user` and `gmail_send` not ok: these affect delivery of drafts, not capture. Capture still only writes pending Drafts rows; note in the summary that delivery will use Gmail drafts or copy-and-paste.
- `unknown` is treated like not ok.

## Steps

1. Get the fetch window: `uv run em ceremonies capture-window --now <current ISO time> --json` returns `fetch_since`. Fetch the Calendar events that ended since then and before now, save them to a temp JSON file, and run `uv run em meetings classify --events <file> --json` (add `--team <KEY>` if there are several teams). Only classified meetings are processed. Also add every meeting that has a Captured Meetings row with result `waiting`, even if it is older than the window, so nothing ages out silently.
2. Look each event id up in the Captured Meetings database. Skip any with result `ok`, unless Bryan asked to re-capture it. Skip any with result `asked` (a failed validation already recorded a question) until Bryan has answered it or asked to re-capture. Process `waiting` rows again.
3. Find the notes for each remaining meeting from the configured source (granola: search by time window and attendees or title; gemini: the "Notes by Gemini" document in Drive attached to the event or matching its title and date; manual: ask Bryan to paste them). Start only when the meeting ended at least `capture.first_try_minutes` minutes ago. If there are no notes, get the cut-off with `uv run em ceremonies notes-cutoff --ended <event end ISO> --json` (field `cutoff`). Before the cut-off, record or keep a Captured Meetings row with result `waiting` and leave the meeting for the next run. After the cut-off, set the row to `no notes`, so the brief asks Bryan to paste or skip. Never guess from the calendar alone. Notes Bryan pastes for a "no notes" meeting are a normal capture and replace that row.
4. Load the relevant open items from the Action Items database, and write them to a temp JSON file as an array of items (id, title, owner_kind, person_id, source_type, source_event, due, status, created, last_nudged). Include ONLY:
   - report 1:1: that person's open items, in both directions;
   - manager 1:1: the open items with the manager;
   - retro: the team's open retro items, if any;
   - daily: the open daily commitments of the team.
   Other people's items must not be in this file or in the extraction prompt. The same file is the `--items` input of step 6.
5. Extract from the notes into a CaptureResult JSON file: event_id, meeting_type, decisions, new_items (title, owner_kind, person_id, due, confidence, evidence), updates to the loaded items (item_id, status done/dropped/open, due, note, evidence), blockers (dailies only), observations (1:1s only), growth_mentions (report 1:1s only), and for retros a retro part (went_well, didnt, themes). Rules:
   - owner must be explicit or unambiguous, otherwise confidence is low;
   - due comes from the notes; otherwise report 1:1 items default to the next scheduled 1:1 with that person, and daily items to the next working day, taken from `uv run em ceremonies next-working-day --date <YYYY-MM-DD> --json` (field `date`);
   - a restated open item is an update to its id, never a new item;
   - dailies: only blockers and commitments with a named owner;
   - every evidence quote is at most 200 characters (shorten it; never paste more), and every other free-text field at most 300;
   - do not copy notes or transcripts into any field.
6. Run `uv run em ceremonies validate-capture --file <result.json> --items <open_items.json> --json`. On a non-zero exit the capture is invalid: write nothing for that meeting except a Captured Meetings row with result `asked`, carrying one question for Bryan (what was rejected and why, no notes content). Record the question once; because the row is `asked`, later runs do not re-extract that meeting until Bryan answers or asks for a re-capture. Never loosen the validator's limits. On success use the returned `result` (not your draft) and add each returned `questions` entry as a question for the brief; low-confidence items are never added as items.
7. Make the writes retry-safe. Before writing anything for an event, look for existing Action Items and Drafts whose `source_event` is this event id. Treat them as an earlier, interrupted capture and replace them (update in place or delete and recreate) instead of adding. Write questions once per event (check for the same question before adding).
8. Write the validated result, per meeting type:
   - report 1:1: new items and updates to Action Items (updates apply immediately); observations and decisions to Private Notes; Growth Plans "last discussed" for each growth mention; for the agreed actions, one pending Drafts row of kind `shared_page_update` per 1:1 (recipient: that report; text: the to-dos with their `[A<n>]` tags; related items: the item ids; the target page id and its parent id, which must equal that person's `person_parent_pages` entry). Never append to the shared page yourself;
   - manager 1:1: Action Items and Private Notes;
   - retro: a Retro Summaries page; one pending Drafts row of kind `linear_ticket` per action item (team's Linear team from the team config, label from `retro.label`, no cycle, priority, estimate or due date, description linking the retro summary, assignee mapped through the team identity map or "unassigned"). Never create the ticket;
   - daily: blockers to Private Notes for the next brief; commitments to Action Items with source daily.
   Every written row carries the event id as its source meeting.
9. If `notion_todo_blocks` is `ok`: for each report's shared page, first confirm the page's parent id is that person's configured `person_parent_pages` entry; never rely on a Person property. If it is not, skip the page and list it for Bryan. Then read the to-do states. For every ticked to-do, take the trailing `[A<n>]` tag and find the Action Item. Close it only if the item's `person_id` matches that page's person, or the item is Bryan-owned and comes from that person's 1:1. If the tag was edited away, match on the to-do text under the same rule. Anything else, or anything unmatched, is listed for Bryan and not closed.
10. Record or update one Captured Meetings row per event id: event id, meeting type, captured-at, notes source, result (`ok`, `waiting`, `no notes`, `asked`). Write `ok` last, so an interrupted run is retried.
11. Summarize: meetings captured, meetings waiting for notes, no-notes rows, rejected captures (asked), questions for Bryan, and any capability fallback in use. Report numbers only as `uv run em` returns them. If the config changed, run `uv run em data push -m "ceremonies: capture config"`; otherwise do not push.

## Rules

- Nothing is written for a meeting whose capture failed validation, apart from its `asked` row.
- When run non-interactively, record anything that needs Bryan as a question in Briefs and carry on.
- Never send Slack messages or email, never create Linear tickets, never write to shared pages: those are pending Drafts for `em-approve`.

## Privacy rules

1. Before writing to a shared 1:1 page, verify that the page's parent is that person's configured `person_parent_pages` entry (never rely on a Person property), and write only that person's agreed items. Capture queues those writes as `shared_page_update` drafts and does not make them.
2. Private Notes, observations and briefs are never written to shared pages, Slack (except Bryan's DM to himself) or email.
3. Notes or transcripts are never copied anywhere. Only extracted items and short evidence quotes (max 200 characters) are stored, in Bryan's private Notion.
4. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and delete them when done.
