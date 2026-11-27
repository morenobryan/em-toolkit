---
name: em-ceremonies-setup
description: Use for first-run or re-run setup of the 1:1, retro and daily ceremony tooling - running the connector capability spike, creating the private Notion structure, the per-report parent pages and their inline 1:1 databases, and writing their ids into the data repo config.
---

# em-ceremonies-setup

Goal: find out which connector capabilities actually work, create the Notion structure the ceremony skills write to, and record every id in `<data>/config/ceremonies.yaml`. Every config write goes through `uv run em ceremonies ...` and lands in the data repo only; never edit the code repo's `config/ceremonies.example.yaml`.

## Steps

1. Run `uv run em data pull`. Confirm the team config exists in the data repo (`data/config/teams/<key>.yaml`) by running `uv run em config status --json`. If it does not, stop and run the `em-setup` skill first.
2. Replace every synthetic seed value, one at a time, confirming each with Bryan. The first write seeds the data-repo file from the synthetic example, so none of these may be skipped:
   - `uv run em ceremonies set team <team key>`: the key from the team config;
   - `uv run em ceremonies set bryan_email <email>`;
   - `uv run em ceremonies set timezone <tz>`: read it from the team config, show it, and record it explicitly;
   - `uv run em ceremonies set manager_email <email>`, or, if Bryan has no manager 1:1, `uv run em ceremonies set manager_email --unset`. Exactly one of the two must happen;
   - the notes source: ask which tool holds meeting notes (granola, gemini or manual), then `uv run em ceremonies set notes.default <source>`. Ask about exceptions per meeting type (`uv run em ceremonies set notes.by_type.<type> <source>`) and per person (`uv run em ceremonies set notes.by_person.<person-id> <source>`); remove one with `--unset`.
3. Run the capability spike (before creating anything else). For each key below, follow its test in `docs/ceremonies-capabilities.md` using only a harmless action aimed at Bryan himself: a test page under his own private parent, a Slack DM to himself, a Gmail draft to himself, a search of his own meetings. Never send to, share with or create anything visible to anyone else. The Notion tests need a private parent: ask Bryan for one (or a page he creates for this) and use it. Record each outcome, `ok` only if the whole test passed, `missing` if the connector cannot do it, `unknown` if it could not be tested:
   - `uv run em ceremonies set-capability notion_create_under_parent <ok|missing|unknown>`
   - `uv run em ceremonies set-capability notion_todo_blocks <ok|missing|unknown>`
   - `uv run em ceremonies set-capability slack_dm_as_user <ok|missing|unknown>`
   - `uv run em ceremonies set-capability gmail_send <ok|missing|unknown>`
   - `uv run em ceremonies set-capability granola_search <ok|missing|unknown>`
   - `uv run em ceremonies set-capability linear_create_issue <ok|missing|unknown>`
   - `uv run em ceremonies set-capability slack_post_channel <ok|missing|unknown>`
   - `uv run em ceremonies set-capability notion_write_page <ok|missing|unknown>`

   Special cases:
   - `notion_create_under_parent` tests exactly the shape the 1:1 pages use: create an inline database inside Bryan's own private test page, add one row to it, and read the row back. `ok` only if the row's parent is that database and the database's parent is the test page.
   - `slack_dm_as_user` and `gmail_send` can only be proven by messaging Bryan himself, so `ok` is provisional: say so to Bryan, and the first approved delivery to someone else confirms it.
   - `slack_post_channel` and `notion_write_page` are used by the weekly stakeholder update (`em-plan-setup`). Test them only against a private channel or page of Bryan's own, with the harmless test text in `docs/ceremonies-capabilities.md`, never the real update channel or page. Fallbacks: show the update text for Bryan to copy, or write a Notion page under Bryan's own workspace instead.
   - `granola_search` tested from this interactive session does not prove it works from a cloud run. Leave it `unknown` unless it already failed (`missing`); the capture schedule confirms it from a cloud run.
   - `linear_create_issue` creates a real issue that is visible to the team and may notify people. Run this test only after Bryan gives explicit approval in this session, after telling him exactly that. Use the title "em-toolkit capability test, please ignore", no `retro` label, and delete or cancel the issue immediately afterwards. If Bryan declines, record `unknown`.
