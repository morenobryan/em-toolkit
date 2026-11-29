"""Shareable outputs are strict public models, and one generic test keeps per-person data out of all of them.

`em.public.SHAREABLE` registers every output that leaves the manager's hands (the VP page model and the
stakeholder-update facts). Each is built from one world with canaries planted in every per-person store
and in the other private places (health-check ratings, after-hours rows, compare labels and repos), and
its serialised output must contain none of them. A new `SHAREABLE` entry is covered without a new test.
"""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from pydantic import BaseModel

from em.compare.vp_page import render_html
from em.config import save_team
from em.model import Issue, TimeOffCoverage
from em.people.config import PeopleConfig, StuckConfig, save_people, writable_people_path
from em.compare.config import load_compare
from em.people.evidence import EvidenceEntry, add_manual, new_entry, set_status, upsert_suggestions
from em.people.roles import LevelEntry, RoleChange
from em.plan.config import PlanningConfig, TrackedProject, save_planning, writable_planning_path
from em.plan.timeoff import TimeOff, add_time_off
from em.public import SHAREABLE, PublicModel, assert_public
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx
from fixtures.synth import TEAM_ID, synth_config
from test_compare_values import memo_compute_team  # noqa: F401  (autouse, module scope: compute_team is slow)
from test_compare_vp_page import CONFIG, NOW, OTHER_REPO, world  # noqa: F401  (the VP world: labels, repos, ratings)
from test_plan_page import NOTE, TODAY, _alpha, _beta, _snap

PLANTED = ("CANARY", "canary", "long_and_quiet", "slipping.", NOTE, "lin-ada", "0.31337", "4.4421")


@pytest.fixture(scope="module")
def shareable_world(world, tmp_path_factory):  # noqa: F811
    """The VP world (compare labels, another team's repo, health-check and after-hours rows) with a
    planning world and canaries in every per-person store layered on the same data directory."""
    data, store = world["data"], world["store"]
    plan_ctx([_alpha(), _beta()], NOW, store_root=data)
    store.upsert([i.model_copy(update={"assignee_id": "lin-ada"}) for i in store.load(Issue)
                  if i.project_id in ("p1", "p2")])
    team = synth_config()
    save_planning(PlanningConfig(projects=[TrackedProject(linear_project_id="p1", kind="fixed_date"),
                                           TrackedProject(linear_project_id="p2", kind="fixed_scope")]),
                  writable_planning_path(data))
    add_time_off(store, team, "bo", TODAY + timedelta(days=7), TODAY + timedelta(days=9), False, NOW, NOTE)
    store.upsert([_snap(TODAY - timedelta(days=d), 0.5 + d / 100, 0.3) for d in (27, 20, 10, 3)])

    # People: evidence (accepted and suggested), role changes, levels, time-off coverage, the people config.
    add_manual(store, "ada", date(2026, 11, 2), "delivery", "CANARY accepted evidence title",
               "https://notion.example/canary-accepted", accepted=True, now=NOW)
    sug = new_entry(person="bo", day=date(2026, 11, 3), theme="growth", kind="impact",
                    title="CANARY suggested evidence title", link="https://notion.example/canary-suggested",
                    source="manual", source_ref="canary", now=NOW)
    upsert_suggestions(store, [sug])
    set_status(store, sug.id, "suggested", NOW, note="CANARY private note")
    store.upsert([RoleChange(id="ada:canary", person="ada", on=date(2026, 6, 1), level="CANARY-LEVEL",
                             note="CANARY role note", recorded_at=NOW),
                  LevelEntry(id="github:canary-login", identity="github:canary-login", level="CANARY-LEVEL"),
                  TimeOffCoverage(id="calendar:ada:canary", person="ada", source="calendar",
                                  start=date(2026, 1, 1), end=date(2026, 12, 31), recorded_at=NOW)])
    save_people(PeopleConfig(stuck=StuckConfig(waiting_states=["CANARY-STATE"])), writable_people_path(data))
    started = NOW - timedelta(days=40)  # a long, quiet issue for ada, so a stuck signal exists to leak
    store.upsert([Issue(id="canary-issue", key="EXA-999", team_id=TEAM_ID, title="CANARY stuck issue",
                        assignee_id="lin-ada", state_id="state-in-progress", created_at=started,
                        started_at=started, updated_at=started)])
    save_team(team, data / "config" / "teams" / "exa.yaml")
    # Positive controls: the canaries are really in the stores, so a pass means they were kept out.
    assert {"CANARY accepted evidence title", "CANARY suggested evidence title"} <= {
        e.title for e in store.load(EvidenceEntry)}
    assert [r.level for r in store.load(RoleChange)] == ["CANARY-LEVEL"] and store.load(LevelEntry)
    assert store.load(TimeOffCoverage) and any(t.note == NOTE for t in store.load(TimeOff))
    assert {t.label for t in load_compare(CONFIG, data).teams} >= {"CANARY-LABEL-ALPHA", "CANARY-LABEL-GAMMA"}
    rows = "".join(f.read_text() for f in (data / "snapshots" / "metrics").glob("*.jsonl"))
    assert "wellbeing.after_hours_share" in rows and "health_check.fun" in rows
    return {"data": data, "config": CONFIG}


@pytest.mark.parametrize("name", sorted(SHAREABLE))
def test_shareable_output_has_no_canaries_and_is_public(name, shareable_world):
    model = SHAREABLE[name](shareable_world["config"], shareable_world["data"], NOW)
    assert isinstance(model, PublicModel)
    assert_public(type(model))
    text = model.model_dump_json()
    if name == "vp":
        text += render_html(model.model_dump())
    for planted in (*PLANTED, OTHER_REPO, "CANARY-LABEL-ALPHA", "CANARY-LABEL-GAMMA", "example-org"):
        assert planted not in text, (name, planted)
    if name == "plan_report":  # the report is not trivially empty
        assert len(model.projects) == 2 and model.projects[0].mvp.will
    if name == "vp":
        assert model.enabled and model.areas


def test_registry_has_both_shareable_outputs():
    assert set(SHAREABLE) == {"vp", "plan_report"}


# ------------------------------------------------------------------ assert_public


class Leaf(PublicModel):
    n: int
    when: datetime | None = None
    day: date | None = None
    flag: bool = True
    label: str = ""


class Good(PublicModel):
    leaf: Leaf
    leaves: list[Leaf]
    pair: tuple[float, float] | None = None
    kind: "str"


class Plain(BaseModel):
    x: int


def test_public_model_is_frozen_and_forbids_extras():
    with pytest.raises(ValueError):
        Leaf(n=1, extra=2)
    with pytest.raises(ValueError):
        Leaf(n=1).n = 2


def test_assert_public_accepts_nested_public_models():
    assert_public(Good)


@pytest.mark.parametrize("annotation", [Any, dict[str, Any], dict[str, int], list[Any], Plain, list[Plain],
                                        Plain | None, tuple[Any, ...], object])
def test_assert_public_rejects_loose_and_foreign_types(annotation):
    class Bad(PublicModel):
        ok: int
        leaf: Leaf | None = None
        field: annotation = None  # type: ignore[valid-type]

    with pytest.raises(TypeError, match="field"):
        assert_public(Bad)


def test_assert_public_rejects_the_leak_one_level_down():
    class Inner(PublicModel):
        loose: dict[str, Any]

    class Outer(PublicModel):
        items: list[Inner]

    with pytest.raises(TypeError, match="items.*loose|loose"):
        assert_public(Outer)
