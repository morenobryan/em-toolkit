---
name: em-sync
description: Use when the user asks to refresh or sync team metrics data on demand, or asks what changed since the last sync, including new signals and team composition changes.
---

# em-sync

Goal: refresh the data and summarize what changed. Scheduled runs do this automatically every two hours on weekdays; use this for an on-demand refresh.

## Steps

1. Run `uv run em data pull`.
2. Run `uv run em run --json` and keep its exit code. It exits 0 for ok, 2 for partial, 1 for failed. These are results, not errors: do not stop or retry.
3. Always run `uv run em data push -m "<short summary>"` afterwards, even on exit 2 (partial) and exit 1 (failed), so the successful sources' fresh data, the run log and the state are saved.
4. Summarize from the JSON output:
   - each source's status, and the failing sources if status is not `ok`;
   - rows changed;
   - new signals: rows whose `signals` are non-empty in the latest period (use `uv run em query <metric> --last 1 --json`), naming the metric, team and period;
   - composition-change proposals, if any.
5. For each composition-change proposal, offer `uv run em baseline reset --metric <id|all> --from <YYYY-MM-DD> --note "<why>"` (add `--team <KEY>`; `--series-start` also restarts the series starts). Run it only after the user agrees to the date and note.

## Rules

- Report numbers exactly as `em` returns them; never compute or round them yourself.
- A signal is a prompt to look, not a conclusion about people.
- Do not show per-person data unless the user explicitly asks.
