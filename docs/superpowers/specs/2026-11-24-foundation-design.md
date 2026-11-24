# EM Toolkit — Project 1: Foundation (data, history, metric definitions)

Status: approved · Date: 2026-11-24 · Owner: Bryan (Engineering Manager)

## 1. Context and intent

Bryan is about to take over an engineering team as its Engineering Manager. He wants a set of
Claude skills that take routine management work off his plate:

1. **Foundation** — data collection, history, metric definitions *(this document)*
2. Ceremony follow-up + 1:1 prep (Notion, Docs, Calendar; overdue nudges as drafts he approves)
3. Team health + traffic-light dashboard (per area and overall)
4. Sprint & project planning (capacity, probabilistic forecasts)
5. Early performance signals per person (private to Bryan)
6. Cross-team comparison

Projects 2–6 all read from what this project produces. It must exist first, and it must be
trustworthy: Bryan wants the evaluation to be **as scientific as possible, using industry-standard
methods**. That is the core "why" behind most decisions below — numbers must be reproducible,
defined, auditable, and honest about sample size and data coverage.

He will **inherit** the team, so its Linear habits (estimate scale, cycles, workflow states,
labels) are unknown in advance. The foundation must detect them and let him adjust, not assume
one setup.

## 2. Goals

- Pull GitHub and Linear data on a schedule, incrementally, with a 12-month backfill on first run.
- Keep a durable history so baselines and control limits exist from day one.
- Detect each team's Linear conventions and store them in a reviewable config file.
- Compute a defined catalogue of metrics (DORA, Flow, PR flow, estimation, velocity, forecasts)
  deterministically in code, each with sample size and data coverage attached.
- Apply statistical process control (XmR) so later projects can tell real change from noise.
- Give Bryan skills to set up, run, and ask questions about the data in plain language.
- **Portable across Claude Code and Codex** (confirmed by Bryan): skills use the shared `SKILL.md` format,
  contain no agent-specific tool names, and only call the `em` CLI, which holds all logic. The repo
  ships a Claude plugin manifest and a Codex plugin manifest over the same skill files (Codex reads
  `.agents/skills`). Scheduled runs stay on Claude cloud tasks; Codex is for interactive use.
  Connectors differ: Codex needs its own MCP server config for Linear/Notion/Slack etc.

## 3. Non-goals (for this project)

- The dashboard and traffic-light colour rules (Project 3).
- Ingesting Slack, Calendar, Notion, Gmail, Docs (Projects 2–4 do this via connectors).
- Surveys (DevEx, Westrum, psychological safety, burnout) (Project 3).
- Per-person signals and their interpretation (Project 5). The foundation *stores* per-person
  raw data (assignee, PR author) but computes team-level metrics only.
- Other teams' data (Project 6). The config format supports multiple teams from day one, but only
  Bryan's team(s) are synced.

## 4. Anti-goals (failure even if it "works")

- A number that changes between two runs when the underlying data didn't change.
- Any number computed by the model rather than by code.
- A metric shown without its sample size (`n`) and coverage (e.g. "estimated tickets: 62%").
- Raw story-point velocity compared across teams, or anything that ranks people.
- A silently wrong number because a team's habit didn't match an assumption (e.g. treating
  "In Review" as done). Unknown mappings must surface as "needs review", not a guess.

## 5. Constraints (decided)

