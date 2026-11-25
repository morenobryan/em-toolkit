---
name: em-brief
description: Use for Bryan's 07:00 weekday brief - fetch today's and tomorrow's meetings, prepare briefs, create tomorrow's 1:1 pages, draft agenda reminders and nudges, expire stale drafts, write the Briefs page and DM Bryan himself - run by the morning schedule or on demand ("run my morning brief").
---

# em-brief

Goal: one private Briefs page and one self-DM that tell Bryan what his day holds and what waits for his approval. The brief never sends anything to anyone but Bryan, and everything meant for other people becomes a pending Draft for `em-approve`.

## Before you start

- Run `uv run em data pull`, then `uv run em ceremonies show --json`. Note the Notion ids, `person_parent_pages`, `template_id`, the `nudges` settings (including `draft_expiry_working_days`) and the `capabilities` map. If a needed Notion id is missing, stop and point Bryan to `em-ceremonies-setup`.
- Today is `uv run em ceremonies today --json` (field `date`, the team-local date). Any timestamp from Notion or Calendar (for example a Draft's created time, which is UTC) is converted with `uv run em ceremonies local-date --at <ISO> --json` before it is used as a date. Tomorrow is `uv run em ceremonies next-working-day --date <today> --json` (field `date`). Never work out dates, working days or expiry yourself.
- Capability fallbacks (design spec 7.12a):
  - `notion_create_under_parent` not ok: create no pages; list the pages Bryan needs to create by hand in the brief and in the session summary.
  - `slack_dm_as_user` not ok: the self-DM falls back to a Gmail draft to Bryan's address (`bryan_email`), or, when `gmail_send` is also not ok, show the DM text at the end of the run for Bryan to copy.
  - `notion_todo_blocks` not ok: tomorrow's pages are still created, but agreed actions are never appended (they are delivered as text by `em-approve`).
  - `unknown` is treated like not ok.

## Steps

1. **Fetch and classify.** Fetch Bryan's Calendar events from the start of today to the end of tomorrow's local date. Save them to a temp JSON file as an array and run `uv run em meetings classify --events <file> --json` (add `--team <KEY>` if there are several teams). Split the result into today's meetings and tomorrow's meetings by local date.
2. **Prep today's meetings.** For every report 1:1, manager 1:1 and retro today, run the `em-prep` skill. Dailies get no brief. Collect each brief's link for the Briefs page.
3. **Create the next 1:1 pages.** For every report 1:1 today or tomorrow that has no page yet in the 1:1 Pages database (look up by Calendar event id and by person), create it:
   - Take the person's parent page from `person_parent_pages`. If the person has none, do not create a page; list "no parent page for <name>" for Bryan. Check the parent before writing: the page must be created under exactly that parent, and an existing page counts only if its parent id equals that entry (never rely on a Person property).
   - Create it from the template when `template_id` is configured, otherwise with the standard sections. Set Person, Date and Calendar event id, Status `upcoming`.
   - Fill **Development focus** automatically with that person's current Growth Plans topics for the current cycle. Leave **Your topics** and **Notes** empty. Leave **Agreed actions** empty: agreed actions reach the page only through approved `shared_page_update` drafts in `em-approve`.
   - Never put private notes, observations or briefs on the page. Capture (`em-capture`) does not create pages; this step does.
4. **Draft reminders and nudges.**
   - Agenda reminders: for each report 1:1 tomorrow, if no pending `agenda_reminder` Draft exists for that person and event, create one pending Draft of kind `agenda_reminder` (recipient: the report, channel per config, source meeting: the event id) asking the report to add topics to their page. Friendly, short, with the page link.
   - Nudges: load the open Action Items into a temp JSON file as an array (id, title, owner_kind, person_id, source_type, source_event, due, status, created, last_nudged) and run `uv run em nudges due --items <file> --today <YYYY-MM-DD> --json`. For every returned draft, write one pending Draft of kind `nudge`, merging that person's items into one friendly, short, specific message (item, where it was agreed, due date). Replace an existing pending nudge Draft for the same person and items instead of adding another, and keep its original created date, so expiry still works. Items returned for Bryan are not drafted: they go into the brief as "your overdue items", "manager-owned open items" or "listed for you".
   - Never send these. Draft rows only.
5. **Expire stale drafts.** For every pending Draft, run `uv run em ceremonies working-days-between --from <created date, converted with `uv run em ceremonies local-date --at <created time> --json`> --to <today> --json` (field `days`). If `days` is greater than `draft_expiry_working_days`, set its status to `expired`. Never delete drafts and never act on an expired one.
6. **Write the Briefs page** (Kind `morning`, Date today). Sections:
   - today's meetings, each linked to its prep brief;
   - blockers from yesterday's dailies (from Private Notes);
   - Bryan's overdue items: only those `nudges due` returns as `bryan_owned`;
   - manager-owned open items: list the Action Items with Owner = manager and Status = open, with no judgment; mark one "overdue" only where `nudges due` returns it as `manager_owned`;
   - meetings with no notes (Captured Meetings `no notes`) and low-confidence or rejected-capture questions (`asked`), each with the question for Bryan;
   - pages created today and any "no parent page" problems;
   - the pending approval count: the number of Drafts with status `pending` after step 5.
   If a Briefs page for today's date and kind `morning` exists, replace it instead of adding another.
7. **Self-DM.** Send Bryan a Slack DM to himself (the only outbound message of the run) with the Briefs page link and a 3-line summary of only counts: meetings today, items needing attention, meetings without notes, pending approvals. Put no names, item text, observations or brief content in the DM. Numbers only as listed on the Briefs page. When run on demand, tell him he can say "approvals" to start `em-approve`.
8. If the ceremonies config changed, run `uv run em data push -m "ceremonies: brief config"`; otherwise do not push.

## Rules

- The self-DM to Bryan is the only message this skill sends. Nothing is sent to anyone else: nudges and agenda reminders are only drafted.
- Agreed actions are never written to a shared page here. Development focus and the empty Your topics section are the only content written to a shared page, and only on newly created pages under the person's configured parent page.
- When run non-interactively, record anything that needs Bryan as a question on the Briefs page and carry on.
- Dailies, retros and manager 1:1s get no shared page.

## Privacy rules

1. Before writing to a shared 1:1 page, verify that its parent is that person's configured `person_parent_pages` entry (never rely on a Person property), and write only that person's own content.
2. Private Notes, observations and briefs are never written to shared pages, Slack (except Bryan's DM to himself) or email.
3. Notes or transcripts are never copied anywhere. Only extracted items and short evidence quotes (max 200 characters) are stored, in Bryan's private Notion.
4. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and delete them when done.
