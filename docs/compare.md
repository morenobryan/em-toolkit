# Cross-team comparison

Project 6 compares Bryan's team with the company and builds a page for the VP. This page says what the numbers mean, what is stored and what is never shown. Set it up with `em-compare-setup`; ask questions with `em-compare`.

## What it shows

For each compared metric, the report gives:

- our own value;
- the **company range**: the P25 to P75 of the comparison teams' values (the middle half), plus their median, over the last `window_weeks` closed weeks (12 by default);
- `n_teams`, the number of teams behind the range;
- a position: `within`, `better` or `worse`, where better and worse follow the metric's direction (from `config/health.yaml`; `estimation.signal_strength` is higher-is-better);
- our own trend over 4 weeks, next to the company median's trend where there is one.

The metrics are throughput per engineer, cycle time, DORA deploy frequency, change failure rate and recovery time, say/do, velocity stability, estimation signal strength, and PR time to first review and to merge. Raw story points are never compared.

## What "company range" means

It is the range of the other teams. Our team is left out of its own range. "Company range = middle half of N teams measured the same way": a quarter of those teams sit below it and a quarter above. It is not a target and not an average. It is shown only with the number of teams behind it and the weeks it covers.

- **Too few teams.** With fewer than `min_teams` teams (5 by default) the metric shows "fewer than 5 teams to compare" and no range.
- **Ties.** If every team has the same value, P25 equals P75. A value equal to a bound counts as `within`.
- **Not comparable.** If our own team cannot be measured the same way for a metric (no cycles, an unconfirmed config section), our value is shown with the position `not_comparable` and the text "not measured the same way".
- **Direction of gaps.** A gap is a metric whose position is `worse`. The learning view lists up to 5, ordered by the distance outside the range in units of the range width, capped at 10 so that a zero-width range cannot dominate. It also lists diverging trends: our own 4-week direction is worse while the company median is flat or better.

## Rounding and display rules

- Company values (range ends, median, top-quarter value) are rounded to 2 significant figures, for example "2.6 to 4.1 days". With few teams the P25, median and P75 are real teams' values, and rounding keeps them from being read back exactly.
- The position is judged with our unrounded value against the rounded bounds that are displayed (inclusive), so what the VP sees always agrees with the word "within", "better" or "worse".
- On the VP page our own value is shown to 3 significant figures, with its unit, instead of a long raw float.
- Only the range ends and the median are ever shown. Never a minimum, a maximum or a list of values.
- The VP footer reads exactly: "Company range = middle half of N teams measured the same way. Teams are not named."
- Cycle metrics (say/do, velocity stability) have no company trend. Their values are per cycle, and cycles of different teams do not line up in weeks, so no cross-team median is computed over them. Our own trend still shows.

## Why teams are never named

The point is "are we in line?", not a league table. No output shows another team's name, value, minimum or maximum, and a range built from too few teams is not shown at all, because a single team could be read off it.

- Teams are stored under neutral keys (`t1`, `t2`, and so on). An optional `label` for Bryan's own reference lives only in `compare.yaml` and appears only in `em compare show-config`. `em compare status --json` is the label-free view the schedule and skills use: it prints only `enabled`, `approved_on`, the VP page URL and republish mode, the team count and whether focus lines are set.
- The other team's stored config uses the neutral key as its Linear team key too. The real key is looked up at sync time when needed (for shared-repo attribution), used in memory, and rewritten to the neutral key before anything is stored.
- Only the VP page's own team name is shown, and that is ours.

## Eligibility: who counts in which range

A team is left out of a metric's range when it lacks what the metric needs. It then does not count toward `min_teams` for that metric, and `n_teams` counts only the teams that were included.

- A metric that depends on a config section still marked `needs_review` leaves that team out. In `em-compare-setup`, Bryan confirms the sections he knows with `em compare confirm`, and the team then counts.
- No cycles leaves a team out of say/do and velocity stability. No estimates leaves it out of estimation signal strength. No readable Linear leaves it out of the Linear metrics.
- Change failure rate and recovery time need a confirmed incident label.
- A team needs data in at least 6 of the 12 weeks (`min_weeks_with_data`) for a metric, or it is left out of that metric.
- **GitHub-only teams** (Linear not readable) are compared on the GitHub metrics only: PR time to first review and to merge, and deploy frequency. Change failure rate and recovery time stay out, since they need an incident label.
- **Shared repos.** In a repo the team does not own alone, a PR or deploy counts for that team only through Linear-key attribution. A GitHub-only team whose repos are shared is left out of the PR and DORA metrics. A team in a shared repo is also left out of recovery time, because a foreign deploy could end an incident early. A repo-level DORA value never goes into a team range.
- Repos whose attribution is by `author` list or `paths` are unsupported for comparison teams. The sync reports it instead of guessing.