| Topic | Decision |
|---|---|
| Sources | GitHub (code + CI/CD), Linear. Later projects add Notion, Gmail, Calendar, Docs, Slack. |
| Where it runs | Claude Code **cloud scheduled tasks** (fresh Ubuntu VM each run; repo cloned each run; Python + uv preinstalled; min interval 1 h). |
| Schedule | Weekdays 08:07, 10:07, 12:07, 14:07, 16:07, 18:07 (Bryan's timezone, via `CRON_TZ`), plus a 07:00 brief (used from Project 2 on). |
| Persistence | Nothing survives between runs except what is pushed to git. Cloud tasks may push only to `claude/`-prefixed branches → history lives on branch **`claude/data`** of a separate **data repo** (see Data location). |
| Data location | **Split (decided):** code in Bryan's personal repo `morenobryan/em-toolkit`; all collected team data in a **private repo inside the employer's GitHub org** (e.g. `<company>/em-toolkit-data`), so employer and per-person data never leave company systems. The data repo is a **setting** (`config/storage.yaml`: owner/repo/branch), not hard-coded, and nothing in the code repo may contain team data — fixtures are synthetic. |
| Privacy | Only Bryan sees any of this. The data repo is private with Bryan as sole member. No exports, no sharing. |
| Nudges | Always drafts for Bryan's approval (relevant from Project 2). |
| Integrations for AI parts | claude.ai connectors (Linear, Notion, Slack, Gmail, Calendar, Docs) — these carry over to cloud runs; locally installed plugins don't. |

## 6. Approaches considered

**Overall architecture** (Bryan picked 1):
1. **Claude plugin + bundled scripts for all math + persisted history** — reproducible, auditable;
   more upfront work. *Chosen*: the only option meeting both "scientific" and "individual data private".
2. Skills only, Claude fetches and computes live — fast to build, but numbers drift and no history,
   so baselines don't work.
3. Commercial metrics tool (Swarmia/LinearB/DX) + skills for the rest — accurate on day one, but
   paid, needs company buy-in, and per-person data visible to tool admins.

**Scheduling** (Bryan picked A): A) Claude cloud scheduled tasks every 2 h — works with laptop
closed; B) launchd on his Mac — most private, stops when the Mac sleeps; C) GitHub Actions
collectors + cloud tasks — fresher but two systems and more secrets.

**How scripts get data** (my call, see §14): scripts call the **GitHub and Linear APIs directly**
with tokens, rather than Claude pulling data through connectors and handing it to scripts.
Connector pulls are non-deterministic in pagination/coverage and expensive for a 12-month
backfill; direct API calls are reproducible and cheap. Connectors remain the path for the
qualitative, AI-driven work in later projects.

## 7. Architecture

```
em-toolkit/                       (main branch: code)
  .claude-plugin/plugin.json      plugin manifest
  skills/
    em-setup/SKILL.md             detect conventions → config, walk Bryan through review
    em-sync/SKILL.md              run sync + compute on demand, report what changed
    em-metrics/SKILL.md           answer questions about metrics, always citing definitions + n
  src/em/                         Python package (CLI: `em`)
    sources/github.py, linear.py  API clients, incremental sync
    store.py                      JSONL history ↔ SQLite cache
    detect.py                     convention detection
    metrics/                      one module per area; pure functions
    stats/xmr.py, montecarlo.py   statistics
  config/teams/<team>.yaml        per-team conventions (reviewed by Bryan)
  config/metrics.yaml             metric catalogue: ids, versions, parameters
  schedules/*.md                  prompts used by the cloud scheduled tasks
  tests/                          fixtures + tests
  docs/

<data repo>, branch claude/data (data only)
  raw/<source>/<entity>/YYYY-MM.jsonl     normalized, append/upsert records
  snapshots/metrics/YYYY-MM.jsonl         computed metric rows
  state/cursors.json                      incremental sync cursors
  runs/YYYY-MM.jsonl                      run log (status, duration, counts, errors)
```

**Storage format (my call):** history is committed as **monthly-partitioned JSONL** (text, small
diffs, readable), and a SQLite database is **rebuilt** from it at the start of each run as a query
cache (not committed). Committing a binary SQLite file every 2 hours would bloat the repo with a
full copy per commit.

**Each scheduled run:**
1. The scheduled task has **both repos** selected: the code repo (`main`) and the data repo; check out the data repo's `claude/data` branch into `./data`.
2. `em sync` — incremental pull since cursors; on first run, backfill 12 months (configurable).
3. `em compute` — recompute metrics for affected periods; write snapshot rows.
4. Commit and push `claude/data` in the data repo with a message summarizing counts. On push conflict: rebase and retry once.
5. Write a run-log row. If any source fails, keep the previous data, mark that source stale, and
   continue with the others. Never write partial metric rows for a period whose source failed.

Secrets (`GITHUB_TOKEN`, `LINEAR_API_KEY`) live as environment variables in the cloud environment.
Network allowlist must include `api.linear.app` (GitHub is allowed by default).

