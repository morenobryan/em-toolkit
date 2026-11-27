Scheduled capture for em-toolkit, every 2 hours on weekdays at :37 (cron `CRON_TZ=<tz> 37 8-18/2 * * 1-5`, in the team's timezone, offset from the sync schedule). Two repos are selected: the code repo (read-only) and the private data repo. Connectors enabled: only Google Calendar, Notion, Granola and Google Drive (Gemini notes). No Slack, Gmail or Linear: this task cannot send anything or create tickets. This run is non-interactive and only drafts.

Run these steps in order:

1. `uv sync`
2. `uv run em data pull`
3. If `uv run em ceremonies show --json` has `granola_search` as `unknown` and the notes source is granola, check it now from this cloud run: search Granola for a recent meeting of Bryan's and confirm the notes are detailed enough for owners and dates. Record the result with `uv run em ceremonies set-capability granola_search ok` (or `missing` if the search fails).
4. Run the `em-capture` skill non-interactively. Where it would ask Bryan something (a missing notes source, a failed validation, a low-confidence item), record the question on the meeting's Captured Meetings row for the next brief and continue.
5. Only if the ceremonies config changed during the run (for example a capability flag) or a health check was recorded (`uv run em dashboard health-check` succeeded), run `uv run em data push -m "capture: config or health check"` (it prints "nothing to push" if em-capture already pushed). Otherwise do not push. The cloud clone is discarded after the run, so anything not pushed is lost.
6. End with a short summary: meetings captured, meetings waiting for notes, and questions recorded for Bryan.

Hard limits:

- Never send messages (Slack, Gmail or any other channel), never create Linear tickets, and never write to shared pages. Everything meant for other people becomes a pending row in the Drafts database for Bryan to approve in a session.
- Never run `git push`. The code repo is read-only: change no files in it and do not commit to it. The data repo is written only through `uv run em data push -m "<summary>"`.
- Private notes, observations and briefs stay in Bryan's private Notion. Do not copy notes or transcripts anywhere; store only extracted items and evidence quotes of at most 200 characters.
- Report numbers only as `uv run em` returns them.