## Headcount

Throughput is per engineer, so each comparison team needs a headcount. For each week it is the larger of two counts: the distinct people who completed an issue in that Linear team, and the distinct authors of PRs attributed to that team. Reviewers are not counted, since in shared repos they are often from other teams. No attempt is made to match a Linear user with a GitHub login. The result is smoothed over 4 weeks. Our own team uses its real team config.

## What is stored

Comparison data goes in the data repo under `<data>/compare/<key>/`, separate from our own data, and keeps only what the metrics need. Never titles, bodies, comments, names or emails.

- **People** are opaque ids. A GitHub login is stored as `gh:` plus the first 12 hex characters of its SHA-256 hash, so it can be counted but not read. This is **pseudonymous, not anonymous**: someone who tries every known login could match them, so the data stays in the data repo and is never shown. Logins ending in `[bot]` are kept as they are, since bots are not people.
- **Branch names** are reduced to the hotfix prefix they match from the team's incident config, or an empty value. Branch names often carry ticket titles, so nothing else is kept.
- **Issue labels** are limited to an allowlist: the team's work-type and incident labels. All other labels are dropped. PR labels are reduced to the configured hotfix labels.
- **Linear keys** are rewritten from the real team prefix to the neutral key.
- Issue titles, descriptions, creators, parents, priorities and PR file lists are dropped.

## The VP page

`em compare build-vp --out <file>` writes one self-contained HTML page: header with "data as of" and the window, a row per metric (our value, the company range, `n_teams`, the position word and the trend), an optional "What we're working on" box from `em compare set-focus`, and the footer above. It follows the dashboard's conventions: escaped text, no external resources, the staleness banner.

It leaves out per-person data, Project 5 signals, evidence and packets, health-check ratings, `wellbeing.after_hours_share`, follow-through item text and any other team's identity.

`em-compare-setup` publishes it once as a private artifact with no runtime capabilities and records the URL with `em compare set-url`. Bryan shares the link with the VP himself. The sync schedule then rebuilds and republishes it after the other steps, unless the build failed or is empty, the URL is not set, or the republish mode is `manual`.

## The learning view

When comparison is on and has data, `em dashboard build` adds a section to the private dashboard: the biggest gaps, each with our value, the range, the top-quarter value as a number (never a team), a plain reason and a practice pointer, plus diverging trends. All text comes from fixed templates in `em.compare.practices`; Claude writes none of it. Gaps are context next to "Address first" and never change a colour.

If the comparison config is broken or invalid, `em dashboard build` still succeeds. It leaves the learning section out and prints one warning line to stderr. The dashboard is a core output and comparison is optional.

## The approval gate

Comparison reads other teams' Linear and GitHub data, so it stays off until access and approval from HR and, where one applies, the works council (Betriebsrat) are confirmed.

- `em compare enable --approved-on <date> --note "<who approved it and how>"` turns it on. A model check rejects `enabled: true` without both values, also in a hand-edited file.
- `em compare add-team` refuses before approval, before any Linear or GitHub call.
- While it is off, `sync`, `snapshot` and `report` return status `disabled` with the reason "Cross-team comparison is off until access and approval are confirmed", and nothing is synced. The VP page shows only our own values, and the learning view is hidden.
- `em compare disable` turns it off again. The approval record and stored data stay, and the VP page drops the ranges on its next build.
- `em compare remove-team <key>` deletes that team's stored data and its config entry, and the next snapshot excludes it.

## Commands

`em compare` has `enable`, `disable`, `add-team`, `confirm`, `remove-team`, `set-focus`, `set-url`, `set-republish`, `status`, `show-config`, `sync`, `snapshot`, `report` and `build-vp`. Run them as `uv run em compare <command>`. `uv run em compare report --json` is the report that `em-compare` answers from, and `uv run em compare status --json` is the label-free status.