**Where the interactive skills run (my call):** `em-setup`, `em-sync` and `em-metrics` run in
**local Claude Code** on Bryan's Mac, with the plugin installed from the repo. Shared config
(`config/metrics.yaml`, `config/dora_bands_2024.yaml`) lives on **`main`** of the code repo.
**Team config** (`config/teams/<team>.yaml` — the identity map, process changes, baseline resets)
contains per-person data, so it lives in the **data repo** at `config/teams/` on `claude/data`
and is pushed with `em data push` (Ruling R10, implementing the §5 data-location decision); the
code repo holds only the synthetic `example.yaml`. The local
`em` CLI fetches the data repo's `claude/data` into `./data` (git-ignored in the code repo), rebuilds SQLite, and can run sync/compute itself
with locally stored tokens. Cloud runs never write config — only data on `claude/data`.

**Development without access (decided):** Bryan doesn't have access to the new team's
GitHub/Linear yet. The build is **fixtures-first**: synthetic and recorded-shape fixtures drive all
tests. Detection, backfill and calibration against real data are a separate, later phase once
access exists.

## 8. Data collected

**Linear** (per team in config): issues (id, key, title, team, project, cycle, estimate, priority,
labels, assignee, creator, parent, created/started/completed/canceled timestamps), **issue history**
(state transitions, estimate changes, cycle changes, assignee changes — needed for flow,
scope churn and say/do), cycles (number, start/end), projects (status, target date), workflow
states with their Linear **state type** (backlog/unstarted/started/completed/canceled), labels,
team estimation settings.

**GitHub** (repos listed in config): pull requests (author, created, first commit time, first
review, approvals, review rounds, merged, additions/deletions, files, linked Linear keys from
branch/title/body), reviews, commits on default branch, **deployments** (from the GitHub
Deployments API, or from Actions workflow runs of the configured production workflow, or from
releases — chosen per repo in config), reverts (by commit message/PR title pattern), and incidents
(see §9).

**Identity map:** `config/teams/<team>.yaml` holds a `people` list mapping GitHub login ↔ Linear
user ↔ email ↔ Slack ID. `em-setup` proposes matches (by email/name) and Bryan confirms.
Unmatched identities are reported, not guessed.

**Tenure and membership (decided):** each person also has `company_start`, `team_start`,
optional `team_end`, and `allocation` (share of time on this team, default 1.0). Bryan enters
these; `em-setup` pre-fills `team_start` with the person's first GitHub/Linear activity for the
team, marked `source: detected` until he confirms. Membership is period-based, so history
is computed against who was actually on the team at the time — people who left still count for
the periods they were there.

## 9. Convention detection (`em-setup`)

Reads the team's Linear settings and 12 months of history, then writes a config with every
inferred value marked `source: detected` and a confidence note; Bryan reviews, and any value he
edits becomes `source: confirmed`. Detected items:

- **Estimate scale:** Linear's setting (exponential, fibonacci, linear, t-shirt, none). T-shirt
  sizes get a numeric mapping Bryan can edit. Also: share of completed issues with an estimate,
  and whether estimates change after work starts.
- **Cycles:** enabled? length? If not used, velocity falls back to **weekly** buckets.
- **Workflow:** each state mapped to `backlog | todo | active | waiting | done | canceled`.
  `active` vs `waiting` (e.g. "In Review", "Blocked") can't come from Linear's state type alone —
  proposed from names, flagged for confirmation. Needed for flow efficiency.
- **Work types** (Flow distribution: feature / defect / debt / risk): proposed from labels.
- **Incidents and change failures:** which signal counts — Linear label (e.g. `incident`),
  revert PRs, hotfix labels/branches, or several. Default: revert PRs + `incident`-labelled issues,
  attributed to deploys causally (§10).
- **Production deploys:** per repo, which GitHub mechanism represents a production deploy.

Any item it can't infer is written as `needs_review` and the metrics depending on it are
reported as "not configured" rather than computed with a guess. Bryan can also record
**process changes** (e.g. "switched to 1-week cycles on 2027-02-01") so control limits restart
from that date.

## 10. Metric catalogue

Each metric in `config/metrics.yaml` has: id, area, definition, formula, source fields, unit,
aggregation period, minimum `n`, and a **method version**. Every computed row stores
`value, n, coverage, period, scope, method_version, computed_at, data_as_of`. When a definition
changes, its version bumps and history is recomputed, so old and new numbers are never mixed.

Times are always summarized with **median and 85th percentile**, never means (the distributions are skewed).

