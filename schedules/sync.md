Scheduled sync for em-toolkit. Run these steps in order and nothing else:

1. `uv sync`
2. `em data pull`
3. `em run --json`
4. `em data push -m "sync <ISO time>: <rows_changed> rows, status <status>"` (fill in the current UTC time, `rows_changed` and `status` from the `em run --json` output)
5. If status is not `ok`, end the session summary with the failing sources (from the `em run --json` output).
6. Do nothing else and modify no other files. Do not commit to the code repo.
