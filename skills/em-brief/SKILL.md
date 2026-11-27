---
name: em-brief
description: Use for Bryan's 07:00 weekday brief - fetch today's and tomorrow's meetings, prepare briefs, create tomorrow's 1:1 pages with their agreed-actions draft, draft agenda reminders and nudges, expire stale drafts, write the Briefs page and DM Bryan himself - run by the morning schedule or on demand ("run my morning brief").
---

# em-brief

Goal: one private Briefs page and one self-DM that tell Bryan what his day holds and what waits for his approval. The brief never sends anything to anyone but Bryan, and everything meant for other people becomes a pending Draft for `em-approve`.

## Before you start

- Run `uv run em data pull`, then `uv run em ceremonies show --json`. Note the Notion ids, `person_parent_pages`, `person_one_on_one_dbs`, `template_id`, the `nudges` settings (including `draft_expiry_working_days`) and the `capabilities` map. If a needed Notion id is missing, stop and point Bryan to `em-ceremonies-setup`.
- Today is `uv run em ceremonies today --json` (field `date`, the team-local date). Any timestamp from Notion or Calendar (for example a Draft's created time, which is UTC) is converted with `uv run em ceremonies local-date --at <ISO> --json` before it is used as a date. Tomorrow is `uv run em ceremonies next-working-day --date <today> --json` (field `date`). The previous working day is `uv run em ceremonies previous-working-day --date <today> --json` (field `date`; on a Monday it is the Friday). Whether a time has passed is `uv run em ceremonies is-past --at <ISO> --json` (field `past`). Never work out dates, working days, ages or expiry yourself.
- Capability fallbacks (design spec 7.12a):
  - `notion_create_under_parent` not ok: create no pages; list the pages Bryan needs to create by hand in the brief and in the session summary.
  - `slack_dm_as_user` not ok: send no DM; put the 3-line summary and the Briefs page link at the end of the run output for Bryan to read. The brief never uses Gmail.
  - `notion_todo_blocks` not ok: tomorrow's pages are still created, but agreed actions are never appended (they are delivered as text by `em-approve`).
  - `unknown` is treated like not ok.

## Shared-page target and filter

- A report's 1:1 page is a row in that person's `person_one_on_one_dbs` database. It counts only if that database is the person's configured `person_one_on_one_dbs` entry and the database's parent is their `person_parent_pages` entry; never rely on a Person property.
- Only report-owned items (Owner `report`) whose Person is that report, and Bryan-owned items (Owner `bryan`) from that person's 1:1s (Source type `report_1on1`, Person that report), ever go on a report's page. Items owned by a `team_member`, `other` or the `manager` never do.

## Steps

1. **Fetch and classify.** Fetch Bryan's Calendar events from the start of today to the end of tomorrow's local date. Save them to a temp JSON file as an array and run `uv run em meetings classify --events <file> --json` (add `--team <KEY>` if there are several teams). Split the result into today's meetings and tomorrow's meetings by local date (`uv run em ceremonies local-date --at <start> --json`).
2. **Prep today's meetings.** For every report 1:1, manager 1:1 and retro today, run the `em-prep` skill. Dailies get no brief. Collect each brief's link for the Briefs page.
3. **Create the next 1:1 pages.** For every report 1:1 today or tomorrow:
   - Take the person's database from `person_one_on_one_dbs` and their parent page from `person_parent_pages`. If either is missing, or the database's parent is not that parent page, create nothing and list "no 1:1 database for <name>" for Bryan.
   - Look in that database for a row whose Calendar event id is this event id. If one exists, do not create another (never create a duplicate row); go to the next meeting.
   - Otherwise create the row in that database, from the template when `template_id` is configured, otherwise with the standard sections (Agreed actions, Development focus, Your topics, Notes). Set Person, Date, Calendar event id and Status `upcoming`.
   - Fill **Development focus** automatically with that person's current Growth Plans topics for the current cycle. Leave **Your topics**, **Notes** and **Agreed actions** empty: agreed actions reach the page only through approved `shared_page_update` drafts in `em-approve`.
   - Then queue the agreed actions for that new page. If a pending `shared_page_update` Draft for that person has an unset target (empty Target page id), set its Target page id to the new row and its Target database id to the person's `person_one_on_one_dbs` entry. Then write ONE pending Draft of kind `shared_page_update` for the new page (recipient: that report; channel `notion`; Target page id: the new row; Target database id: the person's database; Source meeting left empty, because its items come from several meetings and so `em-capture` never replaces it) listing that person's open Action Items allowed by the filter above, in both directions, each to-do ending with its `[A<n>]` tag; leave out items already in the draft whose target was just set. Related items: those ids. If no item qualifies, write no draft.
   - Never put private notes, observations or briefs on the page. Capture (`em-capture`) does not create pages; this step does.
