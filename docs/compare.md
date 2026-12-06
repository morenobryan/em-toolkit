# Cross-team comparison

Project 6 compares Bryan's team with the company and builds a page for the VP. This page says what the numbers mean, what is stored and what is never shown. Set it up with `em-compare-setup`; ask questions with `em-compare`.

## What it shows

For each compared metric, the report gives:

- our own value;
- the **company range**: the P25 to P75 of the comparison teams' values (the middle half), plus their median, over the last `window_weeks` closed weeks (12 by default);
- `n_teams`, the number of teams behind the range;
- a position: `within`, `better` or `worse`, where better and worse follow the metric's direction (from `config/health.yaml`; `estimation.signal_strength` is higher-is-better);
- our own trend over 4 weeks, next to the company median's trend where there is one;
- "company data as of": the oldest last successful sync among the teams in the ranges;
- a count of teams left out because their stored data could not be read ("1 team excluded (data error)"). Which team, and why, is never shown.

The metrics are throughput per engineer, cycle time, DORA deploy frequency, change failure rate and recovery time, say/do, velocity stability, estimation signal strength, and PR time to first review and to merge. Raw story points are never compared.

## What "company range" means

It is the range of the other teams. Our team is left out of its own range. "Company range = middle half of N teams measured the same way": a quarter of those teams sit below it and a quarter above. It is not a target and not an average. It is shown only with the number of teams behind it and the weeks it covers.

- **Too few teams.** With fewer than `min_teams` teams the metric shows "fewer than 5 teams to compare" and no range. `min_teams` is 5 by default and can never be set lower: with fewer than 5 teams, single teams' values could be recovered.
- **A team whose data cannot be read** (a corrupt `team.yaml`, a Linear state its config does not know) is left out of every range and counted in "N teams excluded (data error)". It never breaks the report, the VP page or the dashboard.
- **Ties.** If every team has the same value, P25 equals P75. A value equal to a bound counts as `within`.
- **Not comparable.** If our own team cannot be measured the same way for a metric (no cycles, an unconfirmed config section), our value is shown with the position `not_comparable` and the text "not measured the same way".
- **Direction of gaps.** A gap is a metric whose position is `worse`. The learning view lists up to 5, ordered by the distance outside the range in units of the range width, capped at 10 so that a zero-width range cannot dominate. It also lists diverging trends: our own 4-week direction is worse while the company median is flat or better.

## Rounding and display rules

- Company values (range ends, median, top-quarter value) are rounded to 2 significant figures, for example "2.6 to 4.1 days". With few teams the P25, median and P75 are real teams' values, and rounding keeps them from being read back exactly.
- The position is judged with our value rounded the same way (2 significant figures) against the rounded bounds that are displayed, inclusive. So teams with the same value are always `within`, and a value that reads the same as a bound is never called better or worse. The gap size uses the same rounded value. The cost: a value up to half a 2-significant-figure step outside the true range can read as `within`.
- On the VP page and in the learning view our own value is shown to 3 significant figures, with its unit, instead of a long raw float. Fractions are shown as percentages with the same significant figures ("83.3%" for ours, "60–80%" for the range).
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
- **GitHub-only comparison teams are not supported yet.** `em compare add-team` needs a Linear team that our token can read (spec Goal 4 is deferred). If a team's Linear sync later fails, that team is measured as GitHub-only until it works again: it counts for PR time to first review and to merge, and deploy frequency, where its repos are not shared. Change failure rate and recovery time stay out, since they need an incident label.
- **Shared repos.** In a repo the team does not own alone, a PR or deploy counts for that team only through Linear-key attribution. A GitHub-only team whose repos are shared is left out of the PR and DORA metrics. A team in a shared repo is also left out of recovery time, because a foreign deploy could end an incident early. A repo-level DORA value never goes into a team range.
- Repos whose attribution is by `author` list or `paths` are unsupported for comparison teams. The sync reports it instead of guessing.

## Headcount

Throughput is per engineer, so each comparison team needs a headcount. For each week it is the larger of two counts: the distinct people who completed an issue in that Linear team, and the distinct authors of PRs attributed to that team. Reviewers are not counted, since in shared repos they are often from other teams. No attempt is made to match a Linear user with a GitHub login. The result is smoothed over 4 weeks. In the comparison, our own throughput per engineer uses the same headcount, counted on our real team config, so all teams are measured alike. The private dashboard keeps its own throughput per engineer, from the people in our team config.

## What is stored

Comparison data goes in the data repo under `<data>/compare/<key>/`, separate from our own data, and keeps only what the metrics need. Never titles, bodies, comments, names or emails.

