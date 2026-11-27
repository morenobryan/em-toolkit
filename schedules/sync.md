Scheduled sync for em-toolkit. Two repos are selected: the code repo (read-only here) and the private data repo. The data repo is written only via `uv run em data push`, which pushes to `claude/data`. Never run `git push` yourself. Connectors enabled: Notion and Linear, both read-only, Google Calendar (read-only, used only for time off), plus the Artifact publish. Never send messages and never write to Notion or Linear.

Run these steps in order and nothing else:

1. `uv sync`
2. `uv run em data pull`
3. `uv run em run --json`
4. Whatever the exit code of step 3, do the dashboard steps below. They never change the result of step 3. Make every temp file outside the code repo and the data repo (for example from `mktemp`). Keep a list of failed dashboard steps for the summary.
   1. Get the config with `uv run em ceremonies show --json` (fields `notion.action_items`, `notion.retro_summaries` and `retro.label`) and today's date with `uv run em ceremonies today --json`. If the Notion ids are missing, skip only the follow-through update (steps 4.2 and 4.3) and name this step as failed; steps 4.4 to 4.6 still run.
   2. Follow-through inputs (read-only, JSON files):
      - Items file, a JSON array of the open rows of the Action Items database (`notion.action_items`), one object per row with exactly these fields: `id` (the ID property, such as `A12`), `title`, `owner_kind` (`bryan`, `report`, `manager`, `team_member` or `other`), `person_id` (or null), `source_type` (`report_1on1`, `manager_1on1`, `retro` or `daily`), `source_event`, `due` (YYYY-MM-DD or null), `status` (`open`, `done` or `dropped`), `last_nudged` (YYYY-MM-DD or null) and `created` (YYYY-MM-DD).
      - Tickets file, a JSON array of the Linear tickets that carry the label `retro.label` from the ceremonies config, one object per ticket with exactly these fields: `id`, `title`, `status` (`open`, `done` or `canceled`), `created` (YYYY-MM-DD), `label` (the `retro.label` value) and `retros_since_created`. `retros_since_created` is the number of rows in the Retro Summaries database (`notion.retro_summaries`) whose Date is strictly after the ticket's `created` date. Count rows by listing them; read nothing else from them.
      If a fetch fails, skip 4.3 and name this step as failed; steps 4.4 to 4.6 still run.
   3. Run `uv run em dashboard followthrough --items <items file> --tickets <tickets file> --today <YYYY-MM-DD>`. If it exits non-zero, name this step as failed; steps 4.4 to 4.6 still run. The follow-through counts then keep their last stored value, and the page greys them out once they are older than last week.
   4. Run `uv run em dashboard build --out <temp html file>`. If it exits non-zero or the file is missing or empty, name this step as failed and skip 4.5.
   5. Run `uv run em dashboard show-config --json`. If `artifact_url` is null, skip the republish and say "dashboard not set up; run em-health-setup" in the summary. If `republish` is `manual`, skip the republish (the summary says it is manual). Otherwise republish the temp page to that same private artifact (the `artifact_url`), with no runtime capabilities, and do not share it. If the republish is refused, name this step as failed.
   6. Delete all temp files, also when an earlier step failed.
5. Whatever the exit code of step 3 and whatever happened in step 4, do the planning steps below. A failure in one planning step does not skip the others, except that a failed or empty build skips the republish. They never change the result of step 3. Make every temp file outside the code repo and the data repo (for example from `mktemp`). Keep a list of failed planning steps for the summary.
   1. Time-off import (read-only). Run `uv run em plan show-config --json`; if no project is tracked, skip the whole planning section and say "planning not set up; run em-plan-setup" in the summary. Otherwise read the team config for the members' ids and, through the Calendar connector, read only the time-off events (out-of-office entries) of those team members whose calendars Bryan can see, for the window from today to 120 days ahead. Never read anything else from a calendar, never write to it, and skip members whose calendar is not visible. Write a JSON array of `{person, start, end, half_day}` (YYYY-MM-DD) to a temp file and run `uv run em capacity pto import --file <temp file> --source calendar --from <YYYY-MM-DD> --to <YYYY-MM-DD> --people <id,id,...>` with the same window. `--people` lists exactly the team-config ids of the members whose calendars were actually read, including those with no time off; leave out every member whose calendar was not visible or could not be read, so their stored time off is kept. It never touches manual records. The planning output then says "calendar not readable for N members", a count only. If the read or the import fails, name this step as failed.
   2. Run `uv run em plan snapshot`. If it exits non-zero, name this step as failed.
   3. Run `uv run em plan build --out <temp html file>`. If it exits non-zero or the file is missing or empty, name this step as failed and skip 5.4.
   4. Use the `artifact_url` and `republish` from `uv run em plan show-config --json`. If `artifact_url` is null, skip the republish and say "planning not set up; run em-plan-setup" in the summary. If `republish` is `manual`, skip the republish (the summary says it is manual). Otherwise republish the planning page (the temp page) to that same private artifact (the `artifact_url`), with no runtime capabilities, and do not share it. If the republish is refused, name this step as failed.
   5. Delete all temp files, also when an earlier step failed.
   The weekly stakeholder update is not drafted here: the 07:00 brief schedule drafts it. Sync never writes it to Notion or posts it anywhere.
6. Always run `uv run em data push -m "sync <ISO time>: <rows_changed> rows, status <status>"` (fill in the current UTC time, `rows_changed` and `status` from the `uv run em run --json` output), also when dashboard steps failed.
7. If status is not `ok`, end the session summary with the failing sources (from the `uv run em run --json` output). Whatever the status, also name every failed or skipped dashboard step and every failed or skipped planning step, and why.
8. Do nothing else and modify no other files. Do not commit to the code repo.

`uv run em run` exits 2 on a partial run and 1 on a failed one. These are results, not errors. Always run step 6 afterwards, and read `status` from the JSON output.

Hard limits:

- Never send messages (Slack, Gmail or any other channel) and never write to Notion or Linear. The only outward actions are the private artifact republish and `uv run em data push -m "<summary>"`.
- Calendar access is read-only and used for time off only; planning output never contains names or anyone's time off.
- The dashboard page and the planning page are private to Bryan. Never share them.
