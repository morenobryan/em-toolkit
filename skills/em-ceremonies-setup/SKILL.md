---
name: em-ceremonies-setup
description: Use for first-run or re-run setup of the 1:1, retro and daily ceremony tooling - running the connector capability spike, creating the private Notion structure and per-report parent pages, and writing their ids into the data repo config.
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
3. Run the capability spike (before creating anything else). For each key below, follow its test in `docs/ceremonies-capabilities.md` using only a harmless action aimed at Bryan himself: a test page under his own private parent, a Slack DM to himself, a Gmail draft to himself, a search of his own meetings. Never send to, share with or create anything visible to anyone else. The Notion test pages need a private parent: ask Bryan for one (or a page he creates for this) and use it. Record each outcome, `ok` only if the whole test passed, `missing` if the connector cannot do it, `unknown` if it could not be tested:
   - `uv run em ceremonies set-capability notion_create_under_parent <ok|missing|unknown>`
   - `uv run em ceremonies set-capability notion_todo_blocks <ok|missing|unknown>`
   - `uv run em ceremonies set-capability slack_dm_as_user <ok|missing|unknown>`
   - `uv run em ceremonies set-capability gmail_send <ok|missing|unknown>`
   - `uv run em ceremonies set-capability granola_search <ok|missing|unknown>`
   - `uv run em ceremonies set-capability linear_create_issue <ok|missing|unknown>`

   Special cases:
   - `slack_dm_as_user` and `gmail_send` can only be proven by messaging Bryan himself, so `ok` is provisional: say so to Bryan, and the first approved delivery to someone else confirms it.
   - `granola_search` tested from this interactive session does not prove it works from a cloud run. Leave it `unknown` unless it already failed (`missing`); the capture schedule confirms it from a cloud run.
   - `linear_create_issue` creates a real issue that is visible to the team and may notify people. Run this test only after Bryan gives explicit approval in this session, after telling him exactly that. Use the title "em-toolkit capability test, please ignore", no `retro` label, and delete or cancel the issue immediately afterwards. If Bryan declines, record `unknown`.
4. Create the Notion structure through the Notion connector, all inside a page tree private to Bryan (only if `notion_create_under_parent` is `ok`; otherwise stop and tell Bryan): the eight databases (1:1 Pages, Private Notes, Action Items, Growth Plans, Retro Summaries, Drafts, Captured Meetings, Briefs) with the properties in the design spec section 7.1. The Drafts Kind property has exactly four options: nudge, agenda_reminder, linear_ticket, shared_page_update. Drafts also carry Source meeting (event id), the target page id and the target page's parent id. Action Items has Evidence (max 200 characters) and Source meeting (event id). Captured Meetings has a Question property (the one question recorded for an `asked` row), and its Result has the options ok, no notes, asked, plus waiting. If Bryan names an existing Notion template for 1:1 pages, record it too. Delete the spike test pages when the connector allows it.
5. Record the ids: `uv run em ceremonies set-notion KEY ID` for each of `action_items`, `private_notes`, `one_on_one_pages`, `growth_plans`, `retro_summaries`, `drafts`, `captured_meetings`, `briefs` (and `template_id` if given).
6. For each report in the team config, create one parent page titled "1:1 — <name>" inside the 1:1 Pages area, then record it with `uv run em ceremonies set-parent <person-id> <page-id>`. This `person_parent_pages` entry is what every later write to a shared page is checked against. Do not create 1:1 pages for anyone yet.
7. Ask Bryan to share each parent page with that report, once, by hand (the connector cannot change sharing). List the pages by title. Wait for Bryan to say it is done, or note that it is pending.
8. Check that no synthetic value remains: run `uv run em ceremonies check`. It fails on any `@example.com` value or the team `exa` in a data-repo config file. If it fails, fix each reported value with `uv run em ceremonies set ...` and run it again. Do not continue until it passes.
9. Tell Bryan the result per capability key and what each non-`ok` key means in practice (the fallbacks in `docs/ceremonies-capabilities.md`). If `granola_search` is `missing` and the notes source is granola, offer to switch it with `uv run em ceremonies set notes.default gemini` (or `manual`). Show the final config with `uv run em ceremonies show --json`, then run `uv run em data push -m "ceremonies: setup"`.

## Rules

- One item at a time; never record a value Bryan has not confirmed, and never guess an id.
- Re-running is safe: set commands overwrite, and existing databases are reused if their ids are already in the config (check `uv run em ceremonies show --json` first).
- Report numbers only as `uv run em` returns them.

## Privacy rules

1. Before writing to a shared 1:1 page, verify that the page's parent is that person's configured `person_parent_pages` entry (never rely on a Person property), and write only that person's agreed items. Setup creates only the empty parent pages and writes to no shared page.
2. Private Notes, observations and briefs are never written to shared pages, Slack (except Bryan's DM to himself) or email.
3. Notes or transcripts are never copied anywhere. Only extracted items and short evidence quotes (max 200 characters) are stored, in Bryan's private Notion.
4. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Ceremony config is written only to the data repo.