- **People** are opaque ids. A GitHub login is stored as `gh:` plus the first 12 hex characters of HMAC-SHA256 of the lower-cased login, keyed with a per-install secret. The secret lives outside both repos, at `~/.config/em/compare-secret` (or in `$EM_COMPARE_SECRET` when that is set). It is created on first use with 32 random bytes and file mode 0600, and never logged. Without the secret, trying every known login does not match the ids. The ids are still **pseudonymous, not anonymous**, so the data stays in the data repo and is never shown. Logins ending in `[bot]` are kept as they are, since bots are not people. A Linear user id (an issue's assignee and the assignee changes in its history) is stored the same way, as `ln:` plus the first 12 hex characters of HMAC-SHA256 of the id with the same secret. A comparison store synced before this holds raw Linear ids until `uv run em compare sync --full-history` rewrites it.
- **Losing the secret** changes every id from then on. Headcount heals by itself once the window has moved past the old ids. `uv run em compare sync --full-history` rewrites everything at once.
- **Branch names** are reduced to the hotfix prefix they match from the team's incident config, or an empty value. Branch names often carry ticket titles, so nothing else is kept.
- **Issue labels** are limited to an allowlist: the team's work-type and incident labels. All other labels are dropped. PR labels are reduced to the configured hotfix labels.
- **Linear keys** are rewritten from the real team prefix to the neutral key.
- Issue titles, descriptions, creators, parents, priorities and PR file lists are dropped.
- **Labels edited after the first sync.** Issue labels are filtered when they are stored, so a label added to a team's `team.yaml` later is missing from issues already synced. Run `uv run em compare sync --full-history` once: it ignores the stored cursors and refetches the whole backfill window.
- **History.** The sync fetches the window plus the longest trailing window a compared metric reads (estimation weeks, or velocity cycles times the cycle length), from the catalogue settings: about 10 months with the defaults.
- **Repos.** A team is measured on exactly the repos given to `add-team` (`--repo`, `--shared-repo`). A given repo that detection did not find gets a default config marked `needs_review`; a detected repo that was not given is not measured.
- **Sync output** shows each failure only as a category (`auth`, `not_found`, `rate_limit`, `unsupported_attribution`, `config`, `payload` or `other`), never the raw text, which can name a repo. `--detail` adds the raw text; only `em-compare-setup` uses it, with Bryan present, and the schedule never does.

## The VP page

`em compare build-vp --out <file>` writes one self-contained HTML page: header with "data as of", "company data as of" and the window, a row per metric (our value, the company range, `n_teams`, the position word, and our trend arrow next to the company median's arrow: "Arrows = our trend / company trend"), the count of teams excluded for a data error if there are any, an optional "What we're working on" box from `em compare set-focus`, and the footer above. It follows the dashboard's conventions: escaped text, no external resources except the one Google Fonts stylesheet (the page reads the same with the system-font fallback), the staleness banner.

It leaves out per-person data, Project 5 signals, evidence and packets, health-check ratings, `wellbeing.after_hours_share`, follow-through item text and any other team's identity.

`em-compare-setup` publishes it once as a private artifact with no runtime capabilities and records the URL with `em compare set-url`. Bryan shares the link with the VP himself. The sync schedule then rebuilds and republishes it after the other steps, unless the build failed or is empty, the URL is not set, or the republish mode is `manual`.

## The learning view

When comparison is on and has data, `em dashboard build` adds a section to the private dashboard: a table of the compared metrics with our value, the company range, `n_teams` and the position, for the window; the biggest gaps, each with our value, the range, "top-quarter teams: <value>" as a number (never a team), a plain reason and a practice pointer; and the diverging trends. It uses the VP page's labels and units, so fractions show as percentages. All text comes from fixed templates in `em.compare.practices`; Claude writes none of it. Gaps are context next to "Address first" and never change a colour.

If the comparison config is broken or invalid, or anything else in the comparison fails, `em dashboard build` still succeeds. It leaves the learning section out and prints one warning line to stderr. The dashboard is a core output and comparison is optional.

## Reuse of the day's snapshot

`em compare snapshot` always computes every team fresh and stores the result with fixed words only: our values, the rounded company range, the number of excluded teams, the two data dates, the gaps and diverging lists, and a short digest of the inputs. `em compare report`, `em compare build-vp` and the dashboard's learning view reuse that snapshot instead of computing any team, as long as it is from today in the team's timezone, comparison is on and approved, and the digest still matches. The digest covers the label-free compare settings (`window_weeks`, `min_teams`, `min_weeks_with_data`, and each team's key, Linear team, repos, shared repos and confirmed sections, never the labels), our team config, `metrics.yaml` and `health.yaml`, the after-hours window, the holidays, each comparison team's `team.yaml`, and a snapshot format version. Only the digest is stored. Otherwise they compute as before. A reused report is identical to a fresh computation over the data as of the snapshot; data synced since then shows up at the next snapshot, which the schedule writes every run. `em compare report --fresh` forces a recomputation. Snapshots written before this existed are not reused.

## The approval gate

Comparison reads other teams' Linear and GitHub data, so it stays off until access and approval from HR and, where one applies, the works council (Betriebsrat) are confirmed.

- `em compare enable --approved-on <date> --note "<who approved it and how>"` turns it on. A model check rejects `enabled: true` without both values, also in a hand-edited file.
- `em compare add-team` refuses before approval, before any Linear or GitHub call. It stores the resolved Linear team id, and refuses our own team.
- While it is off, `sync`, `snapshot` and `report` return status `disabled` with the reason "Cross-team comparison is off until access and approval are confirmed", and nothing is synced. The VP page shows only our own values, and the learning view is hidden.
- `em compare disable` turns it off again. The approval record and stored data stay, and the VP page drops the ranges on its next build.
- `em compare remove-team <key>` deletes that team's stored data and its config entry, and the next snapshot excludes it.

## Commands

`em compare` has `enable`, `disable`, `add-team`, `confirm`, `remove-team`, `set-focus`, `set-url`, `set-republish`, `status`, `show-config`, `sync`, `snapshot`, `report` and `build-vp`. Run them as `uv run em compare <command>`. `uv run em compare report --json` is the report that `em-compare` answers from, and `uv run em compare status --json` is the label-free status.
