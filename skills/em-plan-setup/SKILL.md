---
name: em-plan-setup
description: Use once to set up planning forecasts - pick which Linear projects to track and whether each is fixed scope or fixed date, choose where the weekly stakeholder update goes, publish the private planning page, record its URL and check that the scheduled sync keeps it fresh. Also use when a tracked project, the update settings or the page URL needs changing.
---

# em-plan-setup

Goal: track the projects Bryan wants forecasts for, set up the stakeholder update, publish the planning page once as a private artifact, record its URL and confirm the sync schedule can refresh it. Every number and date later comes from `uv run em plan`; this skill only collects Bryan's choices. The page is visible only to Bryan: publish it private and never share it.

## Steps

1. Run `uv run em data pull`, then `uv run em plan show-config --json`. If it fails, stop and show Bryan the error. Note the tracked projects, `artifact_url`, `republish` and the `update` settings, so a re-run reuses them.
2. Run `uv run em sync --full-history` once, so the project membership and scope history are in the data store (it covers every team). If it fails, stop and show Bryan the error.
3. List the team's Linear projects, from `uv run em query` or from the Linear connector (read-only). Show them by name and let Bryan pick the ones to track. For each picked project, ask:
   - the kind: `fixed_scope` (everything ranked has to be done, the question is when) or `fixed_date` (the date is fixed, the question is what fits);
   - for `fixed_date`: the target date and the MVP milestone (id or name). Explain that "MVP" is the default milestone name and that its target date is the default target (see `docs/planning.md`);
   - optionally the team's share of the project, `0 < share <= 1` (default is an even split across the tracked projects, marked as assumed), and the unit (`auto`, `items` or `points`; `auto` is right unless Bryan knows better; a team with `scale: none` always plans in items).
   Never guess a value Bryan has not confirmed.
4. Run `uv run em plan track <project> --kind <fixed_scope|fixed_date> [--target <YYYY-MM-DD>] [--mvp-milestone <id or name>] [--share <share>] [--unit <auto|items|points>]` for each project. It replaces any existing entry for that project. To stop tracking one, run `uv run em plan untrack <project>`.
5. Set up the weekly stakeholder update with `uv run em plan set-update`, only with the options Bryan confirmed: `--channel slack|notion`, `--slack-channel <channel id>` or `--notion-page <page id>`, `--weekday mon|tue|wed|thu|fri` (default Thursday) and `--expiry <working days>`. The 07:00 brief run drafts it on that weekday; nothing is posted without Bryan's approval in `em-approve`. If `slack_post_channel` or `notion_write_page` is not `ok` yet in `uv run em ceremonies show --json`, ask Bryan to re-run the capability checks in `em-ceremonies-setup`.
6. Make a temp file path outside the code repo and the data repo (for example from `mktemp`), so `uv run em data push -m "<summary>"` can never commit it. Run `uv run em plan snapshot`, then `uv run em plan build --out <temp file>` (add `--team <KEY>` if there are several teams). If the build fails or the file is empty, delete the temp file, show Bryan the error and stop.
7. Publish that file once as a private artifact, with no runtime capabilities. Do not share it with anyone. Delete the temp file when done. Then run `uv run em plan set-url <artifact URL>`. Never edit `planning.yaml` by hand.
8. Run `uv run em data push -m "plan: setup"`.
9. Explain time off. The forecast subtracts time off from capacity, and the page shows only person-days and counts, never names. It comes from three places: the sync schedule imports calendar time off for team members whose calendars Bryan can see (read-only); entries can also come from an HR source; and Bryan can tell Claude in a session ("Ana is off the 22nd to the 31st"), which `em-plan` records with `uv run em capacity pto add` after he confirms. Manual entries are never overwritten by an import. Point Bryan to `docs/planning.md`.
10. First make sure the sync schedule's prompt is the current contents of `schedules/sync.md` (an older prompt does not build or republish the planning page) and that the 07:00 brief schedule's prompt is the current contents of `schedules/ceremonies-brief.md` (an older prompt does not draft the update). Then ask Bryan to run the sync schedule once, then open the page and confirm it refreshed. If the republish was refused or did not update the page, run `uv run em plan set-republish manual`, then `uv run em data push -m "plan: manual republish"`, and tell Bryan the fallback: the schedule then skips the republish, and `em-plan` offers to rebuild and republish the page when he asks. `uv run em plan set-republish auto` switches it back.
11. Summarize: the tracked projects, the update channel and weekday, the page link, the republish mode and what remains for Bryan.

## Rules

- Never compute, round or rank anything: the page comes from `uv run em plan build`.
- Never share the page, change its visibility or add runtime capabilities. It is private and for Bryan only.
- Never write to Linear. Reading Linear projects is all this skill does there.
- Never post the stakeholder update from here: drafts go through the Drafts database and `em-approve`.

## Privacy rules

1. The planning page and stakeholder drafts never show names or anyone's time off. Capacity appears only as person-days and counts. Ticket keys, titles and project names are allowed.
2. Publish private. The page is visible only to Bryan; never share it.
3. Time-off records are per-person data and live only in the data repo. Keep temp files out of the code repo and the data repo and delete them when done.
