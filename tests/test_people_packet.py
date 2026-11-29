import json
from datetime import UTC, date, datetime
from pathlib import Path

from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from em.people.config import PeopleConfig
from em.people.evidence import add_manual, set_status
from em.people.packet import packet
from em.people.peers import DISABLED_REASON, peers_store
from em.people.roles import RoleChange
from em.plan.timeoff import TimeOff, active_time_off
from fixtures.peoplefix import people_ctx, synced
from fixtures.synth import CATALOGUE
from test_people_slipping import covered, series

runner = CliRunner()
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
CONFIG_DIR = Path(CATALOGUE).parent
START, END = date(2026, 1, 1), date(2026, 12, 31)
SIGNAL_WORDS = ("stuck", "waiting", "slipping", "quiet", "question")


def _setup(tmp_path, values=None, time_off=()):
    data = tmp_path / "data"
    specs = {"issues": series(values if values is not None else [3] * 16), "snapshots": False}
    ctx, store = people_ctx(specs, NOW, store_root=data)
    if time_off:
        store.upsert(list(time_off))
    return data, ctx, store


def _build(ctx, store, changes=(), person="ada"):
    return packet(ctx, store, PeopleConfig(), person, START, END, peers_store(store.root),
                  [], active_time_off(store), covered(), list(changes))


def _add(store, person, day, theme, title, accepted=True):
    return add_manual(store, person, day, theme, title, f"https://notion.example/{title}", accepted, NOW)


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


def test_packet_accepted_only_grouped_by_theme(tmp_path):
    _, ctx, store = _setup(tmp_path)
    _add(store, "ada", date(2026, 5, 2), "growth", "later growth")
    _add(store, "ada", date(2026, 3, 1), "growth", "earlier growth")
    _add(store, "ada", date(2026, 4, 1), "delivery", "shipped it")
    _add(store, "ada", date(2026, 4, 2), "delivery", "only suggested", accepted=False)
    dismissed = _add(store, "ada", date(2026, 4, 3), "leadership", "dismissed one")
    set_status(store, dismissed.id, "dismissed", NOW)
    _add(store, "ada", date(2025, 12, 31), "delivery", "out of range")
    _add(store, "bo", date(2026, 4, 4), "delivery", "someone else")

    out = _build(ctx, store)
    assert list(out["evidence"]) == ["delivery", "leadership", "collaboration", "growth"]
    assert [e["title"] for e in out["evidence"]["delivery"]] == ["shipped it"]
    assert out["evidence"]["leadership"] == [] and out["evidence"]["collaboration"] == []
    assert [e["title"] for e in out["evidence"]["growth"]] == ["earlier growth", "later growth"]
    assert "someone else" not in json.dumps(out)


def test_packet_quarters_and_context(tmp_path):
    off = TimeOff(id="manual:ada:a", person="ada", start=date(2026, 3, 2), end=date(2026, 3, 6), source="manual",
                  recorded_at=NOW)
    half = TimeOff(id="manual:ada:b", person="ada", start=date(2026, 3, 9), end=date(2026, 3, 9), half_day=True,
                   source="manual", recorded_at=NOW)
    other = TimeOff(id="manual:bo:a", person="bo", start=date(2026, 3, 2), end=date(2026, 3, 6), source="manual",
                    recorded_at=NOW)
    _, ctx, store = _setup(tmp_path, time_off=[off, half, other])
    change = RoleChange(id="ada:2026-06-01", person="ada", on=date(2026, 6, 1), level="L4", note="promoted",
                        recorded_at=NOW)
    out = _build(ctx, store, [change, RoleChange(id="bo:2026-06-01", person="bo", on=date(2026, 6, 1),
                                                 level="L5", recorded_at=NOW)])
    q3, q4 = out["output"]
    assert (q3["quarter"], q3["weeks"], q3["median_per_available_week"], q3["unit"]) == ("2026-Q3", 9, 3, "items")
    assert q3["baseline_median"] is None  # not enough history yet
    assert (q4["quarter"], q4["weeks"], q4["median_per_available_week"]) == ("2026-Q4", 7, 3)
    assert out["context"]["time_off_days"] == 5.5
    assert out["context"]["role_changes"] == [{"on": "2026-06-01", "allocation": None, "level": "L4",
                                               "note": "promoted"}]
    assert out["context"]["ramp"]["start"] < out["context"]["ramp"]["end"]

    # With a quarter's worth of baseline weeks before it, the baseline median is reported.
    steady = _build(ctx, store)
    assert steady["output"][1]["baseline_median"] == 3 and steady["output"][0]["baseline_median"] is None
    assert list(out) == sorted(out)


