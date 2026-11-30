# Demo data generator: design

## Intent

Bryan has no Linear or GitHub access yet but wants to use the toolkit, both to get a feel for it and to see how each screen reacts to different signals. The generator fills a separate sandbox with a realistic, varied, fake year of history so every `em` command and page has something to show, including trouble worth flagging.

## Goals

- One command creates a sandbox (`config/` + `data/`) that every `em` command accepts through its existing `--config` and `--data` options.
- The data is a believable year for several teams, each with a different story, and people inside them with their own patterns, so lights, flags, forecasts and 1:1 prep visibly differ.
- It is repeatable: the same seed and the same `now` give byte-identical output.
- A short tour file in the sandbox lists what to run and which signal to look for where.

## Non-goals

- Exercising `em sync` or the Linear/GitHub clients. The first live sync tests those.
- Publishing anything. No artifact URLs are set; publish commands stay unused.
- Notion, Gmail, Calendar or Slack. The demo includes stored ceremony items and notes, but no connectors.
- A configurable scenario language. The stories are fixed in code; the seed varies the details only.

## Anti-goals

- The demo must never touch the real data repo or real config. Any per-person-looking data, even fake, stays out of the code repo.
- No real people, teams or companies. Names are obviously fake.
- It must not drift from the real schemas. A demo that breaks silently when a record changes is worse than none.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (picked)** | Write the stored records straight into a sandbox, through the app's own models and stores. | Fastest route to every screen; skips sync, which can't be tested without access anyway. |
| B | Fake Linear and GitHub servers locally, then run the real `em sync`. | Tests sync too, but roughly twice the work and the same screens at the end. |
| C | Extend `tests/fixtures/synth.py`. | Cheapest, but that team is hand-tuned for exact test values, and variety would break those tests and still look flat. |

Bryan picked A.

## Constraints

- The project's privacy tiers still hold (`docs/architecture.md`, `tests/test_architecture.py`). The generator writes private-tier records (people, health checks, ceremonies), so it is a composition root like `em.shareable`: it may import anything, and only `em.cli` imports it.
- The cross-team comparison is off until approval is recorded. In the sandbox the generator records a demo approval, clearly marked as one, in the sandbox's own config only.
- Unattended-run rules don't apply: nothing is scheduled.

## Design

### Command

`em demo generate [--out demo] [--seed 1] [--now ISO] [--force]`

- Writes `<out>/config/` and `<out>/data/`, plus `<out>/TOUR.md`.
- `now` defaults to the current time, so the data ends today and pages look current. The tour's commands pass the same `--now` only when one was given.
- *(Builder's call, settled in review.)* Every timestamp the generator writes, including run logs, snapshot dates and `data_as_of`, derives from `now`, never from the wall clock. That is what makes the determinism test possible.
- The sandbox's `data/` is a plain folder, not a git repo. The tour leaves out `em data pull` and `em data push`. If a command the tour lists turns out to need git, the builder reports it rather than initialising a repo.
- Folder safety:
  - The marker file is `<out>/.em-demo`.
  - The generator refuses to write into a non-empty folder that lacks the marker.
  - With the marker present, `--force` is required. It then deletes only `config/`, `data/` and `TOUR.md` inside `<out>` and writes them fresh, so nothing from an earlier seed survives.
  - It refuses outright when `<out>`, after resolving `~` and symlinks, is the real data repo's `local_path` or is inside it. That path is read from `storage.yaml` in the default `config/` directory. When no `storage.yaml` exists there, the check is skipped: there is no data repo to protect.
- `demo/` is added to `.gitignore`.
- After writing, it computes in-process for every team and for the comparison, so the snapshots exist and pages open straight away.
- *(My call.)* Past snapshots: the plan report's week-over-week changes, the forecast trends and the dashboard's learning view need earlier snapshots. The generator therefore also computes weekly snapshots for the 6 weeks before `now`. Each one sees only the world as it stood on that date: records created later are left out, and each issue's state is the one it had then. If the compute and plan code already honour `now` when filtering, the builder uses that; otherwise the generator feeds each run a truncated view.

### Data

Everything is built as the real record models (`em.model`, `em.people`, `em.plan.timeoff`, the ceremonies items, health-check entries, comparison stores) and written through the same stores and writers the app uses, never as hand-written JSON.

**Your teams** (configured as your own, each with a complete team YAML: workflow, estimates, cycles, work types, repos, people, all sections confirmed):

| Team | Story | Signals it should show |
|---|---|---|
| Atlas | Healthy and steady | Mostly green; forecasts on track |
| Borealis | Delivery slipping, scope growing | Project forecasts late; scope-growth and carryover flags; commitment misses |
| Cobalt | Overloaded | After-hours work; low health-check scores; long review waits; a red wellbeing area |
| Dune | In transition | A new joiner ramping, one person on long time off, one person stuck; capacity drop in sprint planning |

Each team has 4–7 people and a year of issues with full state history, two-week cycles, a project or two with milestones, PRs with reviews, deploys and a few incidents. Dune has no estimates, so the no-estimates paths show.

**People stories** spread across the teams:

- a new joiner ramping up;
- someone stuck on an item for days;
- someone whose output is slipping over recent weeks;
- someone on long time off;
- a strong performer with a rich evidence log;
- someone working after hours.

**Ceremonies and 1:1s:** retro and planning notes with action items, some done and some overdue; health-check responses per team (at least 3 per round, so the colours show); 1:1 items and impact evidence for each person.

**Comparison:** 6 more anonymous fake teams in the comparison stores, plus the demo approval, so `em compare report` and the VP page have enough teams.

### Tour

`TOUR.md` lists the commands to try, grouped by area (dashboard, planning, 1:1 prep, people, comparison). Each line names which team or person shows which signal.

### Tests

- The generator is deterministic: two runs with the same seed and `now` produce byte-identical files, snapshots and run logs included.
- It writes into an empty temp folder, then runs every read command and page build the tour lists, through the CLI, without errors.
- Each story's signal really appears, for example:
  - Borealis's project forecast is late;
  - Cobalt's wellbeing area is red;
  - Dune's stuck person is flagged in 1:1 prep;
  - the slipping person is flagged;
  - the comparison report has enough teams.
- The folder safety rules hold: no write into a non-empty folder without the marker; `--force` removes stale files; no write into, or inside, a `storage.yaml` data repo path, including through a symlink.
- The architecture test covers the new module as a root.

## Left to the builder

- The exact numbers behind each story (rates, cycle times, scores), tuned until the signals appear reliably across seeds 1–5.
- The fake names (obviously fake, no real people, teams or companies).
- How the comparison stores and health-check entries are produced through the existing code paths, choosing the closest public writer for each.
