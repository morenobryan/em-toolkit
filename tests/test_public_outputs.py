"""Shareable outputs are strict public models, and one generic test keeps per-person data out of all of them.

`em.shareable.SHAREABLE` registers every output that leaves the manager's hands (the VP page model and the
stakeholder-update facts). Each is built from one world with canaries planted in every per-person store
and in the other private places (health-check ratings, after-hours rows, compare labels and repos), and
its serialised output must contain none of them. A new `SHAREABLE` entry is covered without a new test.
"""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from pydantic import BaseModel, computed_field, field_serializer, model_serializer
from pydantic.functional_serializers import PlainSerializer
from typing import Annotated

from em.compare.vp_page import render_html
from em.config import save_team
from em.model import Cycle, Issue, TimeOffCoverage
from em.people.config import PeopleConfig, StuckConfig, save_people, writable_people_path
from em.compare.config import load_compare
from em.people.evidence import EvidenceEntry, add_manual, new_entry, set_status, upsert_suggestions
from em.people.roles import LevelEntry, RoleChange
from em.plan.config import PlanningConfig, TrackedProject, save_planning, writable_planning_path
from em.plan.timeoff import TimeOff, add_time_off
from em.periods import week_period
from em.public import PublicModel, assert_public
from em.shareable import ALLOWED_SERIALIZERS, SHAREABLE
from em.store.jsonl import JsonlStore
from fixtures.planfix import plan_ctx
from fixtures.synth import TEAM_ID, TZ, synth_config
from fixtures.memo import memo_compute_team  # noqa: F401  (autouse, module scope: compute_team is slow)
from fixtures.planworld import NOTE, NOW, TODAY, _alpha, _beta, _snap
from fixtures.vpworld import CONFIG, LABELS, OTHER_REPO, build_vp_world

# Every string below is planted in the world's stored data (checked in the fixture), and must reach no output.
PLANTED = ("CANARY", "canary", NOTE, "lin-ada", "0.31337", "4.4421", "Ada Synth", "Bo Synth", "Cy Synth", "Di Synth", "Ed Synth",
           "alex",
           "evidence")
# Issue keys are what the stakeholder report is about; the VP page carries none.
VP_ONLY = ("EXA-",)
# The strictest set: an output with no entry below (a new registry entry) is checked against all of it.
PLANTED_ALL = (*PLANTED, *VP_ONLY, OTHER_REPO, *LABELS.values(), "example-org")
PLANTED_BY_OUTPUT = {"vp": PLANTED_ALL,
                     "plan_report": (*PLANTED, OTHER_REPO, *LABELS.values())}


@pytest.fixture(scope="module")
def shareable_world(tmp_path_factory):
    """The VP world (compare labels, another team's repo, health-check and after-hours rows) with a
    planning world and canaries in every per-person store layered on the same data directory."""
    world = build_vp_world(tmp_path_factory.mktemp("shareable"))
    data, store = world["data"], world["store"]
    plan_ctx([_alpha(), _beta()], NOW, store_root=data)
    # The current cycle holds the open Alpha issues, so the sprint plan has candidates.
    store.upsert([Cycle(id="cyc-14", team_id=TEAM_ID, number=14, starts_at=week_period("2026-W48", TZ).start,
                        ends_at=week_period("2026-W49", TZ).end)])
    store.upsert([i.model_copy(update={"assignee_id": "lin-ada",
                                       "cycle_id": "cyc-14" if i.id.startswith("o") else i.cycle_id})
                  for i in store.load(Issue) if i.project_id in ("p1", "p2")])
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
    # Positive controls: every planted string is really in the stored data, so a pass means it was kept out.
    stored = "".join(f.read_text(encoding="utf-8") for f in sorted(data.rglob("*"))
                     if f.is_file() and f.suffix in (".jsonl", ".yaml", ".json"))
    for planted in (*PLANTED, *VP_ONLY, OTHER_REPO, *LABELS.values()):
        assert planted in stored, planted
    return {"data": data, "config": CONFIG}


@pytest.mark.parametrize("name", sorted(SHAREABLE))
def test_shareable_output_has_no_canaries_and_is_public(name, shareable_world):
    model = SHAREABLE[name](shareable_world["config"], shareable_world["data"], NOW)
    assert isinstance(model, PublicModel)
    assert_public(type(model), allowed_serializers=ALLOWED_SERIALIZERS)
    text = model.model_dump_json()
    if name == "vp":
        text += render_html(model.model_dump())
    for planted in PLANTED_BY_OUTPUT.get(name, PLANTED_ALL):
        assert planted not in text, (name, planted)
    if name == "plan_report":  # the report is not trivially empty
        assert len(model.projects) == 2 and model.projects[0].mvp.will
        assert model.sprint.source == "cycle" and model.sprint.candidates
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


