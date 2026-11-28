# EM Toolkit — Project 5: Per-person performance signals (private to Bryan)

Status: draft for Bryan's approval · Date: 2026-11-28 · Owner: Bryan (Engineering Manager)
Builds on Projects 1–4 (`2026-11-24-foundation-design.md`, `2026-11-25-ceremonies-design.md`,
`2026-11-25-health-dashboard-design.md`, `2026-11-27-planning-design.md`), all merged.

## 1. Intent

Bryan wants to notice early when someone on his team is struggling, so he can help before it
becomes a performance problem. In his experience the late-noticed cases had three things in common:

- slipping output;
- being stuck on work that should have taken less time;
- delaying asking for help.

He also needs evidence for calibration discussions. That means two things: whether someone's output
is in line with others at their level, and concrete evidence of impact, such as leadership and
project steering.

Everything here is visible only to Bryan. Every signal is a prompt for a conversation, never a
verdict.

The team is about 3 people, and per-person numbers over a few weeks are noisy. So the design
compares each person with their own normal, shows the context next to every number, and never
ranks people.

## 2. Goals

1. **Stuck work signal.** Flag an open ticket that has been in progress much longer than tickets of
   its size usually take. Flag it more strongly when it has also shown no visible movement for
   several working days. Being stuck and quiet together is the closest a tool can get to "stuck and
   not asking for help".
2. **Slipping output signal.** Flag a sustained drop against the person's own baseline, never a
   single bad week. The baseline starts after their ramp-up and is adjusted for availability (time
   off, allocation), with the context shown alongside.
3. **Signals surface in 1:1 prep.** They appear in the private prep brief for that person's next
   1:1, in a "Worth asking about" section with a neutral suggested question. They don't go to the
   07:00 brief. This was Bryan's choice.
4. **Evidence log per person.** A running record of impact that builds up all year:
   - suggestions found automatically, which Bryan accepts or dismisses in a session;
   - Bryan's own observations, from the 1:1 and retro capture that already exists.

   Every entry has a date, a link and a one-line description.
5. **Calibration packet.** On request, one private page per person covering a date range:
   - the evidence log grouped by theme (delivery, leadership, collaboration, growth);
   - the person's output against their own baseline;
   - output against peers at the same level, once peer ranges are enabled.

   Every claim is linked.
6. **Peer-level ranges, built but off.** When enabled, each of Bryan's reports gets a small set of
   output and flow measures shown as within, above or below the usual range for engineers at the
   same level in the company. The range comes from other teams' Linear and GitHub data that Bryan
   can read. It is off until Bryan confirms he has access and approval (§7.6).

## 3. Non-goals

- A performance score or rating per person.
- Showing anything to the person, their peers, other managers, or anyone but Bryan.
- Monitoring Slack, calendars, keystrokes, working hours per person, or anything beyond the work
  tools that already sync (Linear, GitHub) plus documents Bryan points the evidence finder at.
- Automatic actions on a signal: no messages, no tickets, no nudges to the person.
- Peer comparison for non-engineers, or across different levels.
- Writing anything into the HR tool or the company's calibration system. The packet is Bryan's
  input material.

## 4. Anti-goals (failure even if it works)

- **A ranking of people**, inside the team or across the company. No ordered lists of names.
- **A number without its context.** That means n, the weeks covered, time off, ramp status, and
  ticket sizes.
- **Unfair flags.** No flag during someone's ramp-up, no flag caused by time off, and no flag from
  a single week.
- **Model-made judgements** such as "low performer", "disengaged" or "not a team player". Signals
  state facts, and suggested questions are neutral and open.
- **Comparing someone against a range built from too few peers.** At least 5 people at that level
  are needed (§7.6), or the comparison against a different level doesn't happen.
- **An evidence claim without a link to its source.**
- **Per-person data outside company systems.** It never goes into the personal code repo, a
  claude.ai page, logs, or anything shared. Project 1 ruling R10 applies here too.

## 5. Constraints (decided)

