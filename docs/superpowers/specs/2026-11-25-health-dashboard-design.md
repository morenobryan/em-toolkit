# EM Toolkit — Project 3: Team health dashboard

Status: draft for Bryan's approval · Date: 2026-11-25 · Owner: Bryan (Engineering Manager)
Builds on: Project 1 (`2026-11-24-foundation-design.md`) and Project 2 (`2026-11-25-ceremonies-design.md`), both merged.

## 1. Intent

When Bryan opens the dashboard on a Monday morning, it should tell him within ten seconds three
things: what is going well, what isn't, and which things are most urgent and important to address.
It is private to him, shows team-level data only, and every colour and rank is decided by tested
code.

Bryan's team will have about **3 people**. Anonymous surveys can't be anonymous at that size. So the
people side of the dashboard comes from an **open team health check that the team does together in
retros** (decided by Bryan; see §7.5), not from questionnaires.

## 2. Goals

1. **The page, in layout B1 (chosen by Bryan in the mockup session):**
   - a fixed grid of area tiles that keep their positions week to week;
   - a one-line **"Address first"** ribbon naming the top 1–3 issues, with matching number badges
     on those tiles;
   - an **overall** light;
   - a detail view per tile, listing the metrics behind the colour (value, n, signal, sparkline and
     a one-line reason).
