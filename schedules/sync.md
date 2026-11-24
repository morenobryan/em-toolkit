Scheduled sync for em-toolkit. Two repos are selected: the code repo (read-only here) and the private data repo. The data repo is written only via `uv run em data push`, which pushes to `claude/data`. Never run `git push` yourself.

Run these steps in order and nothing else:

1. `uv sync`
2. `uv run em data pull`
3. `uv run em run --json`
4. `uv run em data push -m "sync <ISO time>: <rows_changed> rows, status <status>"` (fill in the current UTC time, `rows_changed` and `status` from the `uv run em run --json` output)
5. If status is not `ok`, end the session summary with the failing sources (from the `uv run em run --json` output).
6. Do nothing else and modify no other files. Do not commit to the code repo.

`uv run em run` exits 2 on a partial run and 1 on a failed one. These are results, not errors. Always run step 4 afterwards, and read `status` from the JSON output.
