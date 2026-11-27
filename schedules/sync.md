Scheduled sync for em-toolkit. Two repos are selected: the code repo (read-only here) and the private data repo. The data repo is written only via `uv run em data push`, which pushes to `claude/data`. Never run `git push` yourself. Connectors enabled: Notion and Linear, both read-only, plus the Artifact publish. Never send messages and never write to Notion or Linear.

Run these steps in order and nothing else:

1. `uv sync`
2. `uv run em data pull`
3. `uv run em run --json`
4. Whatever the exit code of step 3, do the dashboard steps (a failure in one does not skip the next, and none of them changes the exit result of step 3):
   1. Read the open Action Items from Notion and the `retro`-labelled tickets from Linear, read-only. Save them to temp files outside the code repo and the data repo (for example from `mktemp`): `uv run em dashboard followthrough` reads them as `--items` (a JSON array of action items) and `--tickets` (a JSON array of tickets). For each ticket, count the retro summaries created since the ticket's creation (a listing count, nothing else is read from them).
   2. Get today's date with `uv run em ceremonies today --json`, then run `uv run em dashboard followthrough --items <items file> --tickets <tickets file> --today <YYYY-MM-DD>`.
   3. Run `uv run em dashboard build --out <temp html file>` (also outside both repos).
   4. Read `uv run em dashboard show-config --json`. Unless `republish: manual`, republish the temp page to its `artifact_url`, keeping it private. If the republish is refused, note it in the summary and carry on.
   5. Delete the temp files.
5. Always run `uv run em data push -m "sync <ISO time>: <rows_changed> rows, status <status>"` (fill in the current UTC time, `rows_changed` and `status` from the `uv run em run --json` output).
6. If status is not `ok`, end the session summary with the failing sources (from the `uv run em run --json` output). Mention a refused republish or a failed dashboard step too.
7. Do nothing else and modify no other files. Do not commit to the code repo.

`uv run em run` exits 2 on a partial run and 1 on a failed one. These are results, not errors. Always run step 5 afterwards, and read `status` from the JSON output.

Hard limits:

- Never send messages (Slack, Gmail or any other channel) and never write to Notion or Linear. The only outward actions are the private artifact republish and `uv run em data push -m "<summary>"`.
- The dashboard page is private to Bryan. Never share it.
