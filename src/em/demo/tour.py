"""The guided tour of the demo sandbox: which `em` commands to run and what each should show.

Each step is data, so one list drives TOUR.md and the test that runs every step through the CLI."""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from em.demo.private import PrivateFiles
from em.demo.world import TeamWorld

AREAS = ("Dashboard", "Planning", "1:1 prep", "People", "Comparison")
_ALL = frozenset({"config", "data", "now"})
_CD = frozenset({"config", "data"})
_D = frozenset({"data"})


@dataclass(frozen=True)
class TourStep:
    area: str
    args: tuple[str, ...]  # after `em`, without --config/--data/--now/--out; "{out}" stands for the sandbox folder
    look_for: str  # one line: which team or person shows which signal
    opts: frozenset[str] = frozenset({"config", "data", "now"})  # the options this command accepts
    out_file: str | None = None  # page path relative to <out>, passed as --out


def _file(path) -> str:
    return "{out}/data/ceremonies/" + path.name


def tour_steps(worlds: list[TeamWorld], files: PrivateFiles, today: date) -> list[TourStep]:
    by_key = {w.story.key: w for w in worlds}
    dun = by_key["DUN"]
    zone = ZoneInfo(dun.team.timezone)
    nxt = min((c for c in dun.cycles if c.starts_at.astimezone(zone).date() > today), key=lambda c: c.starts_at)
    start, end = nxt.starts_at.astimezone(zone).date(), nxt.ends_at.astimezone(zone).date()
    polar = next(p for p in by_key["BOR"].story.projects if p.id == "proj-bor-polar")
    polar_target = today + timedelta(weeks=polar.target_weeks_ahead)
    s = TourStep
    return [
        s("Dashboard", ("dashboard", "build", "--team", "ATL"), "Atlas: mostly green", out_file="pages/atlas-dashboard.html"),
        s("Dashboard", ("dashboard", "build", "--team", "COB"),
          "Cobalt: red wellbeing (low health-check scores, after-hours work), long review waits",
          out_file="pages/cobalt-dashboard.html"),
        s("Dashboard", ("dashboard", "build", "--team", "BOR"),
          "Borealis: planning red (projects at risk), commitment misses", out_file="pages/borealis-dashboard.html"),
        s("Dashboard", ("query", "wellbeing.after_hours_share", "--team", "COB", "--last", "8"),
          "after-hours share rising", _CD),
        s("Dashboard", ("query", "pr.time_to_first_review", "--team", "COB", "--last", "8"),
          "review waits tripled", _CD),
        s("Dashboard", ("query", "commitment.carryover_items", "--team", "BOR", "--last", "6"),
          "carryover growing", _CD),
        s("Planning", ("plan", "report", "--team", "BOR"),
          "Aurora Launch off track, scope outrunning, changes since last week"),
        s("Planning", ("plan", "flags", "--team", "BOR"), "low chance, scope outrunning"),
        s("Planning", ("plan", "project", "Aurora Launch", "--team", "BOR"), "finish range well past the target"),
        s("Planning", ("plan", "by-date", "Polar Migration", "--date", polar_target.isoformat(), "--team", "BOR"),
          "MVP issues at risk"),
        s("Planning", ("plan", "build", "--team", "BOR"), "4-week trend falling", out_file="pages/borealis-plan.html"),
        s("Planning", ("plan", "build", "--team", "ATL"), "on track, in points", out_file="pages/atlas-plan.html"),
        s("Planning", ("plan", "sprint", "--team", "DUN"),
          "capacity drop: a person out, a joiner ramping, items (no estimates)"),
        s("Planning", ("capacity", "show", "--team", "DUN", "--from", start.isoformat(), "--to", end.isoformat()),
          "person-days down, 1 person out", _CD),
        s("Planning", ("forecast", "how-many", "--weeks", "4", "--unit", "items", "--team", "ATL"),
          "steady throughput"),
        s("1:1 prep", ("person", "signals", "--team", "DUN", "--person", "still-starling"), "stuck: long and quiet"),
        s("1:1 prep", ("person", "signals", "--team", "DUN", "--person", "fresh-fawn"), "ramping: no signal yet"),
        s("1:1 prep", ("person", "slipping", "--team", "BOR", "--person", "rusty-falcon"),
          "slipping output, firing"),
        s("1:1 prep", ("person", "facts", "--team", "COB", "--person", "night-owl"),
          "output facts for the after-hours person"),
        s("1:1 prep", ("nudges", "due", "--items", _file(files.action_items["BOR"]), "--today", today.isoformat(),
                       "--team", "BOR"), "overdue action items", _CD),
        s("1:1 prep", ("ceremonies", "validate-capture", "--file", _file(files.retro["COB"]),
                       "--items", _file(files.action_items["COB"])), "a retro capture with a red health check", _CD),
        s("People", ("person", "evidence", "list", "--person", "keen-kestrel"), "rich evidence log", _D),
        s("People", ("person", "packet", "--team", "ATL", "--person", "keen-kestrel",
                     "--from", (today - timedelta(days=180)).isoformat(), "--to", today.isoformat()),
          "calibration packet"),
        s("People", ("capacity", "pto", "list"), "time off, including the long leave", _D),
        s("Comparison", ("compare", "status"), "enabled under the demo approval, 6 teams", _CD),
        s("Comparison", ("compare", "report", "--team", "COB"), "review waits worse than the company range"),
        s("Comparison", ("compare", "report", "--team", "ATL"), "within or better on most metrics"),
        s("Comparison", ("compare", "build-vp", "--team", "ATL"), "the VP page", out_file="pages/vp.html"),
    ]


def step_argv(step: TourStep, out: str, now: str | None) -> list[str]:
    argv = [a.replace("{out}", out) for a in step.args]
    if "config" in step.opts:
        argv += ["--config", f"{out}/config"]
    argv += ["--data", f"{out}/data"]
    if step.out_file:
        argv += ["--out", f"{out}/{step.out_file}"]
    if "now" in step.opts and now:
        argv += ["--now", now]
    return argv


def render_tour(steps: list[TourStep], out: str, now: str | None, today: date) -> str:
    lines = [
        "# Demo tour",
        "",
        f"Four fake teams (Atlas, Borealis, Cobalt, Dune) with a year of history up to {today.isoformat()}.",
        f"Run every command from the folder that holds `{out}`.",
        "",
        "- `data/` is a plain folder here, not a git repo, so `em data pull` and `em data push` are not part of the demo.",
        f"- Comparison is on under a DEMO ONLY approval in `{out}/data/config/compare.yaml`; never copy it elsewhere.",
        "",
    ]
    for area in AREAS:
        lines += [f"## {area}", ""]
        for st in (x for x in steps if x.area == area):
            lines.append(f"- `uv run em {shlex.join(step_argv(st, out, now))}` — {st.look_for}")
        lines.append("")
    return "\n".join(lines)
