# EM Toolkit — Project 6: Cross-team comparison

Status: draft for Bryan's approval · Date: 2026-11-28 · Owner: Bryan (Engineering Manager)
Builds on Projects 1–5. The relevant specs are `2026-11-24-foundation-design.md` (the cross-team-safe set in §10) and `2026-11-25-health-dashboard-design.md`. All five projects are merged.

## 1. Intent

Bryan wants two things.

1. **Show his team's metrics to his VP** on a shared page that stays current.
2. **Learn how to make the team better, and what needs attention,** by seeing where the team sits against the rest of the company.

Every comparison is **his team against the company range**. No other team is ever named, in his view or the VP's (Bryan's choice). This answers "are we in line?" without building a league table or embarrassing a peer manager in front of the VP.

## 2. Goals

1. **Company ranges.** For each comparison-safe metric, `em` computes the company's typical range (P25–P75) across the comparison teams. The teams are synced read-only from Linear and GitHub and measured with the same engine and definitions as Bryan's team (approach A, Bryan's choice).
2. **The VP page.** A shared claude.ai page, refreshed by the existing sync schedule (Bryan's choice). For each area it shows:
   - the team's value for each metric;
   - the company range, plus how many teams that range is based on;
   - a plain within / above / below position, with "better" and "worse" marked by the metric's direction;
   - the trend.

   It contains team-level data only.
3. **The learning view.** A new section in Bryan's private dashboard, listing the biggest gaps: the metrics where the team sits furthest outside the range in the worse direction. Each gap comes with:
   - a plain-language reason it matters;
   - what the top-quarter teams' value looks like, as a number, never as a team;
   - a short pointer to the practice behind it, from a fixed text set in code.

   This view also flags any metric where the team is moving the wrong way while the company median isn't.
4. **A GitHub-only fallback.** A team whose Linear isn't readable is compared on its GitHub-based metrics only, and the output says so.

## 3. Non-goals

- Naming, ranking or showing any other team's values, anywhere.
- Anything per person. Project 5 data never appears here.
- Changing the dashboard's colour rules. Gaps are context next to "Address first", not a colour input.
- Comparing raw story points. They're excluded by definition (Project 1).
- Writing to other teams' tools.

## 4. Anti-goals (failure even if it works)

- **A league table** of teams, or any output from which a specific other team's number can be read off. This includes ranges built from too few teams (§7.3).
- **Mismatched comparisons:** a comparison across different definitions, for example a team without cycles compared on say/do, or a team without estimates compared on estimation strength.
- **Hidden data quality:** a range presented without the number of teams behind it, or without the date range it covers.
- **Leaks to the VP page:** per-person data, Project 5 evidence or signals, private notes, or health-check ratings (§7.5).
- **Judgement wording:** a gap described as a judgement ("the team is slow") rather than a fact plus context.

## 5. Constraints (decided)

| Topic | Decision |
|---|---|
| Approach | A: other teams synced read-only and measured the same way (Bryan picked A) |
| Comparison shape | Bryan's team against the company range; no other team named (Bryan) |
| VP delivery | A shared page that stays current, refreshed by the schedule (Bryan) |
| Metrics | Project 1's cross-team-safe set (§7.2) |
| Approval | Off until Bryan records an approval date and note, like Project 5 peers (Bryan) |
| Storage | Comparison data goes in a separate store root, `<data>/compare/`, minimised to what the metrics need. It lives in the data repo, in the employer org. |
| Determinism | Ranges, positions, gaps and practice pointers all come from `em` code. Claude only publishes. |

## 6. Approaches considered (Bryan picked A)

- **A. Sync other teams read-only and compute the same metrics.** *Chosen.* This compares the same things measured the same way, and reuses the existing engine. It needs read access and more sync volume.
- **B. GitHub-only comparison plus DORA industry bands.** This is lighter, but it can't compare cycle time, throughput or say/do. It is kept as the fallback for a team whose Linear isn't readable.
- **C. Other managers export team-level numbers.** This is the most respectful option, but it depends on adoption, so in practice it would be empty for months.

## 7. Design

### 7.1 Configuration and sync

**Approval gate (Bryan's choice).**
- Comparison is **off** until Bryan runs `em compare enable --approved-on DATE --note TEXT`.
- A model validator rejects `enabled: true` without both values, on every path: CLI and hand-edited file, the same as Project 5 peers.
- While it is off:
  - `em compare sync`, `snapshot` and `report` return `status: "disabled"` with the reason "Cross-team comparison is off until access and approval are confirmed".
  - Nothing is synced.
  - The VP page shows only our team's own values, with no company ranges.
  - The learning view is hidden.
- `em compare disable` turns it off again and keeps the approval record.

**Comparison config** lives in `<data>/config/compare.yaml`, written through `em compare` commands (P3 pattern):

- `teams`: a list of `{key, linear_team_id?, repos: [...]}`. The key is a neutral id such as `t1`, `t2` and so on. It is never displayed, and never the team's real name.
- `min_teams`, default 5.
- `window_weeks`, default 12, for ranges.
- `vp_page`: `{artifact_url, republish: auto|manual}`.

**Sync.** `em compare sync` reads each comparison team read-only into `JsonlStore(<data>/compare/<key>/)`.

- It reuses Project 5's explicit-sync helper (`pipeline.sync_explicit`) and its minimisation.
- It keeps only the fields the comparison metrics need. No titles, bodies or comments are kept.
- Person identities are kept only as opaque ids, used to count headcount.

**Measurement config per team (my call).**
- `em compare add-team` runs Project 1's `detect` for that team and stores a full team config, without people, under `<data>/compare/<key>/team.yaml`.
- Any metric that depends on a section still marked `needs_review` leaves that team out of its range. A guessed setting must never create a mismatched comparison.
- In `em-compare-setup`, Bryan can confirm sections he knows (deploy source, incident label), and the team then counts for those metrics.
- Sync and minimisation keep what the confirmed metrics need: cycles, labels, relations, Linear keys, merge SHAs, revert links, head refs, and deploys for the configured deploy source. Titles, bodies, comments and names are never kept.

**Shared repos (my call).**
- In a repo that isn't solely the comparison team's, a PR or deploy counts for that team only through Linear-key attribution. Author lists and path globs aren't stored.
- A GitHub-only team in a shared repo is left out of the PR and DORA metrics.
- A repo-level DORA value never goes into a team range.

**Change failure rate and recovery time (my call).** A team counts only if its incident source is configured (a confirmed incident label). Otherwise it's left out of those two ranges.

**Headcount (my call).** A comparison team's effective engineers per week is the larger of two counts that week:

- distinct people who completed an issue in that Linear team;
- distinct authors of PRs attributed to that team.

Reviewers are not counted, since in shared repos they're often outside the team. Neither count tries to join a Linear user to a GitHub login. The figure is smoothed over 4 weeks. Bryan's own team uses its real team config (Project 1).

### 7.2 Metrics compared

The comparison metrics are Project 1's cross-team-safe set, each over the last `window_weeks` closed weeks:

| Area | Metric | Needs |
|---|---|---|
| Delivery | throughput per effective engineer per week; cycle time (median) | Linear |
| Reliability | DORA deploy frequency, change failure rate, recovery time | GitHub, and the team's deploy source |
| Planning | say/do; velocity stability (CV) | Linear with cycles |
| Estimation | estimation signal strength (Spearman) | Linear with estimates |
| Developer experience | PR time to first review; PR time to merge | GitHub |

- A team is left out of a metric's range when it lacks what that metric needs: no cycles, no estimates, no deploy source, or Linear not readable. The range then reports `n_teams` only for the teams that were included.
- Bryan's team gets the same treatment.

### 7.3 Ranges and positions

**Range.** For each metric, the range is the P25 to P75 of the comparison teams' values, plus the median. Bryan's team is **excluded** from its own comparison range, so the comparison is against everyone else.

**Too few teams.** With fewer than `min_teams` teams (default 5), the metric's status is `not_enough_teams`, with the text "fewer than 5 teams to compare". No range is shown.

**Position.** Each metric gets one of three positions:
- `within` the P25–P75 range;
- `better`, meaning outside the range in the good direction for that metric;
- `worse`, meaning outside the range in the bad direction.

**Trend.** The team's own 4-week direction, shown next to the company median's direction over the same weeks.

**No single team can be read off.** The VP page and learning view show only the range ends and the median, never min or max, never a list of values. They show `n_teams` only when it is at least `min_teams`.

**Rounding (my call).** With few teams, P25, the median and P75 are actual teams' values. So all displayed company values (range ends, median, top-quarter value) are rounded to 2 significant figures, for example "2.6–4.1 days". Our own value is shown unrounded.

### 7.4 The learning view (private dashboard section)

The learning view is a section of the existing dashboard page, so it is private to Bryan. It contains:

- **Biggest gaps.** Up to 5 `worse` metrics, ordered by distance outside the range in units of the range width. Each one shows:
  - the team's value;
  - the range;
  - "top-quarter teams: <P25 or P75 value>";
  - one line on why it matters;
  - a practice pointer from a fixed text set in `em.compare.practices`. For example, for PR time to first review: "Teams in the top quarter usually agree a review rota or a same-day review norm."
- **Diverging trends.** Metrics where the team is getting worse over 4 weeks while the company median is flat or improving.
- **Text rules.** All text comes from code templates. Claude never writes interpretation here.

### 7.5 The VP page

`em compare build-vp --out FILE [--json]` produces one self-contained HTML page. It uses the same rendering conventions as the dashboard:

- escaped text;
- no external resources;
- the Project 3 staleness banner, including the inline script.

**What it shows:**
- a header with the team name, "data as of", and the window weeks;
- per area, a row per metric: our value, the company range, `n_teams`, the position word and the trend arrow;
- a short "What we're working on" box. This is optional. It is filled from `vp_page.focus`, a few lines Bryan sets with `em compare set-focus`, and it is empty by default;
- a footer note: "Company range = middle half of N teams measured the same way. Teams are not named."

**Excluded by design:** per-person data; Project 5 signals, evidence and packets; follow-through counts with item text; health-check ratings; wellbeing after-hours share (my call: team-sensitive); and any other team's identity.

**Publishing:**
- `em-compare-setup` publishes it once as a private artifact and records the URL. Bryan then shares that link with the VP himself.
- The sync schedule rebuilds and republishes it after the dashboard, with the same guards: a failed build skips the republish, and a null URL or manual mode skips it with a note.

### 7.6 Skills and schedule

- **`em-compare-setup`:**
  - add comparison teams (`em compare add-team --linear-team ID --repo owner/repo ...`, which assigns neutral keys);
  - test read access;
  - publish the VP page;
  - explain that other teams are never named.
- **`em-compare`:** answers questions ("how do we compare on review time?") from `em compare report --json` only, and never names or ranks teams.
- **Sync schedule, after the dashboard steps:**
  1. `em compare sync`
  2. `em compare snapshot` (writes the range rows)
  3. `em compare build-vp`
  4. the guarded republish

  The sync never writes to Linear or Notion and never sends messages.
- **Dashboard:** `em dashboard build` adds the learning-view section when comparison data exists.

## 8. Privacy rules

1. Comparison teams are stored under neutral keys. Their names appear only in `compare.yaml`, as an optional `label` for Bryan's own reference, and never in any output.
2. Comparison data is used only to compute ranges. No output shows another team's value, minimum, maximum or identity.
3. The VP page is team-level only, and it excludes the items listed in §7.5.
4. People in comparison teams are kept only as opaque ids, for headcount.

## 9. Testing

- **Unit tests:**
  - headcount estimate;
  - metric eligibility per team (no cycles, no estimates, Linear unreadable gives GitHub-only);
  - the range excludes our own team;
  - the `min_teams` gate;
  - position and direction;
  - gap ordering;
  - trend divergence.
- **Privacy tests:** with planted comparison-team labels, repo names and values, nothing appears in the VP page, the report JSON or the learning view. No Project 5 data appears on the VP page.
- **Page snapshot test** for the VP page.
- **Skill lint tests,** as before.

## 10. Calls I made (Bryan to check)

1. The range is the middle half (P25–P75) of the other teams, at least 5 teams, over 12 weeks. Our team is left out of its own range.
2. Comparison-team headcount comes from active contributors.
3. The VP page leaves out health-check ratings, after-hours share and follow-through item text.
4. Learning view: up to 5 gaps, practice pointers from a fixed text set, plus diverging trends.
5. An optional "What we're working on" box that Bryan fills in.
6. Comparison teams get neutral keys, with optional private labels.
7. Each comparison team's measurement config is auto-detected. Metrics that depend on unconfirmed sections leave that team out until Bryan confirms them.
8. In shared repos only Linear-key attribution is used. GitHub-only teams there are left out of PR and DORA metrics, and repo-level DORA is never mixed into a range.
9. Change failure rate and recovery time only count teams with a confirmed incident label.
10. Headcount is the larger of the Linear completers and the attributed PR authors each week. Reviewers aren't counted and no identity join is attempted.
11. Displayed company values are rounded to 2 significant figures.

## 11. Left to the builder

- Exact config and record shapes.
- The page layout within §7.5.
- The practice-pointer wording, which must be factual and non-judgemental.
- How to reuse the Project 1 compute engine for comparison teams.
