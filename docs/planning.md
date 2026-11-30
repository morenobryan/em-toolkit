# Planning forecasts

`uv run em plan` turns your Linear history into ranges and chances, for next sprint's commitment and for tracked projects. Everything is computed by `em` code with a fixed random seed, so the same data gives the same answer. Claude only quotes the output; it never computes, rounds or ranks anything.

## Forecasts are ranges

Nothing here is one date or one number. A forecast is a range with a confidence:

- P50: it is as likely as not to be done by this date.
- P85: it is done by this date in 85 of 100 comparable runs.
- P95: it is done by this date in 95 of 100 comparable runs.

"Likely mid-March, very unlikely before March 1" is the shape of a good answer. The sprint recommendation is a range too: the P85 amount is the safe commitment, the P50 amount is the most you should plan, and anything above P50 is likely over-committed. On a first run, before anything is done, there is no history to simulate from: the sprint reads "no history yet" and gives no range.

Scope growth is part of the forecast. For each project the model learns how much new scope appears while the work is done, from the project's own history, or from the team's history (said so on the page) when the project is too new. With no history at all it assumes no growth and flags it.

## Fixed scope or fixed date

Each tracked project has one kind, set by `uv run em plan track`:

- **Fixed scope** (`fixed_scope`): everything ranked in the project has to be done. The question is "when?", answered as a finish range (P50, P85, P95) and the chance of finishing by the target date, if there is one.
- **Fixed date** (`fixed_date`): the date is fixed. The question is "what fits?". Issues are taken in Linear's manual order in the project, each gets a chance of being done by the date and a band, and the cut chance says how likely the top N issues are all done.

For a fixed-date project the tracked number is the chance that the MVP is done by the date. The top-level `chance` in the report is the whole project and is not what status and flags use. Each report project carries `tracked_chance`: `mvp.chance` for a fixed-date project, `chance` otherwise. Reports and stakeholder updates quote `tracked_chance`. For a fixed-date project the report also lists the MVP issues that will make it (`mvp.will`) and the MVP issues at risk, coin flip or won't make it (`mvp.at_risk`). Both are banded in the MVP's own model (MVP issues only, with the MVP's scope growth) and come from the same snapshot as `mvp.chance`. The whole project's bands are counts in `project_bands`.

The tracked projects live in `planning.yaml`. `team:` (optional) limits an entry to one team key when one data repo holds several teams; without it every team tracks the project.

## Setting up the MVP milestone in Linear

For a fixed-date project, create a milestone in the Linear project, named `MVP` (the default `em` looks for), and put the issues that must ship by the date in it. Give the milestone a target date: it is the default target. `em-plan-setup` asks for the milestone by name or id and for the date if the milestone has none. Issues outside the milestone still count towards the whole-project forecast, but they do not decide the status.

Linear's manual order in the project is the priority order. Re-rank the project in Linear, not in `em`.

## Reading chances and bands

| Band | Chance of making it |
|---|---|
| Will make it | 85% or more |
| Coin flip | 40% up to 85% |
| Won't make it | below 40% |

A chance is how many of the simulated futures finish in time. 70% means three in ten fail, which is a lot. The status word on a project is mapped in code from the chance and the flags:

- **On track**: chance of 70% or more and none of the flags `low_chance`, `sharp_drop` or `scope_outrunning`.
- **At risk**: chance from 40% up to 70%, or a `sharp_drop` or `scope_outrunning` flag.
- **Off track**: chance below 40%.

Unit: forecasts count items by default. Points are used only when the backtests on your own completed projects show they predict better. A team that does not estimate (`scale: none`) always plans in items, even when a project asks for points. The page shows the unit and the reason for it on the sprint card and in each project's what-if, and a short "Planning backtest" line under the projects: for each unit, how often the P85 finish held on completed projects, with scope growth modelled and without (or that there are no completed projects to check yet).

## Time off

Capacity is person-days: working days minus holidays and time off, with half days and ramp-up. The page and every draft show only person-days and counts of sources, never names or anyone's time off.

Time off comes from:

- **Calendar**: the sync schedule imports out-of-office events for the team members whose calendars you can see, read-only, and passes their ids with `--people`. Only those members' calendar records are replaced; members whose calendars could not be read keep the time off already stored. The capacity output, the sprint card and the report say "calendar not readable for N members" when N is above 0: a count, never names.
- **HR**: `uv run em capacity pto import --source hr` accepts an HR export in the same JSON shape.
- **Manual**: tell Claude in a session ("Ana is off the 22nd to the 31st"). After you confirm, `em-plan` runs `uv run em capacity pto add` and pushes the data repo.

Imports replace only records of their own source for the window; manual records are never touched. Records live only in the data repo.

What-ifs: `--out-days` on `uv run em plan sprint` and `uv run em plan project` adds person-days out. It is a total, spread over the weeks up to the target, not a per-week or per-person number.

## Flags

`uv run em plan flags` raises early warnings from the stored daily snapshots:

- `low_chance`: the tracked chance is below 70%.
- `sharp_drop`: the chance fell by 20 percentage points or more within 14 days.
- `scope_outrunning`: scope was added faster than work was done for 3 weeks in a row.

There are also notes about the data itself, for example that the forecast borrowed team history or assumed no growth. The 07:00 brief shows one "Projects" line per flagged project and says nothing when there are no flags.

## The page and the weekly update

The planning page is a private artifact for you, separate from the health dashboard. The sync schedule records the day's snapshot before it builds the dashboard (so the projects-at-risk tile is current), and again after importing calendar time off, then rebuilds the planning page. It lets you try what-ifs (time off, scope growth, a cut) in the browser using the same simulation as `em`, within about 2 percentage points.

The weekly stakeholder update is drafted by the 07:00 brief on the configured weekday (default Thursday) from `uv run em plan report --json`, by `em-plan-update`. It has one draft for finance, product leadership and senior tech leadership: status, the forecast in words, what changed, risks and a mitigations placeholder, with a "data as of" line. It goes to the Drafts database as a `stakeholder_update` and is posted to the Slack channel, or added at the top of the Notion page, only after you approve it in `em-approve`. It expires after the configured number of working days.

Ticket keys, titles and project names can appear on the page and in drafts. Names of people and individual time off never do.
