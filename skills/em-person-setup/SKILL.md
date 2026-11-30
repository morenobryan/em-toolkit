---
name: em-person-setup
description: Use once to set up private per-person signals - record engineer levels, switch evidence sources on or off, set the design-doc locations and the waiting states, turn on peer-level ranges after HR or works council approval, and forget a person's records. Also use when any of these settings needs changing.
---

# em-person-setup

Goal: configure the private per-person signals, the evidence log and the optional peer-level ranges. This skill only collects Bryan's choices and runs the `uv run em person` commands for them; every value later comes from `uv run em`. Read `docs/person-signals.md` first for what each signal means and does not mean.

## Steps

1. Run `uv run em data pull`, then `uv run em person show-config --json`. Note the current `evidence`, `peers`, `slipping` and `stuck` settings, so a re-run reuses them.
2. **Levels.** Ask for each engineer's level by identity (`github:<login>` or `linear:<id>`). One at a time: `uv run em person levels set <identity> <level> [--since <YYYY-MM-DD>]`. From a file (YAML or JSON list of `{identity, level, since?}`): `uv run em person levels import --file <file>`; existing identities are replaced. Levels are used only for peer-level ranges. To remove one (also for someone no longer in the team config): `uv run em person levels remove <identity>`. Never guess a level Bryan has not stated.
3. **Evidence sources.** The sources are `linear_project_lead`, `milestones`, `incidents`, `cross_team_reviews`, `design_docs` and `manual`. Show Bryan which are on and let him choose. For each change run `uv run em person set evidence.sources.<source> on` or `uv run em person set evidence.sources.<source> off`. Turning a source off stops new suggestions from it; existing entries stay.
4. **Design-doc locations.** Ask where design docs live (Notion or Drive folders or pages). Set them with `uv run em person set evidence.docs_locations '["<Notion or Drive folder or page link>", "<another>"]'`. The sync schedule searches only these places, read-only.
5. **Waiting states.** Ask which Linear workflow states mean "waiting on someone else", for example "In Review" and "Blocked". Set them with `uv run em person set stuck.waiting_states '["In Review", "Blocked"]'`. They default to empty. States the team workflow already maps to `waiting` (such as "In Review") count as waiting without being listed here. Work in a waiting state shows as context only and never as stuck.
6. **Peer-level ranges (off by default).** Explain that this compares one report's output with the usual range of engineers at the same level, and shows no peer names or values. Turn it on only after Bryan confirms access and approval from HR and, where one applies, the works council (Betriebsrat). Ask for the approval date and who approved it and how. Then run `uv run em person peers enable --approved-on <YYYY-MM-DD> --note "<who approved it and how>"`. Set the peer teams and repos with `uv run em person set peers.linear_team_ids '["<team id>", "<team id>"]'` and `uv run em person set peers.repos '["<owner>/<repo>", "<owner>/<repo>"]'`, then run `uv run em person peers sync`. Exit code 1 or 2 means the sync failed (1: every source, 2: some): say so and show the fixed error text. Only while Bryan is present, run it again with `--detail` to show the raw text; that text can name other teams and repos, so never run it from a schedule or copy it anywhere else. `uv run em person peers disable` turns it off again and keeps the approval record. Never enable it without the approval.
7. **Forget.** When Bryan asks to remove a person (for example when they leave), explain that `uv run em person forget <person>` deletes their evidence, role changes, time-off coverage, time-off records (including any notes on them) and levels from the current data, and that older data-repo history keeps what it held until the retention period passes (see `docs/person-signals.md`). Run it only after Bryan confirms in this session, with `--yes`. For a person no longer in the team config, add their identities with `--identity github:<login> --identity linear:<id>` so their levels go too. `Person.level` in the team config stays until the team config is edited.
8. Run `uv run em data push -m "person signals: setup"`.
9. Summarize the settings that changed and what remains for Bryan, such as the approval.

## After the first live sync

Comment freshness can't be checked offline, so check it once after the first scheduled sync that follows setup. Run `uv run em person stuck`. If a long issue shows "no comment data" although its Linear ticket has recent comments, the sync is not storing comment records: tell Bryan that quiet days then rest on history and pull requests only, and that he should raise it before relying on "long and quiet".

## Rules

- Never edit `people.yaml` by hand; use `uv run em person set`.
- Never turn peer ranges on without Bryan confirming the approval.
- Never compute, rank or judge anything.

## Privacy rules

1. Signals, evidence and packets are for Bryan only. They go to his private Notion Briefs database or stay in the session, and never to a shared page, Slack, email or a claude.ai page.
2. Never rank people and never call anyone a low performer or disengaged. Quote what `uv run em` returns.
3. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and delete them when done.
