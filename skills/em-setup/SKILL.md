---
name: em-setup
description: Use for first-run or re-run setup of em-toolkit - checking tokens, detecting a team's conventions from Linear and GitHub, and walking the user through confirming each detected setting before metrics are trusted.
---

# em-setup

Goal: get a team's config detected, reviewed and confirmed, then run the first sync. Metrics that depend on an unconfirmed section stay `not_configured` until it is confirmed.

## Steps

1. Check that `GITHUB_TOKEN` and `LINEAR_API_KEY` are set (check presence only; never print them). If missing, point to `docs/setup.md`.
2. Run `uv run em data pull`.
3. Run `uv run em detect --team-key <KEY> --write` (add `--json` to read it). It writes `data/config/teams/<key>.yaml` in the data repo, because the team file holds per-person data (names, emails, ids). Confirmed sections are never overwritten.
4. Run `uv run em config status --json`. Confirm the team `timezone` FIRST: week boundaries and every metric depend on it. Show the detected value and why, then ask. Accept with `uv run em config set-status timezone confirmed`.
5. Walk through each remaining `needs_review` item one at a time (estimates, cycles, workflow, work_types, incidents, repos, people). For each: show what was detected and the evidence, and ask the user to accept or change it. If they change it, edit `data/config/teams/<key>.yaml`, then run `uv run em config set-status <section> confirmed` (add `--entry <repo or person id>` for a single repo or person, and `--team <KEY>` if there are several teams).
6. People: confirm identity matches (GitHub login to Linear user) and each person's `team_start`. Detection flags start dates that are censored by the data window; ask the user for the real date for those.
7. Run `uv run em run --json`, then `uv run em data push -m "setup: <team>"`. This also commits the team config to the data repo. Report the source statuses.
8. After any later config change (`uv run em config set-status`, `uv run em baseline reset`, `uv run em ramp fit --write`, or a hand edit of `data/config/teams/<key>.yaml`), run `uv run em data push -m "config: <team>"`. Never commit a team config to the code repo: it holds per-person data, and the code repo keeps only the synthetic `config/teams/example.yaml`.

## Rules

- One item at a time. Never mark an item confirmed without the user's explicit answer.
- Never guess values to fill gaps; leave the item `needs_review`.
- Team and per-person data is private to the user. Do not paste it anywhere else.
