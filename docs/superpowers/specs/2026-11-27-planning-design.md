# EM Toolkit — Project 4: Sprint and project planning

Status: draft for Bryan's approval · Date: 2026-11-27 · Owner: Bryan (Engineering Manager)
Builds on Projects 1 (`2026-11-24-foundation-design.md`), 2 (`2026-11-25-ceremonies-design.md`) and
3 (`2026-11-25-health-dashboard-design.md`). All three are merged.

## 1. Intent

Bryan named four problems:

1. **Over-committing.** The team doesn't know how much it can take on in a sprint.
2. **Delivery questions.** "Are we on track for date X?" and "Is there a major risk we should flag
   now?"
3. **Time-boxed projects.** With a fixed time budget, the question flips to "what will be done by
   date X?" That is the MVP question.
4. **Stakeholder updates.** Finance, product leadership and senior tech leadership ask for progress
   and dates, usually through a weekly Slack post and sometimes a Notion page.

Scope in his projects **keeps being discovered and added as work goes on**. A forecast that only
counts today's tickets looks on track until suddenly it isn't. So every project forecast here
models scope growth.

Project 1 already has the Monte Carlo engine, its backtests, velocity, say/do and the estimation
metrics. Project 4 turns them into planning answers, an early-warning system and a private
interactive what-if page.

## 2. Goals

1. **Sprint commitment.** Before planning, Bryan gets a recommended commitment range for the next
   sprint. It is based on the team's real throughput and adjusted for who is out. It is compared
   with what is already pulled into the sprint in Linear, and says when the sprint is likely
   over-committed.
2. **Fixed-scope projects ("when will it be done?").** Each tracked project gets:
   - a finish-date range;
   - the chance of finishing by its target date;
   - a trend ("was 80%, now 55%").

   The forecast includes the scope growth learned from the project's own history.
