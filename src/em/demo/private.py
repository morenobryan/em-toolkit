"""Private data of the demo sandbox: time off, role changes, levels, retro and 1:1 captures, health
checks, follow-through, action items, retro tickets and evidence. Each goes through the app's own writer.

Everything is stamped from `now`, never the wall clock."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from em.ceremonies.capture import CaptureResult, validate_capture_detail
from em.ceremonies.config import load_ceremonies
from em.ceremonies.items import ActionItem
from em.compute import build_context, write_snapshots
from em.dashboard_config import HealthConfig, load_health_topics, topic_slug
from em.demo.stories import DEMO_TZ, LONG_LEAVE, LONG_LEAVE_DAYS, STUCK, SLIPPING, TeamStory
from em.demo.world import TeamWorld, history_start, rng_for
from em.health.followthrough import LinearTicket, followthrough_rows
from em.health.healthcheck import health_check_rows
from em.people.config import PeopleConfig
from em.people.evidence import EvidenceEntry, ImportItem, import_entries, set_status
from em.people.finders import find_evidence
from em.people.roles import LevelEntry, RoleChange
from em.pipeline import load_config
from em.plan.timeoff import TimeOffEntry, add_time_off, import_time_off
from em.store.jsonl import JsonlStore
from em.workweek import DATA_CEREMONIES

ROUNDS = 6
LEVELS = ("red", "yellow", "green")
WELL = ("Paired on the hard bugs", "Releases felt calm", "Good review turnaround", "Clear priorities this cycle",
        "The demo day landed well", "Small PRs made reviews easy")
DIDNT = ("Too many surprise requests", "Flaky tests slowed us down", "Handoffs were unclear",
         "Planning ran long", "Alerts woke people up", "Scope grew mid-cycle")
THEMES = ("Focus", "Scope control", "Review load", "Release confidence", "Team rhythm")
DECISIONS = ("Cap work in progress at two per person", "Review first thing in the morning",
             "Write a short plan before each big item", "Hold a weekly flaky-test hour")
ITEM_TITLES = ("Write the runbook", "Fix the flaky test", "Split the large ticket", "Update the release checklist",
               "Agree an on-call rota", "Clean up old feature flags", "Document the review rules",
               "Trim the alert noise", "Draft the migration plan", "Tidy the board columns",
               "Book a planning rehearsal", "Share the cycle notes", "Review the dependency list",
               "Sort the backlog labels", "Add a dashboard link to the wiki", "Pair on the build speed-up")
TICKET_TITLES = ("Speed up the build", "Add a release smoke test", "Remove dead feature flags",
                 "Write the on-call guide", "Split the shared module", "Cut flaky tests")
GROWTH = ("Wants to lead a small project", "Interested in mentoring", "Curious about system design",
          "Would like more review practice", "Thinking about the next level")
IMPACT = {
    "delivery": ("Shipped the {} on time", "Cleared the {} backlog"),
    "leadership": ("Led the {} planning", "Ran the {} kickoff"),
    "collaboration": ("Unblocked the {} work for others", "Reviewed the {} changes quickly"),
    "growth": ("Picked up the {} area", "Taught the team about {}"),
}
AREAS = ("search", "billing", "export", "login", "release", "alerting", "import", "settings")


@dataclass(frozen=True)
class PrivateFiles:
    retro: dict[str, Path]  # team key -> latest retro capture JSON
    action_items: dict[str, Path]  # team key -> open action items JSON (ActionItem list)
    tickets: dict[str, Path]  # team key -> retro tickets JSON (LinearTicket list)
    one_on_one: dict[str, Path]  # person id -> latest report_1on1 capture JSON


def _dump(path: Path, obj) -> Path:
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _sub_working_days(d: date, n: int) -> date:
    while n > 0:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


# ------------------------------------------------------------------ time off


def _vacations(story: TeamStory, w: TeamWorld, rng: random.Random, today: date, window_start: date,
               reserved: list[tuple[date, date]]) -> list[TimeOffEntry]:
    out: list[TimeOffEntry] = []
    start_of = {p.id: p.team_start for p in w.team.people}
    for p in story.people:
        quiet = (story.key, p.id) in (SLIPPING, STUCK)
        first = _monday(max(window_start, start_of[p.id])) + timedelta(weeks=1)
        last = _monday(today - timedelta(days=43)) if quiet else _monday(today + timedelta(days=56))
        weeks = (last - first).days // 7
        if weeks < 1:
            continue
        mine: list[tuple[date, date]] = []
        tries = 0
        while len(mine) < 2 and tries < 40:
            tries += 1
            start = first + timedelta(weeks=rng.randrange(weeks + 1))
            end = start + timedelta(days=rng.randint(3, 5) - 1)
            if end > today - timedelta(days=43) and quiet:
                continue
            if any(s - timedelta(days=7) <= start <= e + timedelta(days=7) for s, e in mine + reserved):
                continue
            if (story.key, p.id) == LONG_LEAVE and start <= today + timedelta(days=LONG_LEAVE_DAYS[1] + 7):
                continue
            mine.append((start, end))
        out += [TimeOffEntry(person=p.id, start=s, end=e) for s, e in sorted(mine)]
    return out


def _write_time_off(store: JsonlStore, w: TeamWorld, seed: int, now: datetime, today: date) -> None:
    story, team = w.story, w.team
    rng = rng_for(seed, "private", "timeoff", story.key)
    lo = history_start(now, DEMO_TZ).date()
    entries = _vacations(story, w, rng, today, lo, [])
    if any(p.id == LONG_LEAVE[1] for p in story.people) and story.key == LONG_LEAVE[0]:
        entries.append(TimeOffEntry(person=LONG_LEAVE[1], start=today + timedelta(days=LONG_LEAVE_DAYS[0]),
                                    end=today + timedelta(days=LONG_LEAVE_DAYS[1])))
    if story.key == "ATL":  # the manual record: drop any vacation of that person near it
        entries = [e for e in entries if not (e.person == "calm-heron" and
                   e.start <= today + timedelta(days=17) and e.end >= today + timedelta(days=5))]
    import_time_off(store, team, entries, "hr", (lo, today + timedelta(days=70)), history_start(now, DEMO_TZ),
                    people=[p.id for p in team.people])
    if story.key == "ATL":
        add_time_off(store, team, "calm-heron", today + timedelta(days=10), today + timedelta(days=12), False,
                     now - timedelta(days=3), note="demo")


# ------------------------------------------------------------------ captures


def _level(rating: str, shift: int) -> str:
    return LEVELS[max(0, min(2, LEVELS.index(rating) + shift))]


def _health_entries(story: TeamStory, r: int, topics: list[str], rng: random.Random) -> list[dict]:
    out = []
    for topic in topics:
        rating, trend = story.health[topic_slug(topic)]
        shift = {"down": 1, "up": -1, "flat": 0}[trend] if r < ROUNDS - 3 else 0
        level = _level(rating, shift)
        out.append({"topic": topic, "rating": level, "trend": trend if r == ROUNDS - 1 else "flat",
                    "evidence": f"The team called {topic.lower()} {level} this round"})
    return out


def _retro_raw(story: TeamStory, cycle: int, r: int, topics: list[str], rng: random.Random) -> dict:
    return {
        "event_id": f"demo-retro-{story.key.lower()}-{cycle}", "meeting_type": "retro",
        "decisions": rng.sample(DECISIONS, 2),
        "retro": {"went_well": rng.sample(WELL, 2), "didnt": rng.sample(DIDNT, 2), "themes": rng.sample(THEMES, 2)},
        "health_check": _health_entries(story, r, topics, rng),
    }


def _rounds(w: TeamWorld, now: datetime) -> list[tuple[int, date]]:
    """(cycle number, last Friday) of the last ROUNDS completed cycles, oldest first."""
    zone = ZoneInfo(DEMO_TZ)
    done = [c for c in sorted(w.cycles, key=lambda c: c.number) if c.ends_at <= now]
    return [(c.number, c.ends_at.astimezone(zone).date() - timedelta(days=3)) for c in done[-ROUNDS:]]


# ------------------------------------------------------------------ items


def _items_for(w: TeamWorld, rng: random.Random, today: date, counter: list[int], last_event: str
               ) -> tuple[list[ActionItem], list[LinearTicket]]:
    story = w.story
    people = [p.id for p in story.people]
    titles = list(ITEM_TITLES)
    rng.shuffle(titles)

    def nxt() -> str:
        counter[0] += 1
        return f"A{counter[0]}"

    def owner() -> dict:
        return {"owner_kind": rng.choice(["team_member", "report"]), "person_id": rng.choice(people)}

    items: list[ActionItem] = []
    for _ in range(story.overdue_items):
        due = _sub_working_days(today, rng.randint(3, 15))
        items.append(ActionItem(id=nxt(), title=titles.pop(), source_type="retro", source_event=last_event,
                                due=due, status="open", created=due - timedelta(days=rng.randint(10, 20)),
                                last_nudged=today - timedelta(days=rng.randint(1, 3)) if rng.random() < .5 else None,
                                **owner()))
    for _ in range(3):
        due = _sub_working_days(today, rng.randint(1, 10))
        items.append(ActionItem(id=nxt(), title=titles.pop(), source_type="retro", source_event=last_event,
                                due=due, status="done", created=due - timedelta(days=rng.randint(7, 14)),
                                **owner()))
    for _ in range(2):
        items.append(ActionItem(id=nxt(), title=titles.pop(), source_type="retro", source_event=last_event,
                                due=today + timedelta(days=rng.randint(4, 12)), status="open",
                                created=today - timedelta(days=rng.randint(1, 4)), **owner()))
    for pid in people:
        items.append(ActionItem(id=nxt(), title=f"Follow up on growth goals ({pid})", owner_kind="report",
                                person_id=pid, source_type="report_1on1", source_event=f"demo-1on1-{pid}",
                                due=today + timedelta(days=rng.randint(5, 14)), status="open",
                                created=today - timedelta(days=rng.randint(2, 10))))
    ttl = list(TICKET_TITLES)
    rng.shuffle(ttl)
    tickets = [LinearTicket(id=f"{story.key}-R{n}", title=ttl[(n - 1) % len(ttl)], status="open",
                            created=today - timedelta(days=14 * rng.randint(2, 4)), label="retro-action",
                            retros_since_created=rng.randint(2, 4)) for n in range(1, story.stale_tickets + 1)]
    tickets += [LinearTicket(id=f"{story.key}-R{story.stale_tickets + n}", title=ttl[(story.stale_tickets + n - 1) % len(ttl)],
                             status="open", created=today - timedelta(days=rng.randint(1, 10)),
                             label="retro-action", retros_since_created=rng.randint(0, 1)) for n in (1, 2)]
    return items, tickets


# ------------------------------------------------------------------ 1:1s and impact


def _one_on_one(story: TeamStory, pid: str, strong: bool, rng: random.Random, now: datetime) -> tuple[dict, list[ImportItem]]:
    themes = ["delivery", "leadership", "collaboration"] if strong else rng.sample(list(IMPACT), rng.randint(1, 2))
    held = (now - timedelta(days=rng.randint(3, 20))).date()
    impact = []
    for k, theme in enumerate(themes):
        area = AREAS[(len(pid) + k + rng.randrange(len(AREAS))) % len(AREAS)]
        impact.append({"person_id": pid, "theme": theme, "title": rng.choice(IMPACT[theme]).format(area),
                       "evidence": f"Mentioned in the 1:1 on {held}: {area} went well"})
    raw = {"event_id": f"demo-1on1-{pid}", "meeting_type": "report_1on1",
           "growth_mentions": rng.sample(GROWTH, 2), "observations": [f"{pid} sounded energised about the next cycle"],
           "impact": impact}
    items = [ImportItem(person=pid, date=held, theme=i["theme"], title=i["title"],
                        link=f"https://demo.invalid/notes/{raw['event_id']}", source_ref=raw["event_id"])
             for i in impact]
    return raw, items


def _year_of_impact(pid: str, now: datetime, rng: random.Random, taken: int) -> list[ImportItem]:
    """Extra items so the strong performer has 12 over the year, across all four themes."""
    themes = list(IMPACT)
    out = []
    for k in range(12 - taken):
        theme = themes[k % 4]
        area = AREAS[k % len(AREAS)]
        day = (now - timedelta(days=30 * (k + 1) + rng.randint(0, 9))).date()
        out.append(ImportItem(person=pid, date=day, theme=theme, title=f"{IMPACT[theme][k % 2].format(area)} ({day:%b %Y})",
                              link=f"https://demo.invalid/notes/demo-year-{pid}-{k}", source_ref=f"demo-year-{pid}-{k}"))
    return out


# ------------------------------------------------------------------ main


def write_private(config: Path, data: Path, worlds: list[TeamWorld], seed: int, now: datetime) -> PrivateFiles:
    config, data = Path(config), Path(data)
    store = JsonlStore(data)
    cdir = data / "ceremonies"
    cdir.mkdir(parents=True, exist_ok=True)
    today = now.astimezone(ZoneInfo(DEMO_TZ)).date()
    cfg = load_ceremonies(data / DATA_CEREMONIES)
    topics = load_health_topics(config) or []
    health_cfg = HealthConfig(areas=[], health_check_topics=topics)
    counter = [0]
    files = {"retro": {}, "action_items": {}, "tickets": {}, "one_on_one": {}}

    for w in worlds:
        _write_time_off(store, w, seed, now, today)
        for p in w.team.people:
            store.upsert([LevelEntry(id=f"github:{p.github}", identity=f"github:{p.github}", level=p.level,
                                     since=p.team_start)])
    store.upsert([RoleChange(id=f"keen-kestrel:{today - timedelta(days=150)}", person="keen-kestrel",
                             on=today - timedelta(days=150), level="L4", note="promotion (demo)",
                             recorded_at=now - timedelta(days=150))])

    for w in worlds:
        story, team = w.story, w.team
        key = story.key.lower()
        members = [p.id for p in team.people]
        rng = rng_for(seed, "private", "ceremonies", story.key)
        rounds = _rounds(w, now)

        # retro captures, health rows
        written: list[Path] = []
        for r, (cycle, friday) in enumerate(rounds):
            raw = _retro_raw(story, cycle, r, topics, rng)
            res, _, _ = validate_capture_detail(raw, [], cfg, topics, members)
            written.append(_dump(cdir / f"{key}-retro-{friday}.json", res.model_dump(mode="json")))
            write_snapshots(store, health_check_rows(res, friday, team, health_cfg, now))
        files["retro"][story.key] = written[-1]

        # action items and retro tickets, with follow-through rows
        last_event = f"demo-retro-{key}-{rounds[-1][0]}"
        items, tickets = _items_for(w, rng, today, counter, last_event)
        files["action_items"][story.key] = _dump(
            cdir / f"{key}-action-items.json", TypeAdapter(list[ActionItem]).dump_python(items, mode="json"))
        files["tickets"][story.key] = _dump(
            cdir / f"{key}-retro-tickets.json", TypeAdapter(list[LinearTicket]).dump_python(tickets, mode="json"))
        for day in [f for _, f in rounds[-3:]] + [today]:
            write_snapshots(store, followthrough_rows([i for i in items if i.created <= day],
                                                      [t for t in tickets if t.created <= day], day, team, [], now))

        # 1:1 captures and impact items
        impact: list[ImportItem] = []
        for p in story.people:
            raw, imp = _one_on_one(story, p.id, p.role == "strong", rng, now)
            res, _, _ = validate_capture_detail(raw, items, cfg, topics, members)
            files["one_on_one"][p.id] = _dump(cdir / f"{key}-1on1-{p.id}.json", res.model_dump(mode="json"))
            impact += imp
            if p.role == "strong":
                impact += _year_of_impact(p.id, now, rng, len(imp))
        impact_file = _dump(cdir / f"{key}-impact.json", [i.model_dump(mode="json") for i in impact])
        import_entries(store, impact_file, "manual", now, people=members, members=members)

    # evidence finders, then review
    _, catalogue, _ = load_config(config, data)
    for w in worlds:
        ctx = build_context(store, w.team, catalogue, now, {"linear": now, "github": now})
        find_evidence(ctx, store, PeopleConfig(), now, client=None)
    entries = sorted(store.load(EvidenceEntry), key=lambda e: e.id)
    others = 0
    for e in entries:
        if e.person == "keen-kestrel":
            accept = True
        else:
            accept = others % 2 == 0
            others += 1
        if accept:
            set_status(store, e.id, "accepted", now)

    return PrivateFiles(retro=files["retro"], action_items=files["action_items"], tickets=files["tickets"],
                        one_on_one=files["one_on_one"])
