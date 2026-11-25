# EM Toolkit — Project 2: Ceremony follow-up + 1:1 prep

Status: approved (amended by build rulings P1–P16) · Date: 2026-11-25 · Owner: Bryan (Engineering Manager)
Builds on: `2026-11-24-foundation-design.md` (Project 1, merged)

## 1. Intent

Bryan wants recurring meetings to stop depending on his memory. After each meeting, whatever
was agreed is captured and tracked. Before each meeting, he gets a brief with what matters.
Anything that would go out to another person waits for his approval.

Meetings in scope: **1:1s with his reports, 1:1s with his own manager, retros, and team syncs
(dailies).** Other meetings can be added later.

## 2. Goals

1. **1:1 prep brief** for each report 1:1, covering:
   - open action items since the last 1:1, both Bryan's and theirs;
   - the development topics agreed in the last performance review cycle, and when each was last discussed;
   - recent metrics as plain facts against the person's own history (see §7.10);
   - "how they're doing": what came up about wellbeing, morale or team chemistry in recent 1:1s, as threads Bryan can pick up when he asks in person;
   - the topics the report added in advance.
2. **Shared 1:1 pages:** one Notion page per 1:1, generated automatically, visible only to Bryan and that report. It holds the agreed action items and a section where the report adds topics in advance.
3. **Capture after each meeting:** decisions, action items (with owner and due date), blockers and observations are extracted from the meeting notes (Granola or Gemini).
4. **Retros:** action items are proposed as Linear tickets, which Bryan approves. A retro summary page is kept for each retro. Before each retro, a brief shows the status of last retro's tickets, the themes that keep coming up, and related team metrics.
5. **1:1 with Bryan's manager:** a prep brief covering commitments both ways plus a managing-up summary. Capture goes to private notes only.
6. **Dailies:** only blockers and explicit commitments are extracted.
7. **One private action items database** in Notion is the single tracker for every item that isn't a Linear ticket.
8. **Nudges:** drafts for overdue items owned by others, approved by Bryan in a Claude session.
9. **The 07:00 weekday brief:**
   - today's meetings, each with its prep brief;
   - blockers from the previous working day's syncs;
   - Bryan's own overdue items;
   - meetings whose notes couldn't be found;
   - everything waiting for approval.

## 3. Non-goals

- Red/green per-person performance signals (Project 5). Here, metrics are plain facts only.
- Team surveys and team-level psychological safety (Project 3).
- Sprint planning (Project 4).
- A pre-1:1 check-in for reports. Bryan asks how they're doing in person.
- Chasing Bryan's manager. Manager-owned items are listed for Bryan only, never drafted as nudges.
- Supporting any one retro platform. The toolkit reads recordings or a board export Bryan provides.

## 4. Anti-goals (failure even if it works)

- Anything sent, shared, or created in someone else's view without Bryan's approval. That covers messages, Linear tickets and new content on shared pages. The only exceptions are:
  - Bryan's own brief to himself;
  - creating the next 1:1 page with its **Development focus** (topics already agreed with the report in
    the review cycle) and the empty **Your topics** section, which happen automatically (decided by Bryan);
  - the **Agreed actions** on a shared 1:1 page (§7.4), which are written only after Bryan approves the capture.
- Private notes, observations, or another person's items appearing on a report's shared page.
- An action item invented from vague talk. Unclear owner or commitment means Bryan is asked, never a guessed item.
- The same item captured twice, or one meeting processed twice.
- Any number written by the model. Metrics and working-day arithmetic come from `em`.
- Transcripts or meeting notes copied anywhere outside the meeting-notes tool and Bryan's Notion. Per-person content must never enter the personal code repo (Ruling R10 from Project 1).

## 5. Constraints (decided)

