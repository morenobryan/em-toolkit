# Setup

The code lives in `morenobryan/em-toolkit`. All collected team data lives in a separate private repo in your employer's GitHub org, on branch `claude/data` (cloud tasks can only push to `claude/`-prefixed branches).

How the code is organised, and which parts may see per-person data, is in [architecture.md](architecture.md).

## 1. Create the data repo

In your employer's GitHub org, create a private repo (for example `<company>/em-toolkit-data`). You are the only member. Nothing else is needed in it; `uv run em data push` creates the `claude/data` branch.

**How `data pull` and `data push` treat local data.** A sync writes into the local data checkout before anything is pushed. `uv run em data pull` first commits that local data as "Local data before pull", then rebases it onto the remote branch. If the local data conflicts with the remote, the rebase is aborted, nothing is lost and no conflict marker is left behind: pull says so and you resolve it in the checkout. The next `uv run em data push -m "<message>"` publishes that commit under your message instead of "Local data before pull". The SQLite cache, its journal files and interrupted temp files are never committed.

**After adding a team to a repo that is already synced.** The sync records which Linear team keys each repo's pull requests were linked with. When a team is added, the next `uv run em sync` re-links the stored pull requests to the new key locally, with no API calls. `uv run em sync --full-history` also re-fetches the stored pull requests, which refreshes their evidence links.

## 2. Write `config/storage.yaml`

Copy `config/storage.example.yaml` to `config/storage.yaml`:

```yaml
owner: <company>
repo: em-toolkit-data
branch: claude/data
local_path: data
```

Leave `sign_commits` unset. Locally your git config applies; cloud runs have no signing configured, so em does not override anything. Set `sign_commits: false` only if a run fails on a missing signing key.

## 3. Create a GitHub token

Fine-grained personal access token, with access to the repos you measure:

- Read-only: Contents, Pull requests, Deployments, Actions, Metadata.
- Read and write on the data repo (Contents), so runs can push.

Export it locally as `GITHUB_TOKEN`.

## 4. Create a Linear API key

Linear: Settings > Account > Security & Access > Personal API keys, read-only. An admin may need to allow member keys. Export it locally as `LINEAR_API_KEY`.

## 5. Set up the cloud environment

In the Claude Code cloud environment used by the scheduled task:

- Environment variables: `GITHUB_TOKEN`, `LINEAR_API_KEY`.
- Network allowlist: add `api.linear.app` (GitHub is allowed by default).

## 6. Create the scheduled task

- Select both repos: the code repo and the data repo.
- Prompt: the contents of `schedules/sync.md`.
- Cron: `CRON_TZ=<your team's timezone, e.g. Europe/Berlin> 7 8,10,12,14,16,18 * * 1-5` (08:07 to 18:07 every 2 hours, weekdays).

## 7. Install the plugin locally

### Claude Code

For one session, load it straight from the repo path:

```
claude --plugin-dir /path/to/em-toolkit
```

To install it permanently, add the repo as a local plugin marketplace and install from it with `claude plugin marketplace add <path>` and `claude plugin install`. See https://code.claude.com/docs/en/plugins.md. Check the manifests with `claude plugin validate /path/to/em-toolkit`.

### Codex

Codex discovers repo-level skills from `.agents/skills` (a symlink to `skills/`), so opening this repo in Codex is enough for the skills.

To install it as a plugin, use one of the two documented local routes:

- Local marketplace: add `.agents/plugins/marketplace.json` with a plugin entry whose source is `{"source": "local", "path": "./"}`, then install and test through the ChatGPT desktop app.
- Config: enable it in `.codex/config.toml`:

  ```toml
  [plugins."em-toolkit@local-repo"]
  enabled = true
  ```

See https://developers.openai.com/codex/skills and https://developers.openai.com/plugins/build/plugins.

## 8. Connect claude.ai connectors

Connect Linear, Notion, Slack, Gmail, Calendar and Docs in claude.ai. They carry over to cloud runs (locally installed plugins do not). Project 2 (ceremonies) also needs Drive and Granola: see "Project 2" below.

## First run

Run the `em-setup` skill: it detects your team's conventions and walks you through confirming each one (timezone first), then runs the first sync.

The team config holds per-person data (the identity map: names, emails, GitHub and Linear ids), so it lives in the data repo, not the code repo: `uv run em detect --team-key <KEY> --write` writes `data/config/teams/<key>.yaml`, and `uv run em data push -m "config: <team>"` commits it to `claude/data`. Every `em` command reads team configs from `data/config/teams/` when that directory exists, and falls back to the synthetic `config/teams/example.yaml` otherwise. Commands that change a team config (`uv run em config set-status`, `uv run em baseline reset`, `uv run em ramp fit --write`) write back to the file they loaded; push afterwards. Never commit a real team config to the code repo (`.gitignore` blocks everything in `config/teams/` except the example).