**DORA**
- Deployment frequency — production deploys per week.
- Lead time for changes — first commit of a PR → first production deploy that contains its merge.
- Change failure rate — failed deploys ÷ deploys. A deploy is failed only by **causal
  attribution** (my call): (a) a revert PR whose reverted commit first shipped in that deploy;
  (b) a hotfix PR/branch (per config pattern) that links to a ticket or PR shipped in that deploy;
  (c) an incident with an explicit link (Linear relation, PR reference) to a ticket or PR shipped
  in that deploy. Incidents with no traceable link are counted separately as **unattributed
  failures** and reported next to CFR with an attribution-coverage figure — never spread over
  nearby deploys by a time window.
- Failed deployment recovery time — failure detected (incident opened / revert PR opened) →
  restored (incident resolved / fix deployed).
- Rework rate (DORA 2024's fifth metric) — share of deploys that are unplanned fixes (hotfix or
  revert deploys) ÷ deploys.
- DORA bands (elite/high/medium/low) are pinned to the **2024 Accelerate State of DevOps report**
  thresholds (my call), stored in config with the report year. They're an external reference
  only; the team's own XmR history is the primary signal. Newer reports that drop the tiers don't
  change this unless Bryan updates the config.

**Shared repos (my call):** each repo in config has an `attribution` mode — `whole_repo`, or
filter PRs/deploys to this team by `linked_linear_team` (default), `author` (identity map), or
`paths`. `em-setup` detects whether a repo has PRs linked to other Linear teams and proposes a
mode. A deploy counts for the team if it ships at least one of the team's PRs. If DORA can't be
attributed cleanly, it's reported at repo level and labelled as such.