4. Create the Notion structure through the Notion connector, all inside a page tree private to Bryan (only if `notion_create_under_parent` is `ok`; otherwise stop and tell Bryan). Use exactly these property names; the other ceremony skills rely on them:
   - **1:1 Pages** (a private container page, not a database): the per-report parent pages of step 6 go inside it.
   - **Private Notes**: Meeting type, Person, Date, Event id, Notes source link.
   - **Action Items**: ID (a Notion Unique ID property with prefix `A`, so Notion shows ids like `A-12`; `em` reads `A-12` and `A12` alike and writes tags as `[A12]`), Title, Owner (bryan / report / manager / team_member / other), Person, Source type (report_1on1 / manager_1on1 / retro / daily), Source meeting (event id), Due, Status (open / done / dropped), Created, Last nudged, Confidence, Evidence (max 200 characters). Ids are only ever assigned by Notion, never written by a skill.
   - **Growth Plans**: Person, Cycle, Topic, Agreed on, Last discussed.
   - **Retro Summaries**: Date, Themes (multi-select), Ticket links, Source meeting (event id).
   - **Drafts**: Kind with exactly five options (nudge, agenda_reminder, linear_ticket, shared_page_update, stakeholder_update; shown in Notion as "stakeholder update"), Recipient, Channel (slack / email / linear / notion / Slack channel / Notion page; the last two are for `stakeholder_update`), Text, Related items (action item ids), Status (pending / approved / sent / skipped / expired), Created, Source meeting (event id), Target page id and Target database id (for `shared_page_update`: the 1:1 row and its person's 1:1 database; empty means the target is unset).
   - **Captured Meetings**: Event id, Type, Captured at, Notes source, Result with exactly five options (ok, no notes, asked, waiting, skipped), Questions (a text property holding a numbered list, one open question per line), Questions open (a checkbox, ticked while any question is open).
   - **Briefs**: Date, Kind, Meeting event id.
   If Bryan names an existing Notion template for 1:1 pages, record it too. Delete the spike test pages when the connector allows it.
5. Record the ids: `uv run em ceremonies set-notion KEY ID` for each of `action_items`, `private_notes`, `one_on_one_pages` (the 1:1 Pages container page), `growth_plans`, `retro_summaries`, `drafts`, `captured_meetings`, `briefs` (and `template_id` if given).
6. For each report in the team config:
   - create one parent page titled "1:1 — <name>" inside the 1:1 Pages container, and record it with `uv run em ceremonies set-parent <person-id> <page-id>`;
   - inside that parent page, create one inline database titled "1:1 Pages" with the properties Person, Date, Calendar event id and Status (upcoming / held / captured), and record it with `uv run em ceremonies set-one-on-one-db <person-id> <database-id>`.
   Every 1:1 with that report becomes a row in that person's database and inherits the parent page's sharing. A row counts as that person's shared page only if its database is that person's `person_one_on_one_dbs` entry and that database's parent is their `person_parent_pages` entry; every later write is checked against both. Do not create any rows yet.
7. Ask Bryan to share each parent page with that report, once, by hand (the connector cannot change sharing). List the pages by title. Wait for Bryan to say it is done, or note that it is pending.
8. Check that no synthetic value remains: run `uv run em ceremonies check`. It fails on any `@example.com` value or the team `exa` in a data-repo config file. If it fails, fix each reported value with `uv run em ceremonies set ...` and run it again. Do not continue until it passes.
9. Tell Bryan the result per capability key and what each non-`ok` key means in practice (the fallbacks in `docs/ceremonies-capabilities.md`). If `granola_search` is `missing` and the notes source is granola, offer to switch it with `uv run em ceremonies set notes.default gemini` (or `manual`). Show the final config with `uv run em ceremonies show --json`, then run `uv run em data push -m "ceremonies: setup"`.

## Rules

- One item at a time; never record a value Bryan has not confirmed, and never guess an id.
- Re-running is safe: set commands overwrite, and existing databases, parent pages and 1:1 databases are reused if their ids are already in the config (check `uv run em ceremonies show --json` first).
- Report numbers only as `uv run em` returns them.

## Privacy rules

1. Before writing to a shared 1:1 page, verify that it is a row of that person's configured `person_one_on_one_dbs` database and that this database's parent is that person's configured `person_parent_pages` entry (never rely on a Person property), and write only that person's agreed items. Setup creates only the empty parent pages and their empty 1:1 databases, and writes to no shared page.
2. Private Notes, observations and briefs are never written to shared pages, Slack (except Bryan's DM to himself) or email.
3. Notes or transcripts are never copied anywhere. Only extracted items and short evidence quotes (max 200 characters) are stored, in Bryan's private Notion.
4. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Ceremony config is written only to the data repo.
