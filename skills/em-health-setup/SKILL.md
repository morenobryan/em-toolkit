---
name: em-health-setup
description: Use once to set up the team health dashboard page, publishing it as a private artifact, recording its URL in the data repo and checking that the scheduled sync keeps it fresh. Also use when the page URL or the republish setting needs fixing.
---

# em-health-setup

Goal: publish the team health page once as a private artifact, record its URL, and confirm the sync schedule can refresh it. The page holds team-level data only. It is visible only to Bryan: publish it private and never share it.

## Steps

1. Run `uv run em data pull`, then `uv run em dashboard show-config --json`. If it fails, stop and show Bryan the error. If `artifact_url` is already set, ask whether to keep it (then skip to step 5) or publish a new page.
2. Make a temp file path outside the code repo and the data repo (for example from `mktemp`), so `uv run em data push -m "<summary>"` can never commit it. Run `uv run em dashboard build --out <temp file>` (add `--team <KEY>` if there are several teams).
3. Publish that file once as a private artifact, with no runtime capabilities. Do not share it with anyone. Delete the temp file when done.
4. Run `uv run em dashboard set-url <artifact URL>`, then `uv run em data push -m "dashboard: artifact url"`. Never edit `dashboard.yaml` by hand.
5. Explain the health check: the team rates nine topics in every second retro, once a month, as a consensus with a trend arrow, and `em-capture` records the result. Point Bryan to `docs/health-check.md`. Say that it is not a validated survey.
6. First make sure the sync schedule's prompt is the current contents of `schedules/sync.md` (the old prompt does not build or republish the page). Then ask Bryan to run the sync schedule once, then open the page and confirm it refreshed. If the republish was refused or did not update the page, run `uv run em dashboard set-republish manual`, then `uv run em data push -m "dashboard: manual republish"`, and tell Bryan the fallback: the schedule then skips the republish, and `em-health` offers to rebuild and republish the page when he asks. Once the schedule can republish again, `uv run em dashboard set-republish auto` switches it back.
7. Summarize: the page link, the republish mode and what remains for Bryan.

## Rules

- Never share the page, change its visibility or add runtime capabilities. It is private and for Bryan only.
- Never compute or recolour anything: the page comes from `uv run em dashboard build`.

## Privacy rules

1. The dashboard shows team-level data only. Never show or publish per-person data, and never put it on the page.
2. Publish private. The page is visible only to Bryan; never share it.
3. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and the data repo and delete them when done.