| Topic | Decision |
|---|---|
| Approach | A: signals and the evidence log in `em`, with peer ranges built but switched off (Bryan picked A) |
| Where signals show | The private 1:1 prep brief for that person's next 1:1 (Bryan's choice) |
| What Bryan watches for | Slipping output; stuck on something that should have taken less time; delaying asking for help (Bryan) |
| Calibration needs | Output in line with others at the same level, and concrete evidence of impact such as leadership and project steering (Bryan) |
| Peer data | Other teams' Linear and GitHub, which Bryan may be able to read (Bryan). Off until he confirms access and approval. |
| Storage | Per-person data lives in the data repo (employer org). Packets and briefs live in Bryan's private Notion (Briefs database). Nothing goes on claude.ai pages. |
| Determinism | Every signal, range and suggestion comes from `em` code. Claude fetches documents, phrases text, and records what Bryan accepts. |

## 6. Approaches considered (Bryan picked A)

- **A. Signals and the evidence log in `em`; peer ranges built but off.** *Chosen.* This option:
  - catches stuck work early;
  - builds evidence all year, so nothing is forgotten by calibration;
  - keeps everything deterministic and tested;
  - lets peer ranges be switched on with one setting once Bryan is cleared.
- **B. Skills only, gathered when asked.** Cheap, but it has no early signals, nothing builds up,
  and the results depend on search quality. It misses the "catch it early" goal.
- **C. A, with peer comparison on from day one.** Faster for the first calibration. But it carries
  the works-council and data-access risk before either is checked.

## 7. Design

### 7.1 Configuration

**`<data>/config/people.yaml`** (data repo; written only through `em person` commands; setters
load, merge and save, following the P3 pattern):

- `stuck`:
  - `size_percentile`: 85;
  - `quiet_working_days`: 3;
  - `min_size_samples`: 8.
- `slipping`:
  - `min_baseline_weeks`: 12;
  - `window_weeks`: 4;
  - `drop_fraction`: 0.30.
- `evidence`:
  - `sources`: per source, `on` or `off`:
    - `linear_project_lead`
    - `milestones`
    - `cross_team_reviews`
    - `incidents`
    - `design_docs`
    - `manual`
  - `incident_label` (default `incident`);
  - `docs_locations` (Notion database ids or Google Drive folder ids to search).
- `peers`:
  - `enabled: false`;
  - `approved_on`;
  - `approval_note`;
  - `min_peers: 5`;
  - `window_weeks: 26`;
  - `teams`: the other Linear team ids and GitHub repos to read;
  - `levels`: engineer identity → level. An identity is a GitHub login and/or a Linear user id.
    Bryan's reports' levels live in the team config `Person.level`, a new optional field.

**Commands:**

- `em person set KEY VALUE`
- `em person show-config [--json]`
- `em person peers enable --approved-on DATE --note TEXT`
- `em person peers disable`
- `em person levels set IDENTITY LEVEL`
- `em person levels import --file F`

### 7.2 Stuck work

For each open issue assigned to a current team member, in a started state:

- **In progress for** is the working days since the issue first became active. The timeline
  already tracks this.
- **Usual for its size** is the team's P`size_percentile` cycle time for issues of the same
  estimate. It comes from Project 1's `estimation.cycle_time_by_size` rows (`extras.p85`).
  - For unestimated issues, or sizes with fewer than `min_size_samples` completed issues, use the
    team's overall P85 cycle time, and say "(all sizes)".
  - With no history at all, there is no signal.