2. **Seven areas (agreed):**

   | Area | Fed by |
   |---|---|
   | Delivery | `flow.cycle_time`, `flow.throughput`, `flow.lead_time` |
   | Reliability | `dora.change_failure_rate`, `dora.recovery_time`, `dora.rework_rate`, `dora.deploy_frequency` |
   | Planning | `commitment.say_do`, `velocity.cv`, `forecast.backtest_calibration` |
   | Follow-through | overdue action items and stale retro tickets (from Project 2's Notion and Linear data) |
   | Wellbeing | after-hours activity (a new metric, §7.3), plus health-check topics *Fun* and *Sustainable pace* |
   | Developer experience | `pr.time_to_first_review`, `pr.time_to_merge`, plus health-check topics *Easy to release*, *Health of codebase* and *Suitable process* |
   | Culture | health-check topics *Teamwork*, *Support*, *Mission* and *Pawns or players* |

3. **A team health check in retros.** The team rates each topic together, as green, yellow or red
   plus a trend, using the Spotify squad health check format. Project 2's retro capture records the
   ratings, and `em` stores them.
4. **Automatic refresh.** The existing every-2-hours cloud run rebuilds and republishes the page.

## 3. Non-goals

- Anything per person on the dashboard. That stays in Project 5 and never appears on this page.
- Cross-team comparison (Project 6).
- Anonymous surveys. They are dropped for now because of team size. If the team grows past 6
  people, they can be revisited as a separate change.
- Slack-based after-hours tracking. The metric uses GitHub timestamps only.

## 4. Anti-goals (failure even if it works)

- An overall score that hides a red area behind greens. Overall is never an average.
- Any colour, rank or count decided by the model. Health-check ratings are the team's own words,
  recorded exactly as given, and never inferred from tone.
- A stale page that looks fresh.
- Presenting the health check as a validated psychometric measure. It is a facilitation format, and
  the page says so in the tile detail.

## 5. Constraints (decided)

| Topic | Decision |
|---|---|
| Layout | B1: fixed tiles plus the "Address first" ribbon |
| Overall | Red if any area is red, else yellow if any is yellow, else green, with counts |
| People-side input | An open squad health check during retros (Bryan picked this over anonymous surveys at n=3) |
| Build | `em dashboard build` produces one self-contained HTML page (approach A) |
| Hosting | A private claude.ai Artifact with no runtime capabilities, republished by the cloud run. Team-level only. |
| Determinism | All metrics, colours, ranks and counts come from `em` code. Claude only fetches rows (Notion, Linear) and passes them to `em` as files. |

## 6. Approaches considered (Bryan picked A)

- **A. A page generated in code and republished by the scheduled run.** *Chosen.* It reuses the
  tested signals, keeps every colour and rank in code, and works with the existing schedule. The
  data is at most 2 hours old.
- **B. A live page that reads data in the browser.** Fresher, but scheduled runs can't update a live
  page without approval. It also needs a separate data store and puts the colour logic in the browser.
- **C. A local server on Bryan's Mac.** The most private option, but it is only available while the
  laptop is on.

People-side input, considered separately: (A) anonymous surveys showing bands only at n≥3;
(B) an open retro health check *(chosen)*; (C) anonymous surveys with full scores at n≥3.

## 7. Design

### 7.1 Configuration

- **`config/health.yaml`** (code repo, nothing personal):
  - Areas: order (fixed tile position), display name and importance weight (default 1).
  - Each area's metrics, each with:
    - id;
    - direction (`higher_better` or `lower_better`);
    - role: `signal` (colour from the XmR series), `band` (DORA band), `threshold` (absolute
      limits) or `health_check` (the team's own rating).
  - The health-check topic list and its area mapping.
  - The follow-through thresholds.
  - The scheduled `em run` slots, used for staleness.
- **`<data>/config/dashboard.yaml`** (data repo): the artifact URL. Written through `em` commands,
  following the Project 2 P3 pattern.

### 7.2 Metric colour (per metric, code)

Colours come from the **latest closed period's** row, following Project 1 R5 (an open period is
never coloured):

| Colour | Rule |
|---|---|
| 🔴 red | An XmR `beyond_limit` signal on the wrong side of the centre; or DORA band `low`; or a threshold metric in its red range; or a health-check topic the team rated red |
| 🟡 yellow | `run_of_8` or `3_of_4_near_limit` on the wrong side; or DORA band `medium`; or the yellow range; or a health-check topic rated yellow, or rated green with a downward trend |
| 🟢 green | Status `ok` and none of the above |
| ⚪ grey | Status `insufficient_data`, `not_configured` or `low_n`; no data; or a health-check topic not rated within the last 45 days |

"Wrong side" means above the centre for `lower_better` metrics and below it for `higher_better`.
Each metric gets a one-line reason built from a template in code, for example "Beyond the upper
limit (W47)", "Low DORA band" or "Team rated red at the 2026-11-20 retro, trend ↓".

### 7.3 New metrics

- **`wellbeing.after_hours_share`** (weekly, team-level, lower is better).
  - It is the share of team GitHub events outside working hours in the team timezone. Outside
    working hours means outside 08:00–19:00 on working days, plus all of weekends and holidays.
  - Events are PR created, PR merged and review submitted. They come from Project 1's stored
    `PullRequest` and `PrReview` records.
  - Only people in the identity map count. Holidays come from the Project 2 ceremonies config when
    it is present. `min_n: 10` events.
  - It is added to the catalogue with XmR like any other metric, and is never output per person.
- **`followthrough.overdue_items` and `followthrough.stale_retro_tickets`** (lower is better,
  threshold role).
  - Computed by `uv run em dashboard followthrough --items FILE.json --tickets FILE.json --today DATE`
    from rows fetched in every 2-hourly run: Action Items from Notion, and Linear tickets with the
    `retro` label.
  - "Overdue" uses Project 2's working-day rules. "Stale" means still open after 2 retros.
  - Coloured from the latest daily snapshot, with no XmR: red above 5, yellow 1–5 (my call,
    configurable). They are stored as snapshot rows so the tile has history.

### 7.4 Area colour, overall, and "Address first"

- **Area colour:** the worst of its metrics, in the order red, yellow, green. Grey only if every
  metric is grey.
- **Overall:** red if any area is red, else yellow if any is yellow, else green, plus counts.
- **"Address first":** at most 3 entries, ranked in code by these keys in order:
  1. colour (red before yellow);
  2. the area's importance weight (higher first);
  3. recency (signals first seen in the latest closed period come first);
  4. the area's fixed order.
  
  Each entry names the area and its worst metric's reason. The ①②③ badges match.

### 7.5 Team health check in retros

**Topics (config):**
- Easy to release
- Health of codebase
- Suitable process
- Fun
- Sustainable pace
- Teamwork
- Support
- Mission
- Pawns or players

These are adapted from the Spotify squad health check. Each topic has a one-line "awesome" and
"crappy" description in `docs/health-check.md`, which the team uses during the retro.

**Format and cadence:**
- The team agrees on one colour per topic (green, yellow or red) and a trend (↑, →, ↓). They
  discuss openly; there is no voting record per person.
- Proposed cadence: once a month, every second retro (my call). The 07:00 retro brief from
  Project 2 reminds Bryan when a health check is due.

**Capture:**
1. Project 2's retro capture gains an optional `health_check` section in the CaptureResult:
   `[{topic, rating: green|yellow|red, trend: up|flat|down}]`.
2. `validate-capture` checks it:
   - topics must come from the configured list;
   - no duplicate topics;
   - it is only allowed for retros;
   - each rating needs an evidence quote of at most 200 characters, from the notes or the board
     export.
   
   Bryan can also enter the ratings directly in a session.
3. `uv run em dashboard health-check --file RESULT.json` stores one snapshot row per topic, with the
   retro date and event id.

**What the page shows:** the team's colour and trend per topic, with its date. Nothing is inferred
from discussion tone. Topics that weren't rated are not recorded.

### 7.6 The page

`uv run em dashboard build --out FILE --now ISO` writes one self-contained HTML file:
- no external scripts or fonts;
- inline SVG sparklines over the last 12 closed points;
- light and dark themes;
- usable at phone width.

**Header:**
- team name;
- "data as of", which is the minimum `data_as_of` across GitHub and Linear;
- build time;
- a **stale** banner when the last successful `em run` missed 2 or more scheduled slots (the
  weekday slots in `health.yaml`), or when the last run was partial or failed, per the Project 1
  run log.

  A quiet weekend is therefore never stale on Monday.

**Body:**
- the ribbon, then the grid, then overall;
- each tile expands in place to list its metrics: name, latest value with unit, n, colour, reason
  and sparkline;
- grey metrics say why;
- health-check entries show the retro date and carry a note that this is the team's own rating, not
  a measured score.

**JSON output:** `--json` emits the same model (areas, colours, ranks, reasons). The same input gives
byte-identical output apart from the build timestamp.

### 7.7 Publishing and schedule

- **Setup:** Bryan creates the private artifact once in a session, via `em-health-setup`, and its
  URL is stored in `dashboard.yaml`.
- **The 2-hourly sync schedule** gains these steps after `uv run em run`:
  1. fetch the Action Items and retro tickets, read-only;
  2. run `uv run em dashboard followthrough`;
  3. run `uv run em dashboard build`;
  4. republish to the same URL;
  5. run `uv run em data push -m "..."`.
  
  It adds Notion and Linear, read-only. No send-capable connector is added.
- **Republishing:** Claude Code scheduled tasks may republish an artifact the owner created when it
  is private and has no runtime capabilities (from the Project 1 research). The plan's first step
  verifies this with a real scheduled run. If it's refused, the fallback is that `em-health`
  publishes on demand in a session, and the 07:00 brief links to it.

### 7.8 Skills

- **`em-health-setup`:** creates the artifact, records its URL through `em`, and introduces the
  health-check format (pointing to `docs/health-check.md`).
- **`em-health`:** answers "how is the team doing?" from `uv run em dashboard build --json`, quoting
  colours, reasons and n exactly. It offers the page link and never computes or ranks anything
  itself.
- **`em-capture`** (Project 2) is extended for the optional `health_check` section in retros.

All three follow the skill rules from Projects 1 and 2.

## 8. Privacy rules

1. The dashboard never shows anything per person: no names, no per-person metrics, and no Action
   Item text (counts only).
2. Health-check ratings are team consensus, recorded as given. Who said what in the retro is never
   stored.

## 9. Testing

- Unit tests:
  - metric colour rules, covering each signal and direction, the bands, the thresholds, and
    health-check ratings plus trend;
  - grey reasons, including the 45-day health-check expiry;
  - area worst-of, overall, and ranking keys with their tie-breaks;
  - after-hours share in the team timezone, across DST and holidays;
  - follow-through counts;
  - the stale banner against the slot schedule, including a quiet weekend;
  - validation of the `health_check` capture section.
- A page snapshot test: synthetic data with a fixed timestamp gives byte-identical HTML.
- A test that every metric in `health.yaml` exists in the catalogue or is a configured health-check
  topic.
- Skill lint tests, as in Projects 1 and 2.

## 10. Calls I made (Bryan to check)

1. Colour rules (§7.2). "Green with a downward trend" counts as yellow.
2. After-hours means GitHub events outside 08:00–19:00 on working days.
3. Follow-through thresholds: red above 5, yellow 1–5.
4. Ranking keys (§7.4), with at most 3 entries.
5. Stale banner after 2 missed scheduled refreshes, or after a partial or failed run.
6. The health-check topic list and its mapping to areas (§2, §7.5).
7. Health check every second retro (about monthly). A topic goes grey after 45 days unrated.
8. Every health-check rating needs an evidence quote from the notes or board, like other captured
   items.

## 11. Left to the builder

- HTML and CSS details within §7.6.
- Exact config file shapes.
- Sparkline scaling.
- The wording of the topic descriptions in `docs/health-check.md`, adapted from the Spotify format.
