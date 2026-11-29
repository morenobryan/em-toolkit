---
name: em-plan-update
description: Use to draft the weekly stakeholder update on projects - status, forecast in words, what changed and risks for finance, product leadership and senior tech leadership - run by the 07:00 brief on the update weekday or on demand ("draft the project update"). The draft goes to the Drafts database for em-approve and is never posted from here.
---

# em-plan-update

Goal: one plain-language draft for finance, product leadership and senior tech leadership, from the planning facts exactly as `uv run em` gives them, saved as a pending Draft for Bryan to approve.

## Steps

1. Run `uv run em data pull`, then `uv run em plan update-due --json`. When run by the 07:00 brief, continue only if `due` is true; use its `week` exactly as returned. On demand, continue whatever `due` says and still use `week`. Then run `uv run em plan report --json` (add `--team <KEY>` if there are several teams) and `uv run em plan show-config --json`. Note `data_as_of` and the update settings (`channel`, `slack_channel_id`, `notion_page_id`, `weekday`, `draft_expiry_working_days`). If the report has no projects, point Bryan to `em-plan-setup` and stop.
2. Write one draft. For each project, give:
   - the project name and its status word as given (`on track`, `at risk` or `off track`);
   - the forecast in words. Quote `tracked_chance` as the project's chance: it is the number the status is judged on. For a `fixed_scope` project, turn the finish range into words with `tracked_chance` as given ("likely mid-March, very unlikely before March 1"). For a `fixed_date` project, `tracked_chance` is the MVP's chance (the same as `mvp.chance`); never quote the top-level `chance`, which is the whole project. Name the MVP issues expected by the date (`mvp.will`, by ticket key and title) and the MVP issues at risk of missing it (`mvp.at_risk`, by ticket key and title). Both lists hold MVP issues only; `project_bands` is the whole project as counts and is not the MVP;
   - what changed since last week (`changes` and `changes_note`), in words, with the numbers as given;
   - risks: the flag texts as given, and the `notes`.
   Add a short sprint line from the report's `sprint` (if its `low` and `high` are null, the line says "no history yet" and gives no range), and a mitigations placeholder per project ("Mitigations: to be added by Bryan") unless Bryan gave mitigations in this session; then use his wording.
3. End the draft with a "data as of" line from `data_as_of`, in the form "Data as of <date and time>". If `data_as_of` is null, say the data date is not available.
4. Save it to the Drafts database (`notion.drafts` from `uv run em ceremonies show --json`) as one row: Kind `stakeholder_update`, Recipient the channel name or page title, Channel `Slack channel` (when `update.channel` is `slack`) or `Notion page` (`notion`), Text the draft, Status `pending`, Created now. Replace any pending `stakeholder_update` Draft with the same `week` (as returned by `uv run em plan update-due --json`; record it in the Draft, for example in its Source meeting field, so the next run can match it) instead of adding another; Drafts that are `approved`, `sent`, `skipped` or `expired` are left alone. Only one update Draft exists per week, so a second request in the same week replaces the pending one.
5. Tell Bryan the draft is waiting in `em-approve`, where he can edit, approve or skip it. Show the draft in the session when run on demand. It is posted only after his approval.

## Rules

- Every number, chance, status and date comes from `uv run em plan report --json`. Never compute, round or rank anything; if something is not in the report, leave it out.
- Never a single date: every date is a range or a words-and-confidence forecast, as in "likely mid-March, very unlikely before March 1".
- Never use anyone's name, assignee or time off. "Reduced capacity over the holidays" is fine; who is out and when is not. Ticket keys, titles and project names are fine.
- Mitigations stay a placeholder unless Bryan gave them.
- Never post, send or create anything: the Drafts database is the only place this skill writes, and the only outward action later is `em-approve`, after Bryan's approval. Never write to Linear.

## Privacy rules

1. The draft shows capacity only as general wording or person-days, never names or individual time off.
2. Drafts are posted only after Bryan approves them in a session.
3. Keep temp files out of the code repo and the data repo and delete them when done.