## Project 2: ceremonies (1:1s, retros, dailies)

Do this only after the first run above works. Never create the two cloud scheduled tasks before setup is done: they write to Notion and expect the structure, config and capability results that setup creates.

1. **Connectors.** In claude.ai, add and authorise the connectors Notion, Google Calendar, Google Drive (for Gemini notes), Gmail, Slack, Linear and Granola. They carry over to cloud runs.
2. **Run `em-ceremonies-setup`.** It creates the Notion structure, collects the manager email and notes sources, runs the capability spike (the tests are described in `docs/ceremonies-capabilities.md`; the results are recorded only in the data-repo config `<data>/config/ceremonies.yaml`, under `capabilities`, never in that doc) and pushes the config to the data repo with `uv run em data push -m "ceremonies: setup"`. Check it with `uv run em ceremonies check`.
3. **Share each report's parent page by hand.** Setup creates one "1:1 - <name>" parent page per report, with an inline "1:1 Pages" database inside it; every 1:1 with that report is a row in that database and inherits the parent page's sharing. Notion connectors cannot change sharing, so share each parent page with Bryan and that one report only, once. Check that nothing else is shared before relying on it.
4. **Recording consent and works council.** Before using meeting notes, confirm everyone in the meetings has agreed to recording and AI summaries. In Germany and some other countries, tooling that processes data about employees' work may need a works council (Betriebsrat) agreement. Check this with HR or legal; the toolkit does not decide it for you. Reports see only their shared 1:1 page; private notes, observations and briefs stay in Bryan's private Notion.
5. **Create the two cloud scheduled tasks** (select both repos). Enable only the connectors each task needs:
   - Morning brief: prompt is the contents of `schedules/ceremonies-brief.md`; cron `CRON_TZ=<tz> 0 7 * * 1-5` (07:00 on weekdays). Connectors: Google Calendar, Notion, Slack (only for the DM to yourself) and Linear (read-only, for retro ticket status). No Gmail.
   - Capture: prompt is the contents of `schedules/ceremonies-capture.md`; cron `CRON_TZ=<tz> 37 8-18/2 * * 1-5` (08:37 to 18:37 every 2 hours on weekdays). Connectors: only Google Calendar, Notion, Granola and Google Drive. No Slack, Gmail or Linear, so capture cannot send anything.
   Use the team's timezone for `<tz>`, for example `Europe/Berlin`.
6. **Daily use.** The 07:00 brief sends you one DM. Open Claude and say "approvals" to run `em-approve`; nothing is sent to others until you approve it in that session.

## Project 3: team health dashboard

Do this after the first run works, and after Project 2 if you want follow-through counts (they need the ceremonies config and the Notion Action Items). Without them, or when a follow-through fetch or update fails, the sync skips only the follow-through update and still builds and republishes the page; its summary names the failed steps, and follow-through counts not updated since the week before show grey. Only a failed or empty build skips the republish.

1. **Update the sync schedule first.** Replace its prompt with the current contents of `schedules/sync.md`. It now also reads the open Action Items (Notion) and `retro`-labelled tickets (Linear), read-only, writes the follow-through counts, builds the page and republishes it. Add the Notion and Linear connectors (read-only use) and allow the Artifact publish. It still never sends messages and never writes to Notion or Linear.
2. **Run `em-health-setup`.** It builds the page, publishes it once as a private artifact (no runtime capabilities, never shared: only Bryan sees it), records the URL with `uv run em dashboard set-url`, pushes it with `uv run em data push -m "dashboard: artifact url"`, and asks you to run the sync schedule once to check that the page refreshes. If the schedule cannot republish, setup records `uv run em dashboard set-republish manual`; then `em-health` rebuilds and republishes the page when you ask.
3. **Run the health check.** Once a month, in every second retro, the team rates the nine topics as a consensus with a trend arrow, as described in `docs/health-check.md`. `em-capture` records the ratings from the retro notes or board. It is not a validated survey.
4. **Ask "how is the team doing?"** The `em-health` skill answers from `uv run em dashboard build --json` and never computes or recolours anything.

## Project 4: planning forecasts

Do this after the first run works and the team has some weeks of history. Read `docs/planning.md` first for what the forecasts mean.

