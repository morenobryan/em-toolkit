Scheduled morning brief for em-toolkit, at 07:00 on weekdays (cron `CRON_TZ=<tz> 0 7 * * 1-5`, in the team's timezone). Two repos are selected: the code repo (read-only) and the private data repo. Connectors enabled: Calendar, Notion, Slack, Gmail, Linear. This run is non-interactive and only drafts.

Run these steps in order:

1. `uv sync`
2. `uv run em data pull`
3. Run the `em-brief` skill non-interactively: classify today's and tomorrow's meetings, prepare today's briefs with `em-prep`, create tomorrow's 1:1 pages under each person's configured parent page, draft agenda reminders and nudges, expire stale drafts, and write the Briefs page. Where it would ask Bryan something, record the question on the Briefs page and continue.
4. Send the self-DM to Bryan with the Briefs page link and the 3-line summary. This is the only message the run sends.
5. Only if the ceremonies config changed during the run, run `uv run em data push -m "ceremonies: brief config"`. Otherwise do not push.
6. End with a short summary: meetings today, pages created, drafts written, drafts expired, pending approvals.

Hard limits:

- Never send messages to anyone but Bryan: the only outbound message is the self-DM. Nudges and agenda reminders are only written as pending rows in the Drafts database for Bryan to approve in a session with `em-approve`. Never create Linear tickets and never write agreed actions to shared pages.
- Never run `git push`. The code repo is read-only: change no files in it and do not commit to it. The data repo is written only through `uv run em data push -m "<summary>"`.
- Private notes, observations and briefs stay in Bryan's private Notion. Do not copy notes or transcripts anywhere; store only extracted items and evidence quotes of at most 200 characters.
- Report numbers only as `uv run em` returns them.