- **Last movement** counts only activity by the assignee (my call: "quiet" means the assignee
  hasn't moved it or asked for anything). It is the latest of:
  - an issue history entry made by the assignee. Sync adds the history `actorId`.
  - a comment by the assignee. Sync adds comment authors and times, but never comment text.
  - a linked PR authored by the assignee that was opened, or had a commit pushed or a review
    requested.

  Excluded: cycle rollovers, bot activity, and edits by anyone else, including Bryan. Where sync
  data from before this change has no actor, that activity counts as unknown. The signal then
  reads "last attributable movement".
- **Signal levels:**
  - `long`: in progress longer than "usual for its size";
  - `long_and_quiet`: `long` and no movement for at least `quiet_working_days` working days.
- **Context, always shown:**
  - time off overlapping the period (Project 4 time-off records);
  - whether the issue is blocked by another open issue (Linear relations);
  - whether its estimate changed after start.
- **No signal** for:
  - people inside their ramp-up period (Project 1 tenure);
  - issues in a state Bryan's config marks as waiting, such as "In review" or "Blocked". That case
    shows as context only.

**Command:** `em person stuck [--person ID] [--json] [--now ISO]`.

### 7.3 Slipping output

**Series.** Per person, one weekly series of completed work, divided by the person's
**availability** that week. My call is one series, so the flag rate doesn't double:

- The series is items, unless estimates are configured and Project 4's unit choice is points; then
  it is points.
- Availability is working days minus time off, times allocation, from Project 4 capacity per
  person. Allocation uses the value in force that week (see Role changes, below).
- Weeks with availability under 0.4 are excluded, with a note.
- A week is **availability known** when time-off data covers it for that person. That means a
  manual record exists, or the calendar import covered that week for that person.
  - The sync's calendar import also looks back 8 weeks, so past time off is captured, not only
    future time off.
  - Weeks that aren't known are marked "availability unknown".

**Baseline.**

- It starts at the end of the ramp-up.
- It needs at least `min_baseline_weeks` (default 12) closed weeks.
- Below that, the status is `not_enough_history`.
- It is recomputed only when Bryan asks or records a role change, following Project 1's baseline
  rules.

**Signal.** `slipping` fires when both of these hold:

- the median of the last `window_weeks` (default 4) is at least `drop_fraction` (default 30%)
  below the baseline median;
- one of Project 1's XmR rules fires on the series, or at least 3 of the 4 weeks fall below the
  baseline's lower quartile.

A single bad week never fires it. It also never fires unless at least 3 of the 4 window weeks have
known availability. Otherwise it reports "not enough time-off data to judge", so an unrecorded
holiday can't look like a slump.

**Role changes (my call).** `em person role-change PERSON --on DATE --allocation F --level L
--note TEXT` records a dated change. The baseline restarts at a role change, and allocation and
level are read as of each week. Without a recorded change, the current team-config values apply to
every week.

**Context, always shown:**

- the weeks used;
- the baseline n;
- time off and availability per week;
- the mix of ticket sizes, because big tickets mean fewer items;
- review load, since reviews given can rise while items fall;
- whether the person is the assignee on any `long` stuck issue.

**Command:** `em person slipping [--person ID] [--json] [--now ISO]`.

### 7.4 In the 1:1 prep

`em-prep` (Project 2) gains a **"Worth asking about"** section for report 1:1s. It is filled from
`em person signals --person ID --json`, which combines §7.2 and §7.3 for one person.

- **Stuck issues.** Each shows:
  - key and title;
  - days in progress against the usual for its size;
  - days since the last movement;
  - context;
  - a neutral suggested question, from a fixed template set in code, for example:
    - "Anything slowing down ABC-123? Want a second pair of eyes?"
    - "How's ABC-123 going? It's been running longer than similar tickets."
- **Slipping output.** Shown as plain facts with context, for example: "Items done per available
  week: 1.5 over the last 4 weeks vs about 3 usually (12-week baseline). 2 of those weeks had time
  off."
- **Suggested questions.** From the template set, for example: "How's your workload feeling? Is
  anything getting in the way?"
- **No signal.** The section is omitted when there's nothing to raise.
- **Where it goes.** Only to the private Briefs database, the same as the rest of the prep brief.
  Never to the shared 1:1 page.

### 7.5 Evidence log

**Record.** `EvidenceEntry` lives in the data store, one per item. Fields:

- `id`
- `person`
- `date`
- `theme`: one of `delivery`, `leadership`, `collaboration`, `growth`
- `kind`
- `title` (one line)
- `link`
- `source`: one of `linear_project_lead`, `milestones`, `cross_team_reviews`, `incidents`,
  `design_docs` or `manual`
- `status`: `suggested`, `accepted` or `dismissed`
- `note` (Bryan's)
- `found_at`

Ids are deterministic (source + source id + person), so re-running a finder is idempotent and
never resurrects a dismissed entry.

**Finders, run daily by `em person evidence find`:**

| Source | Finds | Theme |
|---|---|---|
| `linear_project_lead` | Projects the person leads, needing the project `lead` field (new in sync) | leadership |
| `milestones` | Milestones or projects they lead that completed, with target vs actual | delivery |
| `cross_team_reviews` | Reviews the person gave on PRs outside the team's repos, one entry per quarter with the count. My call: a narrow GitHub search by reviewer (the person's own reviews only). It stores only the count per repo and a search link, never other people's PRs. That is why it doesn't need the peer switch. | collaboration |
| `incidents` | Issues with `incident_label` they owned or resolved | leadership |
| `design_docs` | Documents they wrote in `docs_locations`, fetched by Claude through Notion or Drive (read-only) and passed to `em person evidence import --source design_docs` | leadership |
| `manual` | Two routes. First, impact Bryan states himself in a session; these are accepted immediately. Second, impact the 1:1 and retro capture extracts. Project 2 capture gains an "impact" item type, which lands as `suggested`, because capture runs unattended and Bryan should confirm it. Following the Project 2 rule, the evidence quote stays in Bryan's private Notion. The entry holds only a one-line title, the theme, and a link to that private note. | any |

**Review.**

- `em-person-evidence` (skill) lists the suggested entries per person. Bryan accepts, dismisses or
  edits the theme or note in a session.
- The `em person evidence accept|dismiss|edit ID` commands record his choice.
- The 1:1 prep brief shows "N new evidence suggestions for <person>" as a single line.

### 7.6 Peer-level ranges (built; off by default)

**Turning it on.** `em person peers enable` records `approved_on` and `approval_note`. Until then
every peer command returns `status: disabled` with the reason "Peer comparison is off until access
and approval are confirmed".

**Data.**

- Sync reads the `peers.teams` Linear teams and GitHub repos with Bryan's existing tokens,
  read-only, into the data repo.
- These are the same record types, marked as other-team.
- Only the fields needed for the measures are kept.

**Measures.** Over `window_weeks` (default 26), per engineer, each adjusted for availability where
time-off data exists, otherwise marked "not adjusted":

- items completed per available week;
- median cycle time for items sized 1–3 points, or for all items when estimates aren't used;
- PRs merged per week;
- reviews given per week.

**Range.**

- For each level, the 25th–75th percentile across engineers at that level who have at least 8
  active weeks.
- Fewer than `min_peers` engineers at a level means status `not_enough_peers` for that level.
- Bryan's own reports are included in the range for their level.

**Output.**

- For each of Bryan's reports and each measure, one of:
  - `within` the usual range;
  - `above` it;
  - `below` it.
- Each result also carries the level, the number of peers and the weeks covered.
- It never lists, names or ranks peers, and never shows their individual values.
- **Command:** `em person peers compare --person ID [--json]`.

**Caveat, always shown:** "Output depends on the kind of work. Compare within the same kind of role
before drawing conclusions."

### 7.7 Calibration packet

`em person packet --person ID --from DATE --to DATE --json` gives the facts:

- accepted evidence grouped by theme;
- output against the person's own baseline per quarter;
- the peer comparison if enabled, otherwise "Peer comparison is off";
- time off, ramp periods and role changes in range.

Signals are not recorded or counted in packets (my call). Signals are conversation prompts, not a
performance record.

`em-person-packet` (skill) writes it as a private Notion page in the Briefs database (kind
`calibration`). Rules for that page:

- every evidence line links its source;
- the summary paragraph only restates entries; Claude adds no claims of its own;
- it is never written to shared pages, Slack or email.

### 7.8 Skills and schedule

- **`em-person-evidence`:** review suggested evidence; add manual evidence ("Ana ran the incident
  review well", with a link).
- **`em-person-packet`:** build a calibration packet for a person and date range.
- **`em-prep`:** gains the "Worth asking about" section and the evidence-suggestion line.
- **`em-capture`:** gains the "impact" item type for report 1:1s and retros.
- **Sync schedule.** After the existing steps, it runs:
  - `em person evidence find`;
  - the read-only document search for `design_docs`, then `em person evidence import`;
  - when peers are enabled, the peer sync.

  The sync still never sends anything and never writes to Notion or Linear.
- **`em-person-setup`:** sets levels, evidence sources and docs locations. It explains the peer
  switch and the approval check.

## 8. Privacy rules

1. All per-person data and evidence lives in the data repo or Bryan's private Notion. Nothing goes
   in the code repo, on claude.ai pages, in logs, on shared pages, in Slack or in email.
2. Peer data is used only to compute level ranges. It is never displayed, exported or used to
   describe a named peer.
3. Signals and packets never contain judgements about character or motivation. They contain facts,
   context and neutral questions.
4. Code tests use synthetic people only.
5. Peer comparison stays off until Bryan records an approval. The recorded date and note show when
   and why it was turned on.
6. **Retention (my call).** `em person forget PERSON` deletes a person's evidence, role changes
   and levels from the current data, for use when someone leaves or asks. Git history on the data
   repo still holds old versions. The command says so, and says an admin can purge that history
   if the company's retention rules require it.

## 9. Testing

- **Unit tests:**
  - stuck-work levels, the size fallback, last-movement sources, waiting states, ramp exclusion and
    time-off context;
  - availability-adjusted series, low-availability exclusion, baseline minimums, and a slipping
    signal that needs both the drop and a rule, with a single bad week never firing;
  - evidence finders, with idempotent ids, dismissed entries never resurrected and themes;
  - peer ranges: the minimum-peers gate, the 25th–75th percentile band, disabled status, and no
    peer names or values in any output;
  - the packet assembly.
- **Privacy tests.** Planted peer names and values never appear in compare, packet or prep JSON.
  Person signals never appear in any team-level output: dashboard, planning page or report.
- **Skill lint tests,** as in Projects 1–4. Every command must exist. Suggested questions come only
  from the code template set.

## 10. Calls I made (Bryan to check)

1. **Stuck work.** Longer than the team's P85 for the ticket's size counts as `long`. Adding no
   movement for 3 working days makes it `long_and_quiet`.
2. **Slipping output.** It needs at least 12 baseline weeks after ramp-up, the last 4 weeks' median
   30% or more below baseline, and a control-chart rule (or 3 of 4 weeks below the lower quartile).
3. **Availability adjustment.** Weeks under 40% availability are left out.
4. **Suggested questions** come from a fixed, neutral template set in code.
5. **Evidence themes.** The four themes are delivery, leadership, collaboration and growth.
6. **Evidence sources.** The defaults and the "impact" capture type are as listed in §7.5. Each
   source can be switched off.
7. **Peer ranges.** These use the 25th–75th percentile band, need at least 5 peers at the level and
   cover 26 weeks. Bryan's reports are included in their level's range.
8. **Packets** go to the private Briefs database as kind `calibration`.
9. **"Quiet"** counts only the assignee's own activity, so cycle rollovers, bots and other people's
   edits don't reset it.
10. **One output series** (items, or points when that's the team's unit), so a flag isn't twice as
    likely.
11. **Unknown time off.** Slipping needs known time-off coverage for at least 3 of the 4 window
    weeks. The calendar import looks back 8 weeks.
12. **Captured impact.** Impact extracted from 1:1s and retros lands as a suggestion for Bryan to
    confirm. The quote stays in his private Notion.
13. **No signal history.** Signals aren't recorded or counted in packets.
14. **Cross-team reviews** use a narrow search of the person's own reviews, storing only counts.
15. **Role changes** are dated records that restart the baseline. Allocation and level are read as
    of each week.
16. **Forgetting a person.** `em person forget` deletes a person's records. Git history is noted as
    a limit.

## 11. Left to the builder

- Exact config and record shapes.
- The wording of the suggested-question templates, within §4.
- How the Linear project `lead` field and other-team data are added to sync.
- The Notion layout of the packet page.
