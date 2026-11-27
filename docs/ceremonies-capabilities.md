# Ceremonies connector capabilities

Connector capabilities are unverified until `em-ceremonies-setup` runs the capability spike. Each result is recorded with `uv run em ceremonies set-capability KEY ok|missing|unknown` into `<data>/config/ceremonies.yaml`. Skills read the flags with `uv run em ceremonies show --json` and use the fallback below for any key that is not `ok`.

Every test action is harmless and self-directed: nothing is ever sent to, shared with, or created in the view of anyone but Bryan. Delete test artefacts afterwards where the connector allows it, and tell Bryan about any that remain.

| Key | Test procedure | Fallback if not `ok` (spec 7.12a) |
|---|---|---|
| `notion_create_under_parent` | The exact shape the 1:1 pages use: inside Bryan's own private test page (not a report's parent page), create an inline database titled "em spike", add one row to it, and read the row back. `ok` only if the row's parent is that database and the database's parent is the test page. | Cannot create 1:1 pages or database rows from a run: setup stops and tells Bryan; captured output is shown in the session for Bryan to place by hand. |
| `notion_todo_blocks` | On the test row, append a to-do block ending in a tag like `[A0]`, then read the page back and confirm the block and its checkbox state (unchecked). Tick it by hand or ask Bryan to, and read the state again. | Two-way completion is dropped: shared-page to-dos are not appended or read back, and items are closed only by Bryan in a session by item id ("done A12", "drop A12"). |
| `slack_dm_as_user` | Send a DM to Bryan himself (never anyone else) saying "em spike test". | Drafts are delivered as Gmail drafts, or shown for Bryan to copy. |
| `gmail_send` | Create a Gmail draft addressed to Bryan's own address. Do not send it to anyone else; if sending to himself is possible, send only that. | Create Gmail drafts that Bryan sends himself. |
| `granola_search` | From the environment the schedules run in, search Granola by a time window and attendees for a recent meeting of Bryan's. Check that the notes are detailed enough to tell who owns an action and its due date. | Use Gemini notes in Drive or manual paste for that meeting type (set with `uv run em ceremonies set notes.by_type.<type> gemini` or `manual`). |
| `linear_create_issue` | Create an issue in a team Bryan names for testing, with no `retro` label and the title "em-toolkit capability test, please ignore", then delete or cancel it at once. Only after Bryan's explicit approval; if he declines or no test team is available, mark `unknown`. | Show the ticket text for Bryan to create by hand; `linear_ticket` drafts stay pending until Bryan says it is created. |
| `slack_post_channel` | Post "em spike test, please ignore" to a private test channel that only Bryan is in (never the real update channel), as Bryan, and read it back. | The approved stakeholder update is shown for Bryan to copy and post himself; the Draft stays `approved` until he confirms. |
| `notion_write_page` | On a private test page of Bryan's own (never the real update page), add a new dated section at the top, read it back, and confirm the earlier content is still below it. | The update is written as a new page under Bryan's own workspace instead, or shown for Bryan to paste. |

## Provisional and deferred results

- `slack_dm_as_user` and `gmail_send` can only be tested against Bryan himself, so `ok` is provisional until the first approved delivery to someone else works.
- `slack_post_channel` and `notion_write_page` are used only by the weekly stakeholder update, and only after Bryan approves it in `em-approve`. Test them against private test targets only; mark `unknown` if none is available.
- `granola_search` tested from an interactive session stays `unknown`: the capture schedule confirms it from a cloud run.
- `linear_create_issue` creates an issue visible to the team that may notify people, so it runs only after Bryan's explicit approval, with no `retro` label, and the issue is deleted or cancelled at once. If he declines, the result is `unknown`.

## Where results live

Only in the data repo config (`uv run em ceremonies show --json`, `capabilities`). Nothing is recorded in this file: it is code-repo documentation, and it holds no per-person data.