**Flow (Flow Framework)**
- Flow time (cycle time) — first `active` → `done`.
- Lead time — created → `done`.
- Flow velocity (throughput) — items reaching `done` per week.
- Flow load (WIP) — items in `active`/`waiting` at period end; plus **aging WIP** (age of each open item vs the team's 85th-percentile cycle time).
- Flow efficiency — time in `active` ÷ (time in `active` + `waiting`).
- Flow distribution — share of completed items by work type.

**PR flow**
- Time to first review, time to merge, review rounds, PR size (lines changed), share of PRs
  merged without review.

**Estimation and output**
- Output per period: completed **points** and completed **item count**, side by side.
- Points per item over time — detects estimate inflation.
- Estimate coverage — share of completed items with an estimate.
- Cycle time by estimate bucket — median, P85, and spread for each size.
- Estimation signal strength — **Spearman rank correlation** between estimate and cycle time,
  with a bootstrap confidence interval. Answers: "do bigger estimates actually take longer?"
- Re-estimation rate — share of items whose estimate changed after work started.

**Commitment and velocity** (per cycle, or per week when there are no cycles)
- Velocity — completed points per cycle; rolling mean of last N cycles (default 6).
- Velocity stability — coefficient of variation; plus XmR limits.
- Say/do ratio — completed points of items in the cycle at its start ÷ points committed at start.
- Scope churn — points added after cycle start, and removed.
- Carryover — points/items rolled into the next cycle.

**Forecasting (Monte Carlo)**
- Method: bootstrap resampling of historical weekly throughput (default last 12 weeks, configurable),
  10,000 trials, **fixed seed** per run so results are reproducible.
- Two questions: *"How many items/points by date X?"* and *"When will these N items/points be done?"*
  Reported as P50 / P85 / P95.
- Run in **both points and item counts**.
- **Backtesting:** for every past cycle/window with enough prior history, forecast using only
  data before it, compare to what happened. Report **calibration** (how often reality fell inside
  P85 — should be ~85%) and error for each unit. This is how the data decides whether
  estimation is worth it for this team.
- The foundation provides the forecasting engine and backtests; Project 4 builds planning on top.

**Cross-team-safe set** (for Project 6, defined now so data is shaped for it): throughput per
engineer, cycle time, DORA, say/do ratio, velocity stability (CV), estimation signal strength.
Raw points are explicitly **excluded** from cross-team comparison.

## 11. Statistics

- **XmR (individuals) charts** for every time series: centre line = mean of baseline window;
  limits = mean ± 2.66 × mean moving range. Signals (Wheeler's rules): (1) a point beyond a limit;
  (2) 8 consecutive points on one side of the centre line; (3) 3 of 4 consecutive points closer
  to a limit than to the centre line.
- **Baseline window:** first 12–20 points after the start or after a recorded process change.
  Recomputed when a process change is recorded or when Bryan asks — never silently on every run.
- **Minimum data:** fewer than 8 points → no limits, status `insufficient_data`. Each metric's
  minimum `n` per period is in the catalogue; below it, the value is stored but flagged.
- **Normalization:** per-engineer metrics divide by **effective engineers** in the period:
  the sum over team members of `allocation × ramp weight`, using period-based membership from
  the identity map. PTO adjustment comes in Project 4 with Calendar.
- **Ramp-up weighting (my call):** a new team member's weight rises linearly from 0.25 on
  `team_start` to 1.0 at day 90 (both configurable), marked in output as an *assumed* curve. Once
  the team has had at least 4 joiners with 6+ months of data, `em` can **fit the team's own ramp
  curve** (median throughput by tenure month relative to established members) and Bryan can switch
  to it; the method version records which curve was used. Someone moving from another team in the
  company uses `team_start` with a shorter default ramp (30 days), since they already know the company.
- **Composition changes:** when effective headcount changes by 20% or more within a cycle, `em`
  proposes a process-change marker (Bryan confirms) so control limits aren't computed across two
  different teams.
- **Personal baselines** (used in Project 5) start only after a person's ramp period ends, so a
  new joiner is never flagged against a baseline that includes their onboarding.
- Output of the foundation per metric/period: `value, n, coverage, centre, upper, lower, signal, band`.
  Turning that into colours is Project 3.

## 12. Skills

- **`em-setup`** — first-run and re-run: checks tokens, runs detection, writes config, walks Bryan
  through each `needs_review` item in conversation, confirms identity matches, then starts the backfill.
- **`em-sync`** — runs `em sync && em compute` on demand and summarizes what changed and any
  new signals.
- **`em-metrics`** — answers questions ("is cycle time getting worse?", "are our estimates any
  good?") by running `em query` against the SQLite cache. Must quote the metric definition,
  `n`, coverage and method version, and never compute numbers itself.

The CLI (`em`) is the single source of computation; skills only call it and explain results.

## 13. Testing

- Unit tests for each metric with small hand-computed fixtures (including edge cases:
  reopened issues, canceled items, estimate changed mid-cycle, issue moved between cycles,
  PR with no linked ticket, deploy with multiple merges).
- XmR tests against published worked examples.
- Monte Carlo tests with fixed seeds; a reproducibility test (same input → byte-identical output).
- Sync tests with recorded API responses (no live calls in CI).
- A full-pipeline test: fixture JSONL → SQLite → metrics → snapshot, asserting idempotence
  (running twice produces no new rows).

## 14. Calls I made (Bryan to check)

1. **Python** for scripts (preinstalled in cloud runs; best stats libraries).
2. **Direct GitHub/Linear API access with tokens** for the scripts — requires a Linear personal
   API key and a GitHub token stored in the cloud environment, *in addition to* the claude.ai
   connectors. Reason: reproducibility and cost of backfill.
3. **JSONL history on `claude/data` of the employer-org data repo, SQLite rebuilt per run** — avoids repo bloat; `claude/`
   prefix is required by cloud tasks.
4. **12-month backfill**, configurable.
5. **Defaults:** velocity rolling window 6 cycles; Monte Carlo
   window 12 weeks and 10,000 trials; XmR baseline 12–20 points; minimum 8 points for limits.
6. Per-person data is **stored** but not turned into metrics until Project 5.
7. **Interactive skills run locally**; shared config on `main`, team config and data on `claude/data` of the data repo (§7, Ruling R10).
8. **Change failures attributed causally**, with unattributed incidents reported separately (§10).
9. **DORA bands pinned to the 2024 report**, and rework rate added (§10).
10. **Shared repos** handled by a per-repo attribution mode, default by linked Linear team (§10).
11. **Ramp-up curve**: linear 0.25→1.0 over 90 days (30 for internal transfers) until the team's
    own curve can be fitted (§11).
12. **Composition-change threshold** of 20% for proposing a control-limit reset (§11).

## 15. Left to the builder

- Library choices (HTTP client, data validation, numerics), CLI framework, schema details.
- Exact JSONL record shapes and SQLite schema, within §8.
- Rate-limit handling and pagination strategy for each API.
- Wording and structure of the three skills' instructions.
- Setup documentation for the cloud environment (env vars, network allowlist, scheduled task creation).
