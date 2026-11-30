---
name: em-prep
description: Use to prepare Bryan for a meeting - a prep brief for a report 1:1, a manager 1:1 or a retro - from his private Notion, the shared 1:1 page and em's computed facts, saved to the private Briefs database; run by em-brief for today's meetings or on demand ("prep me for my 1:1 with Sam").
---

# em-prep

Goal: give Bryan a short, factual brief for one meeting. A brief is private: it is saved to the Briefs database only, never to a shared page, Slack or email. Dailies have no prep brief.

## Before you start

- Run `uv run em data pull`, then `uv run em ceremonies show --json`. Note the Notion ids, `person_parent_pages`, `person_one_on_one_dbs`, the `retro` settings (`recurring_theme_min`, `recurring_theme_window`, `theme_metric_areas`, `label`) and the `capabilities` map. If a needed Notion id is missing, stop and point Bryan to `em-ceremonies-setup`.
- Today's date is `uv run em ceremonies today --json` (field `date`).
- Identify the meeting: from the event (when called by `em-brief`) or by asking Bryan. If the event is not yet classified, save the event to a temp JSON file as an array and run `uv run em meetings classify --events <file> --json`. The type is `report_1on1`, `manager_1on1` or `retro`.
- Every date, working-day count and number comes from an `em` command. Never compute a date, a ratio, a change or a ranking yourself: quote what `em` returns.
- Capability fallbacks (design spec 7.12a): if `notion_create_under_parent` is not `ok`, show the brief in the session instead of saving it. If `linear_create_issue` or `granola_search` are not `ok`, this skill is unaffected (it only reads Linear and Notion). `unknown` is treated like not ok.

## Report 1:1 brief

For the person in the event (`person_id` from the classifier):

1. **Open items both ways.** From the Action Items database: that person's open items, split into "Theirs" and "Bryan's to them", each with due date and status. Show the due dates as stored; do not judge which are overdue yourself.
2. **Growth topics.** From Growth Plans for the current cycle: each topic with its "last discussed" date. A topic with no "last discussed" shows "never discussed".
3. **Metrics worth a look.** Run `uv run em person facts --person <ID> --json` (add `--team <KEY>` if the person is in several teams).
   - If `status` is not `ok`, show nothing for this section (no placeholder numbers) and say once "no metrics available" without naming the reason.
   - Otherwise list the `facts` ordered by their `order` field, ascending. Quote each fact's `current`, `previous_median`, `n_current` and `n_previous` verbatim, with the fact id in plain words (items completed, PRs merged, reviews given, cycle time in days).
   - Label the units exactly. For the three count facts (items completed, PRs merged, reviews given), `current` is "per week (mean of the last N weeks)" with N = `n_current`, and `previous_median` is "per week (median of the previous M weeks)" with M = `n_previous`; the line reads "PRs merged: <current> per week (mean of the last <n_current> weeks), previous <previous_median> per week (median of the previous <n_previous> weeks)". For cycle time, both values are a median in days over completed items, and `n_current` / `n_previous` are item counts: "cycle time: <current> days (median of <n_current> items), previous <previous_median> days (median of <n_previous> items)".
   - If `ramping` is true, show the ramp flag next to the section heading: the person is inside the ramp period, so their history is short.
   - Never compute or display a ratio, percentage, difference, colour, signal or ranking. `order` already carries the ranking; the facts are plain values, not a verdict.
4. **How they're doing.** From the last 3 Private Notes for that person, newest first: quote or summarise the observations, each with the note's date. Do not mix in other people's notes.
5. **Their topics.** From the person's 1:1 page for this meeting: the row in that person's `person_one_on_one_dbs` database whose Calendar event id is this event id. Read the "Your topics" section as the report wrote it. Read only that row, and only after confirming its database is that person's configured `person_one_on_one_dbs` entry and that database's parent is their `person_parent_pages` entry. If there is no such row, write "none".