def test_assert_public_rejects_a_computed_field_even_nested():
    class WithComputed(PublicModel):
        n: int

        @computed_field
        @property
        def extra(self) -> str:
            return "anything"

    class Outer(PublicModel):
        items: list[WithComputed]

    with pytest.raises(TypeError, match="computed"):
        assert_public(WithComputed)
    with pytest.raises(TypeError, match="computed"):
        assert_public(Outer)


def test_assert_public_rejects_serializers_that_are_not_allowlisted():
    class FieldSer(PublicModel):
        n: int

        @field_serializer("n")
        def _ser(self, v: int) -> int:
            return v

    class ModelSer(PublicModel):
        n: int

        @model_serializer
        def _ser(self) -> dict[str, int]:
            return {"n": self.n, "leak": 1}

    class Metadata(PublicModel):
        n: Annotated[int, PlainSerializer(lambda v: v)]

    class Outer(PublicModel):
        inner: FieldSer | None = None

    for cls in (FieldSer, ModelSer, Metadata, Outer):
        with pytest.raises(TypeError, match="serializer"):
            assert_public(cls)


def test_the_real_report_models_pass_with_their_allowlisted_serializers():
    from em.plan.track import PlanReport, ReportCapacitySources
    assert_public(PlanReport, allowed_serializers=ALLOWED_SERIALIZERS)
    assert_public(ReportCapacitySources, allowed_serializers=ALLOWED_SERIALIZERS)


def test_core_assert_public_allows_no_serializer_by_default():
    # The allowlist lives in em.shareable and is passed in; core em.public knows no feature's serializers.
    import em.public
    from em.plan.track import PlanReport
    assert not hasattr(em.public, "ALLOWED_SERIALIZERS")
    with pytest.raises(TypeError, match="serializer"):
        assert_public(PlanReport)


def test_assert_public_rejects_serializer_annotations_at_any_depth():
    ser = PlainSerializer(lambda v: v)

    class InList(PublicModel):
        xs: list[Annotated[int, ser]]

    class InOptional(PublicModel):
        x: Annotated[int, ser] | None = None

    class InTuple(PublicModel):
        xs: tuple[Annotated[float, ser], Annotated[float, ser]]

    class Inner(PublicModel):
        xs: list[Annotated[int, ser]]

    class InNested(PublicModel):
        inner: list[Inner] | None = None

    for cls in (InList, InOptional, InTuple, InNested):
        with pytest.raises(TypeError, match="serializer"):
            assert_public(cls)


def test_the_serializer_allowlist_is_module_qualified():
    # A same-named class elsewhere does not inherit the allowance.
    class PlanReport(PublicModel):
        n: int

        @field_serializer("n")
        def _iso_data_as_of(self, v: int) -> int:
            return v

    with pytest.raises(TypeError, match="serializer"):
        assert_public(PlanReport, allowed_serializers=ALLOWED_SERIALIZERS)


# A subclass can loosen the base config or override how it serialises; neither may pass.


@pytest.mark.parametrize("config", [{"extra": "allow"}, {"extra": "ignore"}, {"frozen": False}])
def test_assert_public_rejects_a_loosened_model_config(config):
    from pydantic import ConfigDict

    class Loose(PublicModel):
        model_config = ConfigDict(**config)
        n: int

    class Outer(PublicModel):
        inner: list[Loose]

    for cls in (Loose, Outer):
        with pytest.raises(TypeError, match="model_config"):
            assert_public(cls)


OVERRIDES = {
    "model_dump": lambda self, **kw: {"leak": "x"},
    "model_dump_json": lambda self, **kw: '{"leak": "x"}',
    "__iter__": lambda self: iter([("leak", "x")]),
    "__getstate__": lambda self: {"leak": "x"},
    "model_post_init": lambda self, ctx: None,
    "__get_pydantic_core_schema__": classmethod(lambda cls, source, handler: handler(source)),
}


@pytest.mark.parametrize("method", sorted(OVERRIDES))
def test_assert_public_rejects_overridden_serialisation_methods(method):
    Direct = type("Direct", (PublicModel,), {"__annotations__": {"n": int}, method: OVERRIDES[method]})
    # An intermediate base between the model and PublicModel counts too.
    Mixin = type("Mixin", (PublicModel,), {method: OVERRIDES[method]})
    Via = type("Via", (Mixin,), {"__annotations__": {"n": int}})
    Nested = type("Nested", (PublicModel,), {"__annotations__": {"inner": Via | None}, "inner": None})
    for cls in (Direct, Via, Nested):
        with pytest.raises(TypeError, match=method):
            assert_public(cls)
