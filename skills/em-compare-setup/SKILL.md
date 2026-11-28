---
name: em-compare-setup
description: Use once to set up cross-team comparison - get the HR or works council approval on record, turn comparison on, add the comparison teams under neutral keys, confirm the config sections Bryan knows, run the first sync and publish the VP comparison page as a private artifact. Also use when a team, a setting or the page URL needs changing.
---

# em-compare-setup

Goal: set up the comparison of Bryan's team against the company range, and the VP page that shows it. This skill only collects Bryan's choices and runs the `uv run em compare` commands for them; every number later comes from `uv run em`. Read `docs/compare.md` first for what the range means and what is stored.

## Steps

1. Run `uv run em data pull`, then `uv run em compare status --json`. Note whether comparison is enabled, the approval date, the team count and the `vp_page` settings, so a re-run reuses them. It prints no labels, keys or ids. Only if Bryan explicitly asks to see his own team notes, run `uv run em compare show-config` for him: it is the only place labels appear, and you keep them out of anything you write.
2. **Approval first.** Explain to Bryan that comparison reads other teams' Linear and GitHub data, which needs access and approval from HR and, where one applies, the works council (Betriebsrat). It stays off until that approval is on record. Ask whether he has it, and for the approval date and who approved it and how. Only after Bryan explicitly confirms the approval in this session, run `uv run em compare enable --approved-on <YYYY-MM-DD> --note "<who approved it and how>"`. Never run it without that confirmation, and never invent a date or a note. If he has no approval yet, stop here and tell him `uv run em compare add-team` refuses before approval.
3. **Add the comparison teams.** GitHub-only comparison teams are not supported yet: `add-team` needs a Linear team that our token can read. If Bryan has a team without readable Linear, tell him it cannot be added for now. For each team ask for its Linear team id and its repos. The team's repos are exactly the ones he gives: a repo he does not give is not measured, and a given repo that detection did not find is marked `needs_review`. Our own team is refused. Run `uv run em compare add-team --linear-team <id> --repo <owner>/<repo>`. Repeat `--repo` for more repos. Mark a repo that the team does not own alone with `--shared-repo <owner>/<repo>`: in shared repos only pull requests linked to the team's Linear issues count. `--label "<note>"` is Bryan's own note, shown only by `show-config`. Each team gets a neutral key (`t1`, `t2`, and so on). Tell Bryan:
   - other teams are never named. Not in the page, the report or the dashboard section. Keys and labels stay in the data repo config;
   - GitHub logins are stored only as keyed hashes (HMAC with a secret kept on this machine at `~/.config/em/compare-secret`, outside both repos), and only to count headcount. They are pseudonymous, not anonymous. If the secret is lost, ids change; headcount heals after the window, and `uv run em compare sync --full-history` rewrites everything;
   - repos whose attribution is by `author` list or `paths` are unsupported for comparison teams, and the sync reports that team's GitHub side as failed instead of guessing.
4. **Confirm what Bryan knows.** `add-team` drafts the team's measurement config and marks every section `needs_review`. A metric that depends on an unconfirmed section leaves that team out of its range. For each section Bryan can vouch for (`estimates`, `cycles`, `workflow`, `work_types`, `incidents`, `repos`, `people`, `timezone`), run `uv run em compare confirm <key> <section>`. Never confirm a section he has not told you is right. If he later edits labels in a team's `team.yaml` (work-type or incident labels) after the first sync, run `uv run em compare sync --full-history` once so the stored issues pick up the new labels.
5. Run `uv run em compare sync` once. Failures show only a category (`auth`, `not_found`, `rate_limit`, `unsupported_attribution`, `config`, `payload` or `other`). If a team shows a failed source, run `uv run em compare sync --detail` to see the raw error with Bryan: only this skill uses `--detail`, because the raw text can name a repo, so never copy it into anything you write. Tell Bryan which key and why, and fix the config with him (`uv run em compare remove-team <key>` deletes a team and its stored data; ask first). Then run `uv run em compare report --json` and tell him in plain words how many metrics have a range and which have "fewer than 5 teams to compare". Do not name teams.
6. **Focus lines (optional).** Ask whether the VP page should show a short "What we're working on" box. Add each line with `uv run em compare set-focus "<line>"`; `uv run em compare set-focus --clear` removes them all. The lines are Bryan's words and go on a page the VP sees, so show him the text first.
7. **Publish the VP page.** Make a temp file path outside the code repo and the data repo (for example from `mktemp`), so `uv run em data push -m "<summary>"` can never commit it. Run `uv run em compare build-vp --out <temp file>` (add `--team <KEY>` if there are several teams). Publish that file once as a private artifact, with no runtime capabilities, the same way `em-health-setup` publishes the dashboard. Delete the temp file when done.
8. Run `uv run em compare set-url <artifact URL>`. Never edit `compare.yaml` by hand.
9. Tell Bryan that the page is private to him, and that he shares the link with the VP himself: you never share it, change its visibility or send it to anyone.
10. Make sure the sync schedule's prompt is the current contents of `schedules/sync.md`, then ask Bryan to run it once and check that the page refreshed. If the republish is refused, run `uv run em compare set-republish manual`; the schedule then skips the republish and `em-compare` offers to rebuild it when he asks. `uv run em compare set-republish auto` switches it back.
11. Run `uv run em data push -m "compare: setup"`.
12. Summarize the settings that changed, the page link, the republish mode and what remains for Bryan.

## Turning it off

`uv run em compare disable` turns comparison off again. The approval record and stored data stay. Every output returns to its disabled state, and the VP page shows only our own values on its next build. Run `uv run em data push -m "compare: disabled"` afterwards.

## Rules

- Never run `uv run em compare enable` before Bryan has explicitly confirmed the approval in this session.
- Never name, rank or list the comparison teams, and never show another team's value. Refer to teams only by their neutral keys, and only when you must (for example "t3 failed to sync").
- Never share the page, change its visibility or add runtime capabilities.
- Never compute, round or judge anything: the page and the report come from `uv run em compare`.
- Nothing is written to Linear or Notion, and nothing is sent anywhere.

## Privacy rules

1. The VP page shows team-level data only. Never put per-person data, Project 5 signals, health-check ratings or any other team's identity on it.
2. Publish private. Never share it; Bryan shares the link himself.
3. Nothing about comparison teams goes into the code repo, logs, or output files outside the data repo. Keep temp files out of the code repo and the data repo and delete them when done.
