# Setup

The code lives in `morenobryan/em-toolkit`. All collected team data lives in a separate private repo in your employer's GitHub org, on branch `claude/data` (cloud tasks can only push to `claude/`-prefixed branches).

## 1. Create the data repo

In your employer's GitHub org, create a private repo (for example `<company>/em-toolkit-data`). You are the only member. Nothing else is needed in it; `uv run em data push` creates the `claude/data` branch.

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

Connect Linear, Notion, Slack, Gmail, Calendar and Docs in claude.ai. They carry over to cloud runs (locally installed plugins do not). Not needed until Project 2.

## First run

Run the `em-setup` skill: it detects your team's conventions and walks you through confirming each one (timezone first), then runs the first sync.

The team config holds per-person data (the identity map: names, emails, GitHub and Linear ids), so it lives in the data repo, not the code repo: `uv run em detect --team-key <KEY> --write` writes `data/config/teams/<key>.yaml`, and `uv run em data push -m "config: <team>"` commits it to `claude/data`. Every `em` command reads team configs from `data/config/teams/` when that directory exists, and falls back to the synthetic `config/teams/example.yaml` otherwise. Commands that change a team config (`uv run em config set-status`, `uv run em baseline reset`, `uv run em ramp fit --write`) write back to the file they loaded; push afterwards. Never commit a real team config to the code repo (`.gitignore` blocks everything in `config/teams/` except the example).