4. **Expire stale drafts and age the rest.** `nudge`, `agenda_reminder` and `stakeholder_update` Drafts expire: the first two after `draft_expiry_working_days`, a `stakeholder_update` after its own limit, `update.draft_expiry_working_days` from `uv run em plan show-config --json`. A stakeholder update is never refreshed here. For every pending Draft, run `uv run em ceremonies working-days-between --from <created date, converted with `uv run em ceremonies local-date --at <created time> --json`> --to <today> --json` (field `days`). For a `nudge` or `agenda_reminder`, if `days` is greater than `draft_expiry_working_days`, set its status to `expired`; for a `stakeholder_update`, do the same with `update.draft_expiry_working_days`. `linear_ticket` and `shared_page_update` Drafts never expire: they stay `pending`, and the brief shows each one's age as that `days` value, in working days. Never delete drafts and never act on an expired one. Expiry runs before drafting, so step 5 never refreshes a draft that is about to expire.
5. **Draft reminders and nudges.**
   - Agenda reminders: for each report 1:1 tomorrow, draft one only if no `agenda_reminder` Draft that is not `expired` (pending, approved, sent or skipped) exists for that 1:1 event. If the report has no contact for their channel in the team config (no Slack id for slack, no email for email), draft nothing and list it for Bryan with the note `no_contact`. Otherwise create one pending Draft of kind `agenda_reminder` (recipient: the report, channel per config, Source meeting: the event id) asking the report to add topics to their page. Friendly, short, with the page link.
   - Nudges: load the open Action Items into a temp JSON file as an array (id, title, owner_kind, person_id, source_type, source_event, due, status, created, last_nudged) and run `uv run em nudges due --items <file> --today <YYYY-MM-DD> --json`. From each returned draft, leave out every item already in an `approved` nudge Draft (it waits for Bryan's confirmation in `em-approve`); if no item remains, draft nothing for that person. Keep at most one pending nudge Draft per person: if one exists for that person, replace its text and Related items with the remaining items and keep its original created date, so expiry still works; otherwise create one pending Draft of kind `nudge`. The message merges that person's items into one friendly, short, specific text (item, where it was agreed, due date). Items returned for Bryan are not drafted: they go into the brief as "your overdue items", "manager-owned open items" or "listed for you".
   - Never send these. Draft rows only.
6. **Resolve late notes.** For every Captured Meetings row with result `waiting`, run `uv run em ceremonies notes-cutoff --ended <event end ISO> --json` and `uv run em ceremonies is-past --at <cutoff> --json`. If `past` is true, set its result to `no notes`, so it is listed today rather than one brief later.
7. **Write the Briefs page** (Kind `morning`, Date today). Sections:
   - today's meetings, each linked to its prep brief;
   - blockers from the previous working day's dailies (Private Notes of dailies dated the `previous-working-day` date);
   - Bryan's overdue items: only those `nudges due` returns as `bryan_owned`;
   - manager-owned open items: list the Action Items with Owner = manager and Status = open, with no judgment; mark one "overdue" only where `nudges due` returns it as `manager_owned`;
   - meetings with no notes (Captured Meetings with result `no notes`; rows with result `skipped` are never listed) and open questions (rows with Questions open ticked, each question with its number from the Questions list), each meeting with its title and date;
   - pages created today, agenda reminders listed as `no_contact`, and any "no 1:1 database" problems;
   - `linear_ticket` and `shared_page_update` Drafts still pending, each with its age in working days from step 4;
   - Projects: run `uv run em plan flags --json` (add `--team <KEY>` when several teams are configured) and, for every project with a flag, one line with the project name, its status and the flag text exactly as given. Say nothing about projects when there are no flags (no line, no "all clear"), and when no project is tracked or the command fails. Names of people never appear;
   - the pending approval count: the number of Drafts with status `pending` after steps 4 and 5;
   - the waiting-for-confirmation count: the number of Drafts with status `approved` (handed over to Bryan as a Gmail draft, copy-and-paste text or a manual step, not yet confirmed).
   If a Briefs page for today's date and kind `morning` exists, replace it instead of adding another.
8. **Self-DM.** Send Bryan a Slack DM to himself (the only outbound message of the run) with the Briefs page link and a 3-line summary of only counts: meetings today, items needing attention, meetings without notes and open questions, pending approvals and drafts waiting for confirmation. Put no names, item text, observations or brief content in the DM. Numbers only as listed on the Briefs page. When run on demand, tell him he can say "approvals" to start `em-approve`.
9. If the ceremonies config changed, run `uv run em data push -m "ceremonies: brief config"`; otherwise do not push.

## Rules

- The self-DM to Bryan is the only message this skill sends. Nothing is sent to anyone else: nudges and agenda reminders are only drafted.
- Agreed actions are never written to a shared page here: they are queued as `shared_page_update` drafts. Development focus and the empty sections are the only content written to a shared page, and only on newly created rows of the person's configured 1:1 database.
- When run non-interactively, record anything that needs Bryan as a question on the Briefs page and carry on.
- Dailies, retros and manager 1:1s get no shared page.

## Privacy rules

1. Before writing to a shared 1:1 page, verify that it is a row of that person's configured `person_one_on_one_dbs` database and that this database's parent is that person's configured `person_parent_pages` entry (never rely on a Person property), and write only that person's own content.
2. Private Notes, observations and briefs are never written to shared pages, Slack (except Bryan's DM to himself) or email.
3. Notes or transcripts are never copied anywhere. Only extracted items and short evidence quotes (max 200 characters) are stored, in Bryan's private Notion.
4. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and delete them when done.
