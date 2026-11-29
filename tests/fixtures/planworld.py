"""The planning-page test world: two tracked projects (Alpha fixed date with an MVP, Beta fixed scope)."""

from datetime import UTC, date, datetime, timedelta

from em.plan.track import PlanSnapshot

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)  # a Tuesday
TODAY = date(2026, 11, 24)
NOTE = "dentist appointment"


def _alpha(title_of=lambda n: f"Ticket o{n}"):
    """Fixed date: an MVP milestone (3 of 8 open issues) due in 3 weeks."""
    done = [{"id": f"d{w}-{n}", "created_week": -11, "done_week": w} for w in range(-10, 0) for n in range(2)]
    open_ = [{"id": f"o{n}", "key": f"EXA-{10 + n}", "title": title_of(n), "created_week": -11,
              "sort": float(n), "milestone": "m1" if n in (0, 1, 3) else None} for n in range(8)]
    return {"id": "p1", "name": "Alpha", "status": "started", "issues": done + open_,
            "milestones": [{"id": "m1", "name": "MVP", "target": TODAY + timedelta(weeks=3)}]}


def _beta():
    """Fixed scope with scope growth: 1-2 done and 1 added most weeks, target in 6 weeks."""
    done = [{"id": f"bd{w}-{n}", "created_week": -11, "done_week": w} for w in range(-10, 0)
            for n in range(1 + (w % 2))]
    grown = [{"id": f"bg{w}", "key": f"EXA-{60 - w}", "title": f"Found in week {w}", "created_week": w,
              "sort": 100.0 - w} for w in range(-9, 0, 2)]
    open_ = [{"id": f"bo{n}", "key": f"EXA-{30 + n}", "title": f"Beta work {n}", "created_week": -11,
              "sort": float(n)} for n in range(6)]
    return {"id": "p2", "name": "Beta & <Co>", "status": "started", "target": TODAY + timedelta(weeks=6),
            "issues": done + grown + open_}


def _snap(day, mvp_chance, chance, pid="p1", kind="fixed_date"):
    return PlanSnapshot(
        id=f"EXA:{pid}:{day.isoformat()}", team="EXA", project_id=pid, name="Alpha", kind=kind, day=day,
        target=TODAY + timedelta(weeks=3), unit="items", chance=chance, mvp_chance=mvp_chance,
        p50=TODAY + timedelta(weeks=4), p85=TODAY + timedelta(weeks=5), p95=TODAY + timedelta(weeks=6),
        remaining=10.0, mvp_remaining=3.0, added_4w=0.0, done_4w=8.0, basis_done="own",
        basis_growth="own", mvp_basis_growth="own", bands={"will": 3, "coin": 2, "wont": 3})