6. **Worth asking about.** Run `uv run em person signals --person <ID> --json` (add `--team <KEY>` if the person is in several teams). Quote its facts and its suggested questions exactly as given; never add a judgement, a label, a ratio or a ranking, and never reword a question.
   - For each `stuck` item: its `key` and `title`, `calendar_days_in_progress` against `usual_days` (with `usual_basis`), `quiet_days` when `movement_known` is true and it is not null (a null `quiet_days` means the data is stale: say "quiet days unknown" with the `data last synced` date from `context`, and never read it as 0; otherwise "last attributable movement unknown"), each line of `context`, and its `question`.
   - If `slipping.firing` is true: `slipping.facts` exactly as given (one line, for example "Items done per available week: 1.5 over the last 4 weeks vs about 3 usually (12-week baseline)."), then the `slipping.context` lines and the `slipping.question`.
   - For each `waiting` item, as context only, with no question: "<key> <title>: <state> for <days_in_progress> working days" (for example "In review for 6 working days"). `days_in_progress` counts working days.
   - Omit the whole section, heading included, when there are no stuck items, `slipping.firing` is false and there are no waiting items. The JSON has no top-level status: `stuck` and `waiting` are empty for anyone who can't get a signal, and `slipping.status` says why slipping didn't judge (for example `ramping`, `not_member`, `stale_data`, `not_enough_available_weeks`). Never show or explain that status; with nothing to show, say nothing.
   - Signals are private to this brief. They are saved to the Briefs database only and never go on a shared page, Slack or email, and are not copied into Private Notes.
7. **Evidence suggestions.** Run `uv run em person evidence list --person <ID> --status suggested --json`. If it returns entries, add one line "N new evidence suggestions" with N the number of entries, and point to `em-person-evidence`. Do not list them. With none, add nothing.

## Manager 1:1 brief

1. **Commitments both ways.** Open Action Items with source type manager 1:1: what Bryan owes the manager and what the manager owes Bryan.
2. **Team highlights.** `uv run em query --last 2 --json` (add `--team <KEY>`) for the team's metrics; report only metrics whose rows carry a signal in the latest period, and the current DORA bands, exactly as returned. Retro tickets: from Linear (label from `retro.label`), those still open after 2 retros are marked stale (the same rule as the retro brief); other open ones are listed as open, with no overdue judgment. Bryan's overdue and manager-owned overdue items come from `uv run em nudges due` (see Risks).
3. **Wins.** Linear projects completed since the date of the last manager 1:1 (the last manager 1:1 row in Captured Meetings or Private Notes). List titles and completion dates as Linear gives them.
4. **Risks.** Open signals from `uv run em query`. Overdue items: load the open Action Items to a temp JSON file as an array (id, title, owner_kind, person_id, source_type, source_event, due, status, created, last_nudged), run `uv run em nudges due --items <file> --today <date> --json` and list the items it returns as `bryan_owned` and `manager_owned`; never judge overdue yourself.

## Retro brief

1. **Last retro's tickets.** From the most recent Retro Summaries page, its ticket links with their current Linear status. A ticket still open after 2 retros (it was in the summary 2 retros ago and is open now) is marked stale.
2. **Recurring themes.** From the last `recurring_theme_window` Retro Summaries: a theme counts as recurring if it appears in at least `recurring_theme_min` of them. List each recurring theme and the retro dates it appeared in. Count appearances by listing them, not by estimating.
3. **Related metrics.** For each recurring theme that has an entry in `theme_metric_areas`, run `uv run em query <metric> --last 4 --json` for that metric area and quote the rows as returned. Themes with no entry get no metrics.

## Save

Create one page in the Briefs database: Date (today, from the run's date), Kind (`prep_report_1on1`, `prep_manager_1on1` or `prep_retro`), Meeting event id. If a brief already exists for that event id and date, replace it instead of adding a second. Return the page link. Never copy notes or transcripts into the brief: use extracted items, short observations and evidence quotes of at most 200 characters.

## Rules

- A brief is for Bryan only. Do not write it to the shared 1:1 page, and do not send it.
- Do not show another person's items or notes in a brief.
- If a source is empty, write "none" for that part; do not invent content.

## Privacy rules

1. Before reading a shared 1:1 page, verify that it is a row of that person's configured `person_one_on_one_dbs` database and that this database's parent is that person's configured `person_parent_pages` entry (never rely on a Person property). Write nothing to shared pages from this skill.
2. Private Notes, observations and briefs are never written to shared pages, Slack (except Bryan's DM to himself) or email.
3. Notes or transcripts are never copied anywhere. Only extracted items and short evidence quotes (max 200 characters) are stored, in Bryan's private Notion.
4. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo. Keep temp files out of the code repo and delete them when done.