def test_packet_peers_disabled_text(tmp_path):
    data, ctx, store = _setup(tmp_path)
    out = _build(ctx, store)
    assert out["peers"]["status"] == "disabled" and out["peers"]["reason"] == DISABLED_REASON

    (data / "config" / "teams").mkdir(parents=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    _add(store, "ada", date(2026, 4, 1), "delivery", "shipped it")
    synced(store, NOW)  # without a logged sync every week would be left out as not yet synced
    args = ["--config", str(CONFIG_DIR), "--data", str(data), "--now", NOW.isoformat(), "--person", "ada",
            "--from", "2026-01-01", "--to", "2026-12-31"]
    r = runner.invoke(app, ["person", "packet", *args])
    assert r.exit_code == 0, r.output
    assert "2026-Q4: items median n/a over 0 weeks, baseline 3 (left out: 7 unknown-availability weeks)" in r.output
    store.upsert(covered())  # time off read for the year: the weeks count
    r = runner.invoke(app, ["person", "packet", *args])
    assert r.exit_code == 0, r.output
    assert f"Peers: disabled. {DISABLED_REASON}" in r.output and "shipped it" in r.output
    assert "2026-Q4: items median 3 over 7 weeks" in r.output
    r = runner.invoke(app, ["person", "packet", *args, "--json"])
    assert r.exit_code == 0 and json.loads(r.output)["peers"]["status"] == "disabled"
    bad = [*args[:-1], "2025-01-01"]
    assert runner.invoke(app, ["person", "packet", *bad]).exit_code == 1
    assert runner.invoke(app, ["person", "packet", *args[:-6], "--person", "nobody", "--from", "2026-01-01",
                               "--to", "2026-12-31"]).exit_code == 1


def test_packet_has_no_signal_fields(tmp_path):
    _, ctx, store = _setup(tmp_path, values=[3] * 12 + [1, 1, 1, 1])  # would fire slipping
    _add(store, "ada", date(2026, 4, 1), "delivery", "shipped it")
    out = _build(ctx, store)
    keys = set(_keys(out))
    assert not [k for k in keys if any(w in k.lower() for w in SIGNAL_WORDS)]
    assert not [k for k in _keys(out["peers"]) if "signal" in k]
    assert not any(isinstance(v, str) and "worth asking" in v for v in json.loads(json.dumps(out)).values())


def test_every_evidence_item_has_link(tmp_path):
    _, ctx, store = _setup(tmp_path)
    for i, theme in enumerate(["delivery", "leadership", "collaboration", "growth"]):
        _add(store, "ada", date(2026, 2, 1 + i), theme, f"item {i}")
    out = _build(ctx, store)
    items = [e for v in out["evidence"].values() for e in v]
    assert len(items) == 4 and all(e["link"] for e in items)


def test_packet_quarters_leave_out_ramp_and_unknown_weeks(tmp_path):
    # Ada joined on 2026-06-01: her 90-day ramp ends on 2026-08-30. Time off is known only to Nov 8.
    data = tmp_path / "data"
    specs = {"issues": series([3] * 16), "snapshots": False, "people": [{"id": "ada", "team_start": date(2026, 6, 1)}]}
    ctx, store = people_ctx(specs, NOW, store_root=data)
    out = packet(ctx, store, PeopleConfig(), "ada", START, END, peers_store(store.root), [], active_time_off(store),
                 covered(end=date(2026, 11, 8)), [])
    q3, q4 = out["output"]
    assert (q3["quarter"], q3["weeks"], q3["ramp_weeks"], q3["unknown_weeks"]) == ("2026-Q3", 5, 4, 0)
    assert (q4["quarter"], q4["weeks"], q4["ramp_weeks"], q4["unknown_weeks"]) == ("2026-Q4", 5, 0, 2)
    assert q3["median_per_available_week"] == 3


def test_packet_leaves_out_weeks_the_sync_has_not_covered(tmp_path):
    """Weeks after the last Linear/GitHub sync would read as zero output; they are counted as stale instead."""
    from datetime import timedelta
    vals = [3] * 10 + [0] * 6  # the last 6 weeks were never synced
    asof = NOW - timedelta(weeks=6)
    ctx, store = people_ctx({"issues": series(vals), "snapshots": False,
                             "data_as_of": {"linear": asof, "github": asof}}, NOW, store_root=tmp_path / "d")
    stale = _build(ctx, store)
    ctx2, store2 = people_ctx({"issues": series(vals), "snapshots": False}, NOW, store_root=tmp_path / "f")
    fresh = _build(ctx2, store2)
    assert stale["data_as_of"] == "2026-10-16" and fresh["data_as_of"] == "2026-11-27"
    assert sum(q["stale_weeks"] for q in stale["output"]) == 6
    assert sum(q["stale_weeks"] for q in fresh["output"]) == 0
    assert sum(q["weeks"] for q in stale["output"]) < sum(q["weeks"] for q in fresh["output"])
    assert all(q["median_per_available_week"] != 0 for q in stale["output"] if q["weeks"])


def test_packet_header_says_never_synced(tmp_path):
    from em.people.cli import _packet_text
    data, ctx, store = _setup(tmp_path)
    out = _build(ctx, store)
    assert "(data synced up to 2026-11-27)" in _packet_text(out)[0]
    assert "(data never synced)" in _packet_text({**out, "data_as_of": "never"})[0]
