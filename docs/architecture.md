# Architecture

How the code is laid out and which parts may depend on which. `tests/test_architecture.py` enforces this on the real import graph (function-level and relative imports included), so a breach fails the suite.

## Tiers

| Tier | Modules | Rule |
|---|---|---|
| core | `model`, `store`, `sources`, `config`, `periods`, `calendar`, `stats`, `metrics`, `compute`, `team`, `query`, `runlog`, `datarepo`, `detect`, `yamlio`, `render`, `public`, `publish`, `approval`, `cliutil`, `pipeline`, `workweek`, `dashboard_config`, `staleness` | Imports only core. Never the private tier, a feature or a CLI. |
| private | `people`, `health`, `ceremonies` | Per-person data. May import core and features. |
| shareable | `compare.vp_page`, `plan.track` (the plan report) | Output that leaves your hands. Never reaches the private tier, even through another module it imports. |
| features | `plan`, `compare` | May import core. Never the private tier. |
| top-level CLI | `em.data_cli` | A command group on core helpers. May import anything except `em.cli` and the roots. |
| roots | `em.cli`, `em.shareable`, `em.demo` (the demo sandbox generator) | Wire everything together, so they may import anything. Nothing imports `em.cli`; only `em.cli` imports `em.demo`. |

Why: per-person data (people, health checks, 1:1s) must never end up in something you hand to someone else.

What protects it:
- The import rules keep private-tier logic out of shareable code: it cannot call into `people`, `health` or `ceremonies`.
- They do not keep per-person values out on their own. Core and feature records hold some (`TimeOffCoverage` and `LinearUser` in `em.model`, `TimeOff` in `plan.timeoff`). Shareable modules may not name those classes (`PER_PERSON_RECORDS` in `tests/test_architecture.py`); they reach them only through aggregate helpers such as the capacity and forecast totals, and any remaining reference carries a one-line reason there.
- `PublicModel` and the canary run keep per-person values out of what is shared: a shareable payload can only hold primitives, dates and other public models, and `tests/test_public_outputs.py` plants canaries in every per-person store and checks that none reaches any registered output.

`workweek` (holidays and the after-hours window), `dashboard_config` (areas, metric roles, refresh slots) and `staleness` live in core because the metric pipeline and the shareable pages need them. `workweek` reads only what it needs: `holidays` from `ceremonies.yaml` (honoured only when the file has the keys the ceremonies config requires) and `after_hours` from `health.yaml`; `dashboard_config` loads and validates the whole `health.yaml` and `dashboard.yaml`. None of them holds per-person data.

## Data flow

1. **Sync** pulls Linear and GitHub into the data repo as JSONL (`sources`, `pipeline`).
2. **Compute** turns records into metric rows and writes dated snapshots (`compute`, `metrics`).
3. **Pages and reports** read the stored data and snapshots. `em compare report`, `em compare build-vp` and the dashboard's learning view reuse the day's comparison snapshot instead of computing every team; `em compare report --fresh` forces a recompute. Other pages and reports compute as before.

## Where shared helpers live

- Config loading, teams and holidays: `config`, `pipeline` (teams), `workweek` (holidays, after-hours).
- Command plumbing (options, errors, team selection): `cliutil`.
- Publish settings, publish commands and approval gates: `publish` (`PublishSettings`), `cliutil` (`add_publish_commands`), `approval`.
- HTML helpers and styles: `render`.
- Dates and working days: `periods`, `calendar`.

A helper two packages need goes into core. Do not import another package's `_private` names.

## Add a shareable output

1. Define its model as a `PublicModel` (`em.public`): only primitives, dates, `Literal`s, lists of those and other `PublicModel`s. `assert_public` rejects anything else.
2. Put the builder in a non-CLI feature module. It raises `ValueError` or `OSError`; the CLI turns those into messages.
3. Register it in `SHAREABLE` in `src/em/shareable.py`: a function `(config_dir, data_dir, now)` that returns the model.
4. Add the builder's module to `SHAREABLE` in `tests/test_architecture.py`. `tests/test_public_outputs.py` then runs the leak test over it.

## Add a published page

1. Make the feature's config extend `PublishSettings` (`em.publish`): `artifact_url` and `republish`.
2. In the feature's CLI call `add_publish_commands(app, load=..., save=..., url_doc=..., republish_doc=...)` from `em.cliutil`. It registers `set-url` and `set-republish` with the shared behaviour (the URL as given, the mode checked); `url_doc` and `republish_doc` are their help text. A page whose commands behave differently writes its own two commands, as `em compare` does.
3. Write only through the data repo's `writable_*` paths.
