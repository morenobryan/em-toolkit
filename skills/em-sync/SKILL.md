---
name: em-sync
description: Use when the user asks to refresh or sync team metrics data on demand, or asks what changed since the last sync, including new signals and team composition changes.
---

# em-sync

Goal: refresh the data and summarize what changed. Scheduled runs do this automatically every two hours on weekdays; use this for an on-demand refresh.

## Steps

1. Run `em data pull && em run --json && em data push -m "<short summary>"`. `em run` exits 0 for ok, 2 for partial, 1 for failed; a non-zero code is a result to report, not something to retry blindly (note the `&&` chain then skips the push, so run `em data push` separately if the run was partial).
2. Summarize from the JSON output:
   - each source's status, and the failing sources if status is not `ok`;
   - rows changed;
   - new signals: rows whose `signals` are non-empty in the latest period (use `em query <metric> --last 1 --json`), naming the metric, team and period;
   - composition-change proposals, if any.
3. For each composition-change proposal, offer `em baseline reset --metric <id|all> --from <YYYY-MM-DD> --note "<why>"` (add `--team <KEY>`; `--series-start` also restarts the series starts). Run it only after the user agrees to the date and note.

## Rules

- Report numbers exactly as `em` returns them; never compute or round them yourself.
- A signal is a prompt to look, not a conclusion about people.
- Do not show per-person data unless the user explicitly asks.