3. **Fixed-date projects ("what fits by the date?").** The ranked ticket list is split into three
   bands:
   - **will make it**: at least 85% chance;
   - **coin flip**: 40–85%;
   - **won't make it unless something changes**: under 40%.

   The MVP is a Linear project milestone (Bryan's choice). The tracked number is the chance that
   every MVP issue is done by the date. The page also gives the chance for a what-if cut line.
4. **Early flags.** A project is flagged when its chance drops below a threshold, when the chance
   falls sharply, or when scope grows faster than work gets done. Flags appear in the 07:00 brief
   and in the dashboard's Planning area.
5. **Weekly stakeholder update draft.** One draft covers all tracked projects in plain language and
   never gives a single promised date. It goes through `em-approve` and is posted to a Slack channel
   or a Notion page only after Bryan approves it.
6. **Interactive what-if page (approach C, chosen by Bryan).** It is one private page with:
   - an overview: the next sprint, plus one row per tracked project;
   - a what-if view per project. Each project is marked **fixed scope** or **fixed date**. The page
     opens on the matching view, and a switch flips to the other view.

   Controls: target date, person-days out, scope growth, and the MVP cut line. The sprint what-if
   reuses the fixed-date view (layouts chosen in the mockup session).
7. **Time off.** Capacity accounts for time off from interchangeable sources:
   - entered by hand;
   - Google Calendar "Out of office" events;
   - later, the HR tool, once Bryan knows which one it is.

## 3. Non-goals

- **Writing to Linear.** Nothing in this project moves, re-ranks, re-estimates or assigns tickets.
  Planning advice is shown to Bryan, and he acts on it in Linear.
- **Per-person capacity or performance views.** Those belong to Project 5. Time off is used only as
  team capacity.
- **Cross-team planning** (Project 6).
- **An HR-tool adapter** (Humaans or another). It is added as a source once the tool is known (§7.3).
- **Forecasts for every milestone.** v1 uses one milestone per fixed-date project: the MVP
  milestone (§7.6). Per-milestone forecasts for other milestones can come later.

## 4. Anti-goals (failure even if it works)

- **A single promised date.** Every date is a range with a confidence: "likely mid-March, very
  unlikely before March 1".
- **A forecast that ignores scope growth** for projects where scope is still being discovered.
- **Model-made numbers.** Every number, chance, band and flag comes from tested `em` code. Claude
  only fetches inputs, phrases outputs and drafts text.
- **Silently assuming everyone is present.** Every capacity figure says where its time-off data came
  from, or says "no time-off data for this period".
- **Posting without approval.** Nothing reaches stakeholders until Bryan approves it.
- **A confident forecast built on thin data.** Below the minimum history (§7.5), the page says
  "not enough history" or "borrowed from team history" instead of showing confident numbers.

## 5. Constraints (decided)

| Topic | Decision |
|---|---|
| Approach | C: planning engine in `em`, skills, daily tracking, and an interactive what-if page (Bryan picked C) |
| Project page | Fixed scope and fixed date, set per project and switchable on the page (mockup choice C) |
| Overview | Next sprint at the top, one row per tracked project, a link to each what-if (agreed in the mockup) |
| Stakeholders | Finance, product leadership and senior tech leadership. Weekly Slack post by default, Notion page as an alternative. |
| Approval | The existing Drafts and `em-approve` flow from Project 2 |
| Time off | Hand entry, Calendar "Out of office" events, and an HR tool later (Bryan agreed) |
| Page content | Ticket keys, titles and project names may appear on the private claude.ai page (Bryan, 2026-11-27). Names of people and per-person time off never do. |
| Hosting | A private claude.ai Artifact republished by the cloud run, the same as the dashboard (Project 3 §7.7) |
| Data | Work and per-person data live in the data repo. The code repo holds no team data (R10). |

## 6. Approaches considered (Bryan picked C)

- **A. A planning engine in `em`, plus skills and daily tracking.** Commands for sprint, project and
  by-date forecasts. Daily snapshots make trends and early flags possible. Flags go to the brief and
  the dashboard, and skills draft the stakeholder update.
- **B. Skills only, on top of today's `em forecast`.** This would be quick to build. But it has no
  scope-growth model, no history and no early flags, so it misses "should we flag now?".
- **C. A, plus an interactive what-if page.** *Chosen.* It adds a private page where Bryan moves the
  MVP cut line, changes the date or marks time off and sees the chances change, which is useful for
  scope talks with product leadership.

## 7. Design

### 7.1 Configuration

**`<data>/config/planning.yaml`** (data repo, because project names are work data). It is written
only through `em plan` commands (P3 pattern; setters load, merge and save):

- `projects`: tracked Linear projects. Each entry has:
  - `linear_project_id`;
  - `kind` (`fixed_scope` or `fixed_date`);
  - `target` (defaults to Linear's target date; Bryan may override);
  - for fixed-date projects, `mvp_milestone`: the Linear milestone that defines the MVP. It is
    given by name or id, and defaults to a milestone named "MVP" (case-insensitive) when one exists.
    The milestone's own target date, if set, is the default `target`;
  - an optional `share` of team throughput (§7.5);
  - `unit` (`auto`, `items` or `points`).
- `flags`: `min_chance` (default 0.70), `drop_points` (default 20 percentage points),
  `drop_days` (default 14), and `growth_weeks` (default 3).
- `update`: the stakeholder update settings:
  - `channel` (`slack` or `notion`);
  - `slack_channel_id` or `notion_page_id`;
  - `weekday` (default Thursday);
  - `draft_expiry_working_days` (default 2).
- `artifact_url` and `republish` (`auto` or `manual`), the same as `dashboard.yaml`.

Commands:

- `em plan track PROJECT --kind fixed_scope|fixed_date [--target DATE] [--mvp-milestone M] [--share F] [--unit U]`
- `em plan untrack PROJECT`
- `em plan set-update ...`
- `em plan set-url URL`
- `em plan set-republish auto|manual`
- `em plan show-config [--json]`

`PROJECT` accepts a Linear project id or an exact project name.

**`config/catalogue` params** (code repo): the defaults for the bands (85% and 40%), the minimum
history (§7.5), the forecast horizon cap (104 weeks), and trials and seed (reused from Project 1).

### 7.2 Linear data additions

The sync must add:

- **Project membership history.** Add `fromProjectId` and `toProjectId` to the issue history fields.
  Scope added to a project is dated by **when the issue joined the project**, not by when it was
  created. Issues are often created elsewhere and moved in.
- **Issue ordering.** Add `sortOrder` (the manual order). The fixed-date ranked list uses the
  project's manual order. Ties and missing values fall back to priority, then creation date.
- **Project start date** (`startDate`), used to separate "too new to have history" from "has
  history".
- **Project milestones** (id, name, target date, sort order) and each issue's `projectMilestone`.
  If Linear's issue history records milestone changes, sync stores them. Scope added to the MVP is
  then dated by when the issue joined the milestone. Otherwise it is dated by the first daily
  snapshot that saw the issue in the milestone.

All new fields are optional, so data synced before this change still loads.

### 7.3 Time off and capacity

**Time-off records** (data repo, per person, private) hold:

- person (identity-map id);
- start and end dates;
- half-day flag;
- source (`manual`, `calendar` or `hr`);
- note;
- recorded-at time.

Commands:

- `em capacity pto add PERSON START..END [--half]`
- `em capacity pto remove ID`
- `em capacity pto list [--json]`
- `em capacity pto import --file F --source calendar|hr`

`import` replaces that source's records in the covered date range, so re-running it is idempotent.
Hand entries are never overwritten by imports.

**Calendar source.** In the sync schedule, Claude reads "Out of office" events for team members
through the Calendar connector. It is read-only, and only for members whose calendars Bryan can
see. Claude passes those events as a file to `pto import --source calendar`. If a calendar can't be
read, the capacity output says so for that person.

**HR source.** Added later as an `em` source module, in the same way as the Linear and GitHub
sources. It plugs into the same import.

**Capacity of a period:**

1. Start with each member's working days in the period. Weekends and team holidays don't count.
2. Subtract their time-off days.
3. Multiply by allocation and ramp weight (Project 1 §11).
4. Add these up across members. The total is the period's **effective person-days**.

The throughput samples are scaled by the ratio of the period's effective person-days to the
**typical** effective person-days of the throughput history window. Two cases need care:

- **Past weeks with no time-off records** are treated as full capacity. The output then says
  "history not adjusted for time off before <date>". Over time, records build up and this gap
  closes.
- **The output always names its time-off sources**, for example "3 out (calendar), 1 out (manual)",
  or says "no time-off data".

### 7.4 Sprint commitment

**Next sprint:**

- With cycles enabled, it is the team's next Linear cycle.
- Without cycles, it is the next N working weeks (default 2).
- The candidate tickets are the issues already in that cycle.
- Without cycles, Bryan names the candidates in a session, or they are the top of the team's
  backlog.

**Unit:**

- Points only when estimates are configured and the Project 1 backtests show points are better
  calibrated than items: points' calibration must be closer to 85% than items' by more than
  5 percentage points.
- Items otherwise, including when there aren't enough backtest windows to compare.
- The output says which unit was chosen and why.

**Recommendation:**

- Run `how_many` over the sprint length, with samples scaled by the sprint's capacity ratio (§7.3).
- The range is P85 to P50: "commit to about 18–22 points (85% / 50% chance to finish)".
- Compare it with the total already pulled in:
  - above P50 is **likely over-committed**;
  - between P85 and P50 is a **stretch**;
  - at P85 or below is **comfortable**.

**Sprint what-if.** The fixed-date view (§7.6), with the sprint end as the date and the cycle's
issues in Linear sort order as the ranked list.

### 7.5 Fixed-scope forecast with scope growth

Each trial steps week by week from today.

1. **Work done.** Bootstrap-sample a week of the **project's** completed work. When the project has
   at least `min_history_weeks` (default 4) of work in progress, sample from its own last 8 weeks.
   Otherwise, sample the team's weekly throughput × the project's `share`. The share defaults to
   1 / the number of active tracked projects, and the output marks it **assumed**. Scale each
   sampled week by that week's capacity ratio.
2. **Scope discovered.** Bootstrap-sample a week of scope added to the project, dated by when issues
   joined the project (§7.2).
   - With at least `min_history_weeks` of project history, sample from the project's own history.
   - Otherwise, use the team's pooled added-to-done ratio from past completed projects, marked
     **borrowed from team history**.
   - With no past projects at all, use growth 0. The output then says "**scope growth unknown — the
     forecast assumes no new scope**", and the project gets a flag.
3. **Update.** Remaining = remaining − done + added. Finish when remaining ≤ 0, or stop at the
   104-week cap, which counts as "beyond".

**Outputs:**

- the finish date at P50, P85 and P95;
- the chance of finishing by the target;
- remaining scope now, plus the expected scope still to be found (the mean of the simulated added
  work);
- the history basis (own, borrowed or assumed).

**Backtests.** For every completed project with enough history, rerun the forecast as it would have
been at several past points, and record how often reality fell inside P85. This gives
`plan.backtest_calibration` per method: with growth and without growth. It shows whether modelling
growth actually helps this team.

**Units.** Items by default. Points follow the §7.4 rule. Unestimated issues in points mode count as
the team's median points per item, and the output shows estimate coverage.

### 7.6 Fixed-date forecast ("what fits by the date?")

The ranked list is the project's remaining issues in the order from §7.2. For each trial:

- simulate work done and scope added up to the date, as in §7.5;
- assume discovered scope **spreads evenly through the ranked list**. So the issue at cumulative
  size `s` is done if work done ≥ `s × (1 + g)`, where `g` = added ÷ initial remaining in that
  trial.

**Outputs:**

- per issue, the chance it is done by the date;
- its band: will make it ≥ 85%, coin flip 40–85%, won't make it < 40%;
- for any cut position, the chance that everything above it is done.

**The MVP is the Linear milestone (Bryan's choice).** The tracked number for a fixed-date project
is `mvp_chance`: the chance that every issue in the MVP milestone is done by the target. It
includes scope still being added to that milestone, modelled as in §7.5 from the milestone's own
growth, or borrowed from the project or team when the milestone is new.

- `mvp_chance` drives the flags, the status, the trend sparkline and the stakeholder update for
  fixed-date projects. The overall `chance` (all remaining project scope) is shown for information
  only.
- If no MVP milestone is set or found, the project shows "No MVP milestone set" in grey and gets
  an info flag. Until a milestone exists, its status in the stakeholder update reads "MVP not
  defined".
- On the page, MVP issues are marked. The draggable cut line is a what-if on top: by default it
  selects exactly the MVP milestone's issues. Dragging it selects the top N issues by rank instead,
  and labels the result "what-if cut". The page never saves a cut.

### 7.7 Tracking, flags and the dashboard

**Daily snapshots.** The sync schedule writes one snapshot per tracked project per day through
`write_snapshots`, with segment = project id. Each snapshot holds:

- `plan.project.chance` (by target);
- `plan.project.p50_date`, `p85_date` and `p95_date`;
- `plan.project.remaining`;
- `plan.project.added_4w` and `plan.project.done_4w`;
- the basis.

For fixed-date projects, it also holds `plan.project.mvp_chance`, the MVP's remaining and added
scope, and the band counts. For a fixed-date project, "the chance" in the flags below and in the
status mapping (§10.10) means `mvp_chance`.

**Flags** (code, from snapshots):

1. **Low chance.** The chance is below `min_chance`.
2. **Sharp drop.** The chance fell by at least `drop_points` within `drop_days`.
3. **Scope outrunning work.** Scope added exceeded work done in each of the last `growth_weeks`
   weeks.
4. **No target date** (info only).
5. **Thin data.** The basis is assumed, or scope growth is unknown.
6. **Stale data.** The latest snapshot is older than 1 working day.

Shown with `em plan flags [--json]`.

**Brief.** `em-brief` adds a "Projects" line when there is any flag, quoting the flag text. It
stays silent otherwise.

**Dashboard.** A new metric, `plan.projects_at_risk`, is the number of tracked projects with flag 1,
2 or 3. It has segment None, role `threshold`, red above 1 and yellow at 1. It joins the Planning
area in `config/health.yaml`. With no tracked projects it is grey, with the reason "No tracked
projects".

### 7.8 The planning page

`em plan build --out FILE [--json]` writes one self-contained HTML page. It has no external
resources, and all text is escaped. It contains:

- **A header:** team, "data as of", built time, and a stale banner. It reuses Project 3's staleness
  rules, including the inline script that shows the banner once refreshes stop.
- **The next sprint card (§7.4):** the range, capacity with its time-off sources (person-days
  only), what's pulled in, the over-commit status, and a link to the sprint what-if.
- **The project table:**
  - name;
  - kind;
  - target;
  - chance (the MVP chance for fixed-date projects), as a coloured dot plus text;
  - a 4-week trend sparkline;
  - flag text.

  Each row opens that project's what-if.
- **The what-if view per project:**
  - the switch between fixed scope and fixed date, opening on the project's kind;
  - the controls: target date, person-days out per week (±), scope growth (learned, none, or a
    custom multiplier), and the draggable MVP cut line (fixed date);
  - the outputs:
    - **fixed scope:** the chance by date, the trend, and a histogram of finish dates with the
      target marked;
    - **fixed date:** the banded ranked list with keys and titles, and the chance above the cut.

  The numbers update live.
- **Client-side simulation.** The page embeds:
  - the samples (throughput, scope-added and capacity per week);
  - the ranked issues (key, title, size);
  - the seed;
  - the server-side results.

  On load it shows the server results. When a control changes, inline JavaScript reruns the same
  algorithm with the same seed and labels the numbers "what-if". The JavaScript must match Python
  within 2 percentage points on test fixtures.
- **Privacy:** no names of people, no assignees, no per-person time off.

`em plan build` publishes to its own private artifact, separate from the dashboard. The sync
schedule rebuilds and republishes it after the dashboard, using the same guards as Project 3. A
failed build skips the republish, and a null URL or `republish: manual` skips it with a note.

### 7.9 Weekly stakeholder update

- **When.** On `update.weekday`, the **07:00 brief run** drafts it. That run already writes to
  Notion, and the sync schedule keeps its rule of never writing to Notion. The run uses the latest
  snapshots, from the previous evening's sync, and the draft says "data as of <time>". It asks
  `em plan report --json` for the facts:
  - per project: kind, status, range or MVP contents, what changed since last week, and flags;
  - the sprint summary.
- **The draft.** Claude writes one draft in plain language for finance, product leadership and
  senior tech leadership. Each project gets:
  - a status (**on track**, **at risk** or **off track**, mapped in code from chance and flags);
  - the forecast in words ("likely mid-March, very unlikely before March 1"), or the MVP contents
    by date;
  - what changed;
  - risks.
- **Rules for the draft:**
  - Every number comes from the report.
  - It never gives a single date and never mentions individuals or their time off. "Reduced
    capacity over the holidays" is fine.
  - Mitigations are left as a short placeholder for Bryan to fill in, unless he gave them in a
    session.
- **Delivery.** The draft is saved to the Drafts database as kind **stakeholder update** (§7.10)
  and shown in `em-approve`. Bryan edits, approves or skips it. When approved, it is posted to the
  configured Slack channel as Bryan. In Notion mode, it is added instead as a new dated section at
  the **top** of the configured Notion page, newest first, so the link stays the same and past
  updates stay below. Earlier sections are never edited. It expires after
  `draft_expiry_working_days`. Only one update draft exists per week: a second request in the same
  week replaces the pending draft.
- **On demand.** Bryan can also ask for an update in a session at any time. It follows the same
  rules and goes through the same approval.

### 7.10 Changes to Project 2 (approval flow)

- **Drafts database.** Add Kind "stakeholder update" and Channel values "Slack channel" and
  "Notion page".
- **`em-approve`:**
  - shows the full draft for editing;
  - on approval, posts to the channel or page;
  - records the sent status;
  - never posts anything that isn't approved.
- **Capabilities check.** It gains `slack_post_channel` and `notion_write_page`. Their fallbacks:
  - show the text for Bryan to copy;
  - write a Notion page under Bryan's own workspace instead.

### 7.11 Skills and schedule

- **`em-plan-setup`:**
  - track projects (it lists Linear projects and Bryan picks them and their kind);
  - set up the update channel;
  - publish the planning page once and record its URL;
  - explain time-off entry.
- **`em-plan`** answers planning questions using only `em plan ... --json` output:
  - "how much should we commit to?";
  - "are we on track for X?";
  - "what fits by March 6?";
  - chat what-ifs ("what if Ana is out next week?" runs the same command with the extra time off).

  It also offers the page link. It never computes or rounds numbers itself.
- **`em-plan-update`** drafts the weekly or on-demand stakeholder update (§7.9).
- **Time off in chat.** "Ana is off the 22nd to the 31st" leads to `em capacity pto add` after
  Bryan confirms. This is covered by `em-plan`.
- **Sync schedule.** After the dashboard steps:
  1. import calendar time off, read-only;
  2. write planning snapshots;
  3. build and republish the planning page;
  A failure in one step doesn't skip the others, except that a failed build skips the republish.
  Sync still never sends messages and never writes to Notion or Linear. Its Calendar access is
  read-only and used only for time off.
- **07:00 brief schedule.** On the update weekday it also drafts the stakeholder update (§7.9) into
  the Drafts database.
- **`em-brief`** gains the Projects line (§7.7).

## 8. Privacy rules

1. Time-off records are per-person data and live only in the data repo.
2. The planning page and stakeholder drafts show capacity as person-days or general wording. They
   never show names or individual time off.
3. Ticket keys, titles and project names may appear on the private page and in stakeholder drafts.
   Assignees never appear.
4. Stakeholder drafts are posted only after Bryan approves them.

## 9. Testing

- **Unit tests:**
  - capacity: working days, holidays, half days, ramp and allocation, and the source labels;
  - the time-off import: idempotent, and it never overwrites manual records;
  - the sprint recommendation and the over-commit status;
  - unit choice;
  - the scope-growth simulation: own, borrowed and assumed history, the horizon cap, and that a
    fixed seed gives fixed results;
  - fixed-date bands and the cut chance, including the spread of discovered scope;
  - each flag rule;
  - the status mapping;
  - `plan.projects_at_risk`.
- **Backtest tests** on synthetic completed projects, with and without growth.
- **A page snapshot test.** Synthetic data and a fixed timestamp give byte-identical HTML, apart
  from the built-time values.
- **A JavaScript parity test.** If Node is available, run the inline simulation on the fixtures and
  compare it with Python, within 2 percentage points. If Node isn't available, the test is skipped
  and says why.
- **Privacy tests.** Planted person names in time-off records never appear in the page, the JSON or
  the report.
- **Skill lint tests**, as in Projects 1–3. Every `uv run em ...` command in the skills must exist.

## 10. Calls I made (Bryan to check)

1. **Bands.** Will make it ≥ 85%, coin flip 40–85%, won't make it < 40%.
2. **Sprint range.** P85 to P50. Above P50 is "likely over-committed".
3. **Flag defaults.** Chance below 70%, a drop of 20 points within 14 days, scope outrunning work
   for 3 weeks.
4. **Discovered scope** is assumed to spread evenly through the ranked list (fixed date).
5. **Minimum history** is 4 weeks. Below that, the forecast borrows from team history and says so.
   With no history at all, it assumes no growth and flags it.
6. **Project share** of team throughput defaults to an even split across active tracked projects,
   marked assumed.
7. **Unit.** Items by default, points only when the backtests show they are better.
8. **Ranked order** is Linear's manual order in the project.
9. **The stakeholder update** goes out on Thursday mornings, as a Slack post by default.
10. **Status mapping.** On track is chance ≥ 70% with no flags 1–3. At risk is 40–70%, or any of
    flags 2–3. Off track is below 40%.
11. **The planning page** is a separate artifact from the dashboard.
12. **The MVP milestone** defaults to one named "MVP". Its target date is the default target.
13. **When the update is drafted.** The 07:00 brief run drafts it, using the previous evening's
    data. Sync stays free of Notion writes.
14. **Notion updates** are added as a new dated section at the top of one page, with past updates
    kept below.

## 11. Left to the builder

- HTML, CSS and JavaScript details within §7.8, including the histogram and cut-line interaction.
- Exact config and record shapes.
- The wording of status lines and flag texts, within §4 and §7.9.
- How the candidate list is chosen without cycles, within §7.4.
- A one-time re-fetch of Linear issue history to get the new project-membership fields.
- Dating scope by creation date for issues created directly inside a project.
- How the pooled added-to-done ratio becomes weekly samples.
- The random-number generator used for the JavaScript-to-Python parity check.
- Projects that span several Linear teams: forecast on this team's issues only, with a note on the
  page.
- Expiry handling for stakeholder drafts in `em-approve`.
