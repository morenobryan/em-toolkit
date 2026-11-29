# Person signals

Private facts for Bryan's 1:1 prep and calibration. They are questions to ask, never verdicts. Everything here lives in the private data repo or Bryan's private Notion Briefs database, and never on a shared page, in Slack, in email or on a claude.ai page.

## What each signal means

**Stuck work.** An open issue that has been in progress longer than the team's P85 cycle time for that estimate. "Long" is only that. When a size has fewer than 8 completed samples, the team's overall P85 is used and the line says "(all sizes)". It does not say the person is slow or that the work is at fault: big or unclear work is often just long. Time in progress runs from the later of the start and the latest assignment to the person, so a ticket handed over yesterday is not long for its new owner (the line then says "assigned to them on <date>; in progress since <date>"). The person's full days off are not counted as time in progress; half days are, and show as context.

**Long and quiet.** Long, plus no movement by the assignee for at least 3 working days. "Quiet" counts only the person's own activity. Cycle rollovers, bots and other people's edits do not count. Review requests are not counted either, because the data has no requester, so the signal cannot tell that someone is waiting on a review request. A linked pull request's last update does count, and GitHub also moves that time when someone else comments on, reviews or requests a review on the pull request, so quiet can be understated (an issue can look less quiet than it is), never overstated. Where the data cannot say who moved an issue last, the answer is "last attributable movement unknown", never "quiet". Quiet days count only up to the last Linear and GitHub sync, and when that sync is more than 1 working day old the level stays "long" ("data last synced <date>") and the quiet days are unknown (null, "quiet days unknown"), never a count. When any quiet day has no known time-off data (no calendar or HR coverage, no manual record that week), the level stays "long" too ("time off not known for this period"): the person may have been on leave that nobody entered.

**Comment data.** Comments are one source of movement. Whether the sync keeps comment records fresh can only be checked against live data, so after the first live sync run `uv run em person stuck` and compare any issue marked "no comment data" with Linear. If Linear shows recent comments there, comment records are missing and quiet days rest on history and pull requests only.

**Waiting.** Work in a state the team workflow maps to the `waiting` category (for example "In Review"), or in a state you named in `stuck.waiting_states` (for example "Blocked"). It is shown as context ("In review for 6 working days") and never as stuck. It carries no question.

**Slipping output.** A sustained drop against the person's own normal. It needs at least 12 closed weeks of baseline after ramp-up or after a role change. It fires only when the median of the last 4 weeks is at least 30% below the baseline median, and either an XmR rule from Project 1 fires or at least 3 of the 4 weeks are below the baseline's lower quartile, and at least 3 of the 4 weeks have known availability. Weeks with availability under 0.4 (time off, part-time, holidays) are left out, and at least 3 of the 4 weeks must be both kept and known, or there is nothing to judge ("not enough available weeks in the window to judge"). A week counts only when the last Linear and GitHub sync covers it; otherwise the status is `stale_data` ("Linear/GitHub data last synced <date>"). It uses one series: items, or points when estimates are configured and planning picks points. It says output is lower than usual, not why. Time off you have not entered, a project switch, mentoring, incidents and reviews are all invisible to it.

**Suggested questions.** Fixed wording from a template set in code. Claude quotes them and does not write its own.

## Fairness rules

- Never rank people. Nothing outputs an ordered list of people by any measure.
- No signal for anyone inside their ramp-up period, for anyone who is not a team member, or for someone with no Linear or GitHub mapping.
- Signals are questions for a conversation. Never label anyone a low performer, disengaged or anything similar, and never use a signal alone for a decision about pay, level or performance.
- Signals are not recorded or counted anywhere; they are computed when you prepare.
- Output is not a person's value. The evidence log is what carries calibration.

## Evidence sources

Finders only suggest. Nothing counts until Bryan accepts it, and a dismissed entry never comes back. An accepted entry survives later changes in Linear.

- `linear_project_lead`: projects the person led.
- `milestones`: project milestones they owned.
- `incidents`: incidents they handled, found through the incident label.
- `cross_team_reviews`: reviews across team boundaries.
- `design_docs`: design docs found by the sync schedule in your configured locations (read-only, through Notion or Drive).
- `manual`: what Bryan states himself (lands accepted) and "impact" items captured from 1:1 and retro notes (land suggested).

An entry holds a date, theme (delivery, leadership, collaboration or growth), a title of at most 120 characters and a link, never a quote. Quotes stay in Bryan's private Notion notes.

## Peer-level ranges

Off by default. Every peer command says "Peer comparison is off until access and approval are confirmed" until enabled. To enable them responsibly:

1. Get approval from HR and, where one applies, the works council (Betriebsrat), in writing. Peer data is data about other employees' work.
2. Record levels with `em-person-setup`, then run `uv run em person peers enable --approved-on <date> --note "<who approved it and how>"`.
3. The range is the P25 to P75 of engineers at the same level with at least 8 active weeks in a 26-week window. Only engineers who are not your reports count toward the minimum of 5; below it the result is "not enough peers" and the count is shown only as "fewer than 5", never exactly. Engineers without data are not counted, and reports who are ramping, unmapped or off the team are left out of the range. For one report, the window starts no earlier than their latest level change; with fewer than 8 weeks at the level the result is `not_enough_history_at_level`. Each comparison is labelled with its own date range. Small items for `cycle_time_small` are those estimated 1 to 3. Peers on other teams have no time-off data, so a range with any peer uses every report's unadjusted rate, and the note says so.
4. Peer data lives in its own store (`<data>/peers/`) and is used only for these ranges. No output contains a peer's name, identity or individual value. A report is shown as within, above or below the range, never as a place in a list.

## Retention and forget

Everything is stored in the private data repo. `uv run em person forget <person> --yes` deletes the person's evidence, role changes, time-off coverage, time-off records (including any notes on them) and levels from the current data. Levels are kept by identity, so for someone no longer in the team config pass their identities: `--identity github:<login> --identity linear:<id>`. `uv run em person levels remove <identity>` removes one level on its own. `Person.level` in the team config is not touched by either; it stays until you edit the team config. Imports never bring back evidence dated on or before the forget date. Earlier data-repo history keeps what it held until you rewrite or expire it, so agree a retention period with HR (for example, forget a person when they leave and when calibration for them closes). `uv run em person peers disable` turns peer ranges off and keeps the approval record.
