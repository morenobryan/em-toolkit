---
name: em-person-evidence
description: Use to review suggested calibration evidence for a report - accept, dismiss or edit each suggestion - or to add evidence Bryan states himself ("note that Sam led the incident review"). Evidence stays in the private data repo.
---

# em-person-evidence

Goal: keep the private evidence log honest. Finders and capture only ever suggest; nothing counts for calibration until Bryan accepts it. Evidence entries hold a title, theme, date and link only, never a quote.

## Review suggestions

1. Run `uv run em data pull`, then `uv run em person evidence list --person <ID> --status suggested --json`. Without a person, drop `--person` and go one person at a time.
2. For each entry show its date, theme, title and link exactly as stored, and ask Bryan: accept, dismiss or edit.
   - Accept: `uv run em person evidence accept <ID>`.
   - Dismiss: `uv run em person evidence dismiss <ID>`. Finders never bring a dismissed entry back.
   - Edit: `uv run em person evidence edit <ID> [--theme delivery|leadership|collaboration|growth] [--note "<Bryan's note>"]`. The status is kept; accept it afterwards if Bryan wants.
3. Never accept or dismiss on Bryan's behalf, and never change a title, link or date.

## Add evidence Bryan states himself

Ask for the date, the theme (delivery, leadership, collaboration or growth), a one-line title of at most 120 characters, and a link to the work or to his private note. Run `uv run em person evidence add --person <ID> --date <YYYY-MM-DD> --theme <theme> --title "<title>" --link "<link>"`. It lands accepted. If Bryan gives no link, ask for one; do not invent it.

## Finish

Run `uv run em data push -m "evidence: <person> review"`.

## Rules

- Quotes and notes stay in Bryan's private Notion; the log keeps the title, theme and link only.
- Never show one person's evidence while working on another's.

## Privacy rules

1. Signals, evidence and packets are for Bryan only. They go to his private Notion Briefs database or stay in the session, and never to a shared page, Slack, email or a claude.ai page.
2. Never rank people and never call anyone a low performer or disengaged. Quote what `uv run em` returns.
3. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and delete them when done.