| Topic | Decision |
|---|---|
| Approach | Skills on claude.ai connectors, with Notion as the memory. `em` code is used only where results must be exact (§6). |
| Connectors | Notion, Google Calendar, Google Drive/Docs, Gmail, Slack, Linear, Granola. Configured once on claude.ai so they carry over to cloud runs. |
| Notes sources | Granola (official connector: it exposes structured notes, not raw transcripts; the free plan covers only the last 30 days) or Gemini (meeting notes saved as Google Docs). Configurable per person or meeting type. |
| Approvals | Daily batch in a Claude session (`em-approve`). The 07:00 brief lists everything pending, and Bryan replies, e.g. "send 1 and 3, skip 2". Cloud runs only draft; they never send to others. |
| Retro actions | Become Linear tickets (label `retro`), created only after approval. Their status is tracked from Linear. |
| Shared 1:1 page | A Notion database of per-meeting pages, each shared only with Bryan and that report. Generated automatically. |
| Recording | Recording 1:1s requires the other person's consent and may need works-council approval. Bryan checks this with his company. The toolkit works without recordings too (§7.3, manual notes). |
| Privacy | Per-person content lives in Notion, Google and the meeting-notes tool, which are company systems. Config that names people lives in the data repo (R10). |

## 6. Approaches considered (Bryan picked A)

- **A. Skills on connectors, Notion as the memory, small `em` additions for exact parts.** *Chosen.*
  - Least code to own.
  - Sensitive notes stay in Notion and Google.
  - Reuses Project 1's skills, scheduling and determinism rules.
- **B. A Python app calling each service's API directly, with the Claude API for extraction.**
  - More repeatable plumbing.
  - Needs company-approved OAuth apps for Google, Notion and Slack, plus API billing.
  - Roughly three times the build, and against the "connectors for AI parts" decision.
- **C. Notion automations or Zapier, with Claude only for extraction.**
  - Adds another vendor in the path of 1:1 content.
  - Logic is scattered and hard to test.

## 7. Design

### 7.1 Notion structure (created by `em-ceremonies-setup`)

All of this sits in a page tree private to Bryan, except the shared 1:1 pages.

