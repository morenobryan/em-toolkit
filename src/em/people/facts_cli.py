"""`em person facts`: plain per-person facts for 1:1 prep."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from em.ceremonies.config import ceremonies_path, load_ceremonies
from em.cliutil import (
    AllTeamsOpt,
    ConfigOpt,
    DataOpt,
    JsonOpt,
    NowOpt,
    emit,
    fail,
    now_or,
    team_contexts,
)
from em.metrics.person import person_facts


def register(person_app: typer.Typer) -> None:
    @person_app.command("facts")
    def person_facts_cmd(person: Annotated[str, typer.Option("--person", help="Person id from the team config.")],
                         team: AllTeamsOpt = None, config: ConfigOpt = Path("config"), data: DataOpt = Path("data"),
                         json_out: JsonOpt = False, now: NowOpt = None) -> None:
        """Last N closed weeks vs the person's own previous M weeks (plain facts, no signals)."""
        path = ceremonies_path(config, data)
        weeks = load_ceremonies(path).person_facts if path.exists() else None
        _, ctxs = team_contexts(config, data, now_or(now), team)
        found = [ctx for t, ctx in ctxs if any(p.id == person for p in t.people)]
        if not found:
            fail(f"unknown person: {person}")
        if len(found) > 1:
            fail(f"{person} is in several teams; pass --team " + " | ".join(c.team.key for c in found))
        kw = {"current_weeks": weeks.current_weeks, "previous_weeks": weeks.previous_weeks} if weeks else {}
        out = person_facts(found[0], person, **kw).model_dump(mode="json")

        def human(o):
            typer.echo(f"{o['person_id']}: {o['status']}" + (" (ramping)" if o["ramping"] else ""))
            typer.echo(f"  current {', '.join(o['current_weeks']) or '-'}; "
                       f"previous {', '.join(o['previous_weeks']) or '-'}")
            for f in o["facts"]:
                typer.echo(f"  {f['id']}: current {f['current']} (n={f['n_current']}), "
                           f"previous median {f['previous_median']} (n={f['n_previous']})")

        emit(out, json_out, human)