1. **Update both schedules first.** Replace the sync schedule's prompt with the current contents of `schedules/sync.md`. It now also imports calendar time off (read-only, for team members whose calendars you can see), records the planning snapshot, builds the planning page and republishes it. Add the Google Calendar connector (read-only use). It still never sends messages and never writes to Notion or Linear. Replace the 07:00 brief schedule's prompt with the current contents of `schedules/ceremonies-brief.md`; on the update weekday it drafts the weekly stakeholder update.
2. **Check the connector capabilities.** Re-run the capability spike in `em-ceremonies-setup` for `slack_post_channel` and `notion_write_page`, and add the "stakeholder update" Kind and the "Slack channel" and "Notion page" Channel values to the Drafts database (the skill lists them).
3. **Run `em-plan-setup`.** It runs `uv run em sync --full-history` once, lets you pick the Linear projects to track and their kind, sets the update channel and weekday, publishes the planning page once as a private artifact (no runtime capabilities, never shared), records the URL with `uv run em plan set-url` and pushes it with `uv run em data push -m "plan: setup"`. If the schedule cannot republish, setup records `uv run em plan set-republish manual`; then `em-plan` rebuilds and republishes the page when you ask.
4. **Enter time off.** The sync imports calendar time off. Anything else you tell Claude in a session ("Ana is off the 22nd to the 31st") is recorded with `uv run em capacity pto add` after you confirm, then pushed. Time off stays in the data repo and never appears on the page or in drafts.
5. **Ask planning questions.** The `em-plan` skill answers from the `--json` output of `uv run em plan` and never computes anything itself.
6. **Approve the weekly update.** On the update weekday the 07:00 brief drafts the stakeholder update into the Drafts database. Say "approvals" to edit, approve or skip it in `em-approve`. Nothing is posted until you approve it.

## Project 5: person signals

Do this after Projects 1, 2 and 4 work (it uses ramp-up periods, the Briefs database and time off). Read `docs/person-signals.md` first: it says what each signal means and does not mean. Everything here is private to Bryan.

1. **Update the sync schedule first.** Replace its prompt with the current contents of `schedules/sync.md`. It now also imports calendar time off from 8 weeks back, runs the evidence finders, searches your design-doc locations (read-only, through Notion or Drive) and, when peer ranges are on, syncs the peer data. Add the Google Drive connector (read-only use) if your design docs live there. It still never sends messages and never writes to Notion or Linear.
2. **Run `em-person-setup`.** It records engineer levels, the evidence sources, the design-doc locations and the waiting states (for example "In Review" and "Blocked"), and pushes the config to the data repo with `uv run em data push -m "person signals: setup"`.
3. **Peer ranges stay off until approved.** Before turning them on, get written approval from HR and, where one applies, the works council (Betriebsrat). Then `em-person-setup` runs `uv run em person peers enable --approved-on <date> --note "<who approved it and how>"`.
4. **Prep.** `em-prep` adds a "Worth asking about" section to a report's 1:1 brief when there is something to raise, and a line with the number of new evidence suggestions. Both go to the private Briefs database only.
5. **Review evidence.** Say "review evidence" to run `em-person-evidence`: accept, dismiss or edit suggestions, or add evidence you state yourself. Capture also suggests entries from "impact" items in 1:1 and retro notes: the quote stays in your private notes, and the log keeps a title, theme and link only.
6. **Calibration.** Say "calibration packet for <person>" to run `em-person-packet`. It writes a private Briefs page (kind `calibration`) that restates accepted evidence, output and context with their links, and adds no claims of its own.

## Project 6: cross-team comparison

Do this after Projects 1 and 3 work. Read `docs/compare.md` first: it says what the company range means, what is stored about other teams and what is never shown. Comparison stays off until you have approval.

1. **Get approval first.** Comparison reads other teams' Linear and GitHub data. Get access and written approval from HR and, where one applies, the works council (Betriebsrat). Until `uv run em compare enable --approved-on <date> --note "<who approved it and how>"` has run, nothing about other teams is fetched.
2. **Update the sync schedule.** Replace its prompt with the current contents of `schedules/sync.md`. It now also runs `uv run em compare sync` and `uv run em compare snapshot` when comparison is on, builds the VP page and republishes it. It still never sends messages and never writes to Notion or Linear.
3. **Run `em-compare-setup`.** It records the approval, adds the comparison teams under neutral keys, lets you confirm the config sections you know, runs the first sync, publishes the VP page once as a private artifact (no runtime capabilities), records the URL with `uv run em compare set-url` and pushes with `uv run em data push -m "compare: setup"`. You share the link with the VP yourself.
4. **Ask "how do we compare?"** The `em-compare` skill answers from `uv run em compare report --json`. It never names, ranks or lists other teams and never computes anything.
5. **See the gaps.** Once comparison has data, the private dashboard gets a learning section with the biggest gaps and practice pointers.