| Database | Visible to | Purpose | Key properties |
|---|---|---|---|
| **1:1 Pages** (one inline database per report, inside that report's shared parent page — Ruling P12) | Rows inherit the parent page's sharing: Bryan and that one report only | The shared agenda and agreements for one 1:1 | Person, Date, Calendar event id, Status (upcoming / held / captured) |
| **Private Notes** | Bryan | Bryan's notes per meeting: observations, wellbeing threads, decisions | Meeting type, Person (if any), Date, Event id, Notes source link |
| **Action Items** | Bryan | The single tracker | Title, Owner (Bryan / report / manager / other), Person, Source type (1:1, manager 1:1, retro, daily), Source meeting (event id), Due, Status (open / done / dropped), Created, Last nudged, Confidence, Evidence (a short quote, max 200 characters) |
| **Growth Plans** | Bryan | Development topics per person per review cycle | Person, Cycle (e.g. "2027 H1"), Topic, Agreed on, Last discussed |
| **Retro Summaries** | Bryan | Went well / didn't / themes / links to tickets | Date, Themes (multi-select), Ticket links |
| **Drafts** | Bryan | Everything waiting for approval | Kind (nudge / agenda reminder / Linear ticket), Recipient, Channel (Slack / email / Linear), Text, Related item, Status (pending / approved / sent / skipped / expired), Created |
| **Captured Meetings** | Bryan | Idempotency ledger | Event id, Type, Captured at, Notes source, Result (ok / no notes / asked) |
| **Briefs** | Bryan | One page per 07:00 brief and per prep brief | Date, Kind, Meeting event id |

**Sharing (my call):** Notion's API and connectors can create and edit pages but cannot change who
a page is shared with. So `em-ceremonies-setup` creates one **parent page per report**
("1:1 — <name>") inside the 1:1 Pages database area. Bryan shares each parent page **once, by hand**,
with that report. Every 1:1 page is created under its person's parent and inherits that sharing.
The parent page ids are stored in config per person. Before any write, the toolkit checks that the
target page's parent is that person's configured parent page (privacy rule 8.1); it never relies
on a property value for access. Reports need a Notion account in the company workspace.

Growth plans are entered by Bryan after each review cycle (`em-prep` can help draft them from
the review doc, which Bryan pastes or links). `em-ceremonies-setup` writes all database ids into
the data-repo config (§7.11).

### 7.2 Meeting classification

1. **Fetching events:** each run fetches Calendar events for the window it needs:
   - capture runs: events that ended in the last 24 h;
   - the 07:00 brief: today's events and tomorrow's 1:1s.
2. **Classifying:** `em meetings classify --events FILE.json --json`, which is deterministic and tested, applies rules from the data-repo `config/ceremonies.yaml`:
   - **report 1:1**: exactly two attendees, Bryan plus a person in the team identity map (matched by email);
   - **manager 1:1**: two attendees, Bryan plus the configured manager email;
   - **retro**: title matches a configured regex (default `(?i)retro`);
   - **daily**: title matches a configured regex (default `(?i)daily|stand-?up|sync`), with team members attending;
   - anything else is ignored.
3. **Edge cases:** declined or cancelled events are ignored. An event matching more than one rule takes the first match in the order above.

### 7.3 Finding the notes

For each classified meeting, the source is resolved by its configured notes source:

1. **Granola:** search the Granola connector by time window and attendees or title.
2. **Gemini:** search Drive for the "Notes by Gemini" document attached to the event, or matching its title and date.
3. **Manual:** Bryan pastes notes or a retro board export into the session when asked.

Capture is attempted from 15 minutes after the meeting ends and retried on every capture run
until the next working day's 07:00 brief (my call; notes tools often publish late). If nothing is
found by then, the meeting is recorded as "no notes" and appears in that brief:
"No notes for 1:1 with Alex (Tue): paste them, or skip." The toolkit never guesses from the
calendar alone.

### 7.4 Capture (skill `em-capture`, run by the cloud schedule and on demand)

**Extraction output (fixed JSON schema):**
- decisions;
- action items: text, owner, due, confidence, evidence quote;
- blockers (dailies only);
- observations: wellbeing, morale, chemistry (1:1s only);
- growth-topic mentions, with the topic name;
- retro went-well, didn't-go-well and themes (retros only).

**Extraction rules:**
- Owner must be explicit or unambiguous from the notes. Otherwise confidence is low.
- Due is taken from the notes. Otherwise, for report 1:1 items, it defaults to the next scheduled 1:1 with that person (my call). For dailies, it defaults to the next working day.
- Low-confidence items are not added. They go to the brief as questions: "Did Sam commit to X?"
- Dailies: only blockers and commitments with a named owner.
- **Existing items (my call):** extraction receives the open items relevant to the meeting (for a
  1:1: that person's items in both directions; for a manager 1:1: items with the manager; for a
  daily: the team's open daily commitments), each with its id. It returns **updates** to those items
  (done / dropped / progress note / new due date) as well as **new** items. A restated open item
  becomes an update, never a new row. Updates to the private database apply immediately; ticking
  the matching to-do on a shared page waits for approval like any shared-page write.
- **Closing items** also happens three other ways: the report ticks a to-do on their shared page;
  Bryan says so in a session ("done A12", "drop A15", by item id) during `em-approve` or `em-brief`; or a retro
  ticket's Linear status becomes done.

**Where outputs go:**

| Meeting | Outputs |
|---|---|
| Report 1:1 | Action items DB; Private Notes (observations, decisions); Growth Plans "last discussed" updated; agreed action items appended as to-dos to that person's shared page (see the gate below) |
| Manager 1:1 | Action items DB; Private Notes |
| Retro | Retro Summaries page; one Draft per action item (kind Linear ticket): created in the team's Linear team (`linear_team_id` from the team config), label `retro`, no cycle, no priority or estimate, no due date, a description linking the retro summary. Assignee = the named owner mapped through the identity map; if no clear owner, the draft shows "unassigned" and Bryan can assign it or approve it unassigned in `em-approve` |
| Daily | Blockers saved to Private Notes for the next brief; commitments saved to the Action items DB (source daily) |

**Gate on shared pages (my call):** cloud runs capture into Bryan's private databases
immediately. The to-dos on a report's shared page are written only after Bryan approves the
capture in `em-approve`, where it shows as one approval line per 1:1. This keeps "nothing in
someone else's view without approval" literal.

**Pasted notes:** notes Bryan pastes for a "no notes" meeting are a normal capture of that event,
replacing its "no notes" row.

**Idempotency:**
- One Captured Meetings row per event id. A meeting that already has a row is skipped unless Bryan asks to re-capture.
- On re-capture, items from the earlier capture of that event are replaced, not duplicated.

**Two-way completion:** when a report ticks a to-do on their shared page, the next capture run
marks the matching Action Item done. Notion to-dos carry no hidden metadata, so each to-do ends with a
short visible tag like `[A12]`. If a report edits the tag away, the match falls back to the text,
and an unmatched tick is shown to Bryan instead of guessing.

### 7.5 Generating the next 1:1 page

After a report 1:1 is captured, or in the 07:00 run for any 1:1 tomorrow that has no page yet,
a 1:1 Pages entry is created for the next scheduled occurrence. It has these sections:
- **Agreed actions:** to-dos for that person's open items, in both directions (approval-gated).
  em-brief queues one `shared_page_update` draft per new page listing them; items owned by the manager,
  team members or others never appear on a report's page (Ruling P13). Pages are created by em-brief only (P10).
- **Development focus:** that person's current growth topics, shown automatically, with no approval needed (decided by Bryan: they were agreed with the report in the review).
- **Your topics:** empty, for the report to fill.
- **Notes:** empty, and private notes never go here.

If `config/ceremonies.yaml` names an existing Notion template, the page is created from it, and
the sections are found by their headings.

### 7.6 Prep briefs (skill `em-prep`)

- **Generation:** a brief is generated for each of today's meetings in the 07:00 run, or on demand. It is saved to the Briefs database (private) and linked from the morning brief.
- **Report 1:1:** the five parts in §2.1:
  - "Metrics worth a look" shows `em person facts` output verbatim (§7.10), ordered by the largest relative change against the person's own history, with no colours.
  - "How they're doing" quotes or summarises observations from the last 3 private notes for that person, each with its date.
- **Manager 1:1:**
  - commitments both ways;
  - team highlights from `em`: metrics with signals in the latest period, current DORA bands, overdue retro tickets;
  - wins: Linear projects completed since the last manager 1:1;
  - risks: open signals, overdue items.
- **Retro:**
  - last retro's tickets and their Linear status, with tickets still open after 2 retros marked stale;
  - recurring themes across the last 4 retro summaries (a theme counts as recurring if it appears 2 or more times);
  - related team metrics from `em query`, for themes mapped to metric areas in config.
- **Daily:** no prep brief.

### 7.7 Nudges

`em nudges due --items FILE.json --today DATE --json` is deterministic and tested. It decides
which items need a draft:

| Item | When a draft is made |
|---|---|
| Report-owned, from a 1:1 | Due date has passed |
| Daily commitment | More than 2 working days overdue |
| Bryan-owned | Never drafted; listed in the brief as "your overdue items" |
| Manager-owned | Never drafted; listed for Bryan only |
| Linear tickets (retro actions) | Never drafted; tracked through their Linear status |
| Owner "other" (not Bryan, a report, the manager, or a team member in the identity map) | Never drafted; listed for Bryan only |

**Throttling:**
- At most one nudge per item every 3 working days.
- At most 2 nudges per person per day. Further items for that person are merged into one message.

**Drafts:**
- The text is friendly, short and specific: item, where it was agreed, due date.
- Default channel is a Slack DM using the person's Slack id from the identity map; email if configured
  for that person. A team member with no Slack id or email in config is listed for Bryan instead.
- **Agenda reminders:** the day before each report 1:1, a draft reminder asks the report to add topics to their page. These are approved in the same daily batch (my call, so nothing goes out unapproved).
- Working days use the team's timezone. Weekends are excluded. A holiday list in config is optional.

### 7.8 Approvals (skill `em-approve`)

Reads every pending Draft plus every pending shared-page update and shows them as one numbered
list. Bryan replies in plain language ("send 1 and 3, skip 2", "edit 4: …"). Then:
- approved messages are sent as Bryan through Slack or Gmail;
- approved Linear tickets are created;
- approved shared-page to-dos are written;
- each Draft's status is updated.

Nudge and agenda-reminder drafts expire after 3 working days (status `expired`), so stale nudges are never
sent. Linear-ticket and shared-page drafts never expire; the brief shows their age (Ruling P15). Drafts
waiting on a manual step (copy-paste, Gmail draft, manual ticket) stay `approved` and are listed until
Bryan confirms. Open questions and "no notes" meetings are resolved with "yes N", "no N", "skip N" or
"paste N" (Ruling P16). Action-item ids come from a Notion Unique ID property, normalized to `A12` (P14).
Nothing
is ever sent or written without an explicit approval in the current session.

### 7.9 The 07:00 brief (skill `em-brief`, cloud schedule)

1. A Briefs page is created with:
   - today's meetings, with links to their prep briefs;
   - blockers from the previous working day's dailies;
   - Bryan's overdue items;
   - manager-owned open items;
   - meetings with no notes, and low-confidence questions;
   - the pending approval count.
2. Bryan gets a Slack DM to himself with the link and a 3-line summary.
3. When Bryan opens Claude and runs `em-approve` (or just says "approvals"), the session takes over.

### 7.10 `em` additions (Python, tested)

- **`em person facts --person ID [--team T] --json`:** deterministic, from the existing store.
  - For the last 4 complete weeks against the 8 weeks before them, it reports:
    - items completed (assignee);
    - PRs merged (author);
    - reviews given (reviewer, non-self, non-bot);
    - median cycle time of their completed items.
  - Output per fact: current value, previous median, n, and the ramp flag (inside the ramp period, from Project 1's tenure data).
  - It requires the `people` section to be confirmed and the person to be a member in the window. Otherwise the status is `not_configured`.
  - Plain values only: no signals, no bands, no ranking.
- **`em meetings classify`** (§7.2).
- **`em nudges due`** (§7.7), including working-day arithmetic.
- Inputs and outputs are JSON. These commands never call external services; skills fetch the data through connectors and pass it in.

### 7.11 Configuration (data repo, per Ruling R10)

`<data>/config/ceremonies.yaml`:
- manager email;
- meeting classification rules;
- notes source per meeting type, with per-person overrides;
- capture timing (15 min / 4 h);
- nudge settings (thresholds, throttles, channels, per-person Slack or email);
- optional holiday list;
- Notion database ids and the optional template id;
- the theme-to-metric-area map.

Pydantic model with `extra="forbid"`, loaded by `em`.

### 7.12a Capability spike (first build step)

Before building on them, the plan verifies each connector capability against the real
connectors, with fallbacks if one is missing:

| Capability | Fallback if missing |
|---|---|
| Notion: create a page under a given parent; append to-do blocks; read to-do checkbox state | Two-way completion is dropped; closing happens via Bryan in a session only |
| Slack: send a DM as Bryan to another user | Drafts are delivered as Gmail drafts, or shown for Bryan to copy |
| Gmail: send as Bryan | Create Gmail drafts that Bryan sends himself |
| Granola: find notes by time and attendees from a cloud run; notes detailed enough for owner and due | Use Gemini docs or manual paste for that meeting type |
| Linear: create an issue with label and assignee | Show the ticket text for Bryan to create by hand |

The spike results are recorded in `docs/ceremonies-capabilities.md`, and the skills follow them.

### 7.12 Schedules (Claude cloud scheduled tasks, connectors enabled)

- **07:00 weekdays:** `em-brief`. This also generates prep briefs, creates tomorrow's 1:1 pages, and drafts agenda reminders and nudges.
- **Every 2 h on weekdays (e.g. :37, offset from the `em run` schedule):** `em-capture` for meetings that ended.
- Both tasks select the code repo and the data repo (read-only for config). They never push to the code repo. They write only to Notion.

### 7.13 Skills

- `em-ceremonies-setup`: creates the Notion structure, collects the manager email and notes sources, and writes `ceremonies.yaml` via `em`.
- `em-capture`, `em-prep`, `em-brief`, `em-approve`: as described above.

All follow Project 1's skill rules: shared `SKILL.md`, no agent-specific tool names, numbers only from `em`.

## 8. Privacy rules (binding on every skill)

1. Before writing to a shared 1:1 page, verify its Person property is the intended report, and write only that person's agreed items.
2. Private Notes, observations and briefs are never written to shared pages, Slack (except Bryan's DM to himself) or email.
3. Notes or transcripts are never copied anywhere. Only extracted items and short evidence quotes (max 200 characters) are stored, in Bryan's private Notion.
4. Nothing per-person goes into the code repo, logs, or `em` output files outside the data repo.

## 9. Testing

- **`em` additions:** unit tests with synthetic fixtures (classification edge cases, working-day arithmetic across weekends and holidays, throttling, `person facts` against hand-computed values, ramp flag).
- **Extraction quality:** a small synthetic evaluation set in `tests/fixtures/ceremonies/`:
  - 6 meeting notes (2 report 1:1s, 1 manager 1:1, 1 retro, 2 dailies);
  - expected items, including vague talk that must NOT become an item.
  
  A script runs `em-capture`'s extraction prompt over the set for a manual check, plus a checklist in docs. It is not run in CI, because it needs a model.
- **Skill lint tests:** following Project 1, check frontmatter, the absence of tool names, and that every privacy rule appears.

## 10. Calls I made (Bryan to check)

1. Due dates default to the next 1:1 (report items) or the next working day (dailies) when the notes give none.
2. Shared-page to-dos are gated behind approval. Private capture is immediate.
3. Agenda reminders to reports go through the daily approval batch too.
4. Capture timing: first try 15 min after the meeting ends, keep retrying until the next working day's 07:00 brief.
5. Nudge throttles: 1 per item per 3 working days; max 2 per person per day; drafts expire after 3 working days.
6. Slack DM is the default nudge channel.
7. Recurring retro theme = appears in 2 or more of the last 4 retros.
8. `person facts` windows: last 4 complete weeks against the 8 before.
9. The morning brief is a Notion page plus a Slack DM to Bryan himself.
10. Meeting classification rules and their order (§7.2).
11. Sharing works through one parent page per report, shared once by hand at setup (§7.1).
12. Extraction updates existing open items instead of duplicating them, and items can be closed in
    four ways (§7.4).
13. Retro tickets: team's Linear team, label `retro`, no cycle/priority/due; unclear owner is shown
    as unassigned for Bryan to decide (§7.4).
14. "Other" owners and team members without contact details are listed for Bryan, never nudged (§7.7).
15. A connector capability spike comes first, with the fallbacks in §7.12a.

## 11. Left to the builder

- Exact Notion property types and page layouts within §7.1.
- Extraction prompt wording and the JSON schema field names.
- How each connector is queried (search parameters), within §7.3.
- Draft message wording style.
- How the skills pass data to `em` (temp files vs stdin).
