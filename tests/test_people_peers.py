import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from em.cli import app
from em.config import save_team
from em.model import Issue, IssueComment, LinearUser, PrReview, PullRequest, TeamSettings
from em.people.config import PeopleConfig, PeersConfig, save_people, writable_people_path
from em.people.peers import (
    CAVEAT, DISABLED_REASON, MEASURES, PeersDisabled, compare, level_ranges, peer_sync, peers_store,
)
from em.model import TimeOffCoverage
from em.people.roles import LevelEntry, RoleChange
from em.store.jsonl import JsonlStore
from fixtures.peoplefix import PEER_REPO, PEER_TEAM_ID, activity, people_ctx
from fixtures.synth import CATALOGUE, REPO, TEAM_ID

runner = CliRunner()
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
CONFIG_DIR = Path(CATALOGUE).parent
ON = PeopleConfig(peers=PeersConfig(enabled=True, approved_on=date(2026, 11, 1), approval_note="HR and works council"))
ON4 = ON.model_copy(update={"peers": ON.peers.model_copy(update={"min_peers": 4})})


def level(identity: str, lvl: str) -> LevelEntry:
    return LevelEntry(id=identity, identity=identity, level=lvl)


def peer(name: str, lvl: str, **spec) -> tuple[list, list[LevelEntry]]:
    """Activity in the peer store for a peer with both identities, plus their level entries."""
    lin, gh = f"lin-{name}", f"{name}-login"
    return (activity({"linear": lin, "github": gh, **spec}, NOW),
            [level(f"linear:{lin}", lvl), level(f"github:{gh}", lvl)])


def setup(tmp_path, reports: dict[str, tuple[str, dict]], peers: list[tuple[str, str, dict]],
          extra_levels: list[LevelEntry] = (), cfg: PeopleConfig = ON, people_extra: dict[str, dict] | None = None):
    """Team store (with the reports' activity) and peer store under tmp_path/data."""
    data = tmp_path / "data"
    people = [{"id": pid, "level": lvl, **(people_extra or {}).get(pid, {})} for pid, (lvl, _) in reports.items()]
    ctx, team_store = people_ctx({"people": people, "snapshots": False}, NOW, store_root=data)
    for pid, (_, spec) in reports.items():
        team_store.upsert(activity({"linear": f"lin-{pid}", "github": f"{pid}-synth", **spec}, NOW,
                                   team_id=TEAM_ID, repo=REPO, state_id="state-done"))
    pstore = peers_store(data)
    levels = list(extra_levels)
    for name, lvl, spec in peers:
        recs, lv = peer(name, lvl, **spec)
        pstore.upsert(recs)
        levels += lv
    team_store.upsert(levels)
    save_people(cfg, writable_people_path(data))
    (data / "config" / "teams").mkdir(parents=True, exist_ok=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    return data, ctx.team, team_store, pstore, levels


def cli(data: Path, *args: str):
    return runner.invoke(app, ["person", "peers", *args, "--config", str(CONFIG_DIR), "--data", str(data),
                               "--now", NOW.isoformat()])


def test_disabled_status_and_reason(tmp_path):
    data = tmp_path / "data"
    ctx, store = people_ctx({"snapshots": False}, NOW, store_root=data)
    (data / "config" / "teams").mkdir(parents=True)
    save_team(ctx.team, data / "config" / "teams" / "exa.yaml")
    assert DISABLED_REASON == "Peer comparison is off until access and approval are confirmed"

    with pytest.raises(PeersDisabled, match=DISABLED_REASON):
        peer_sync(CONFIG_DIR, data, NOW, linear=object(), github=object())
    with pytest.raises(PeersDisabled):
        level_ranges(peers_store(data), store, ctx.team, PeopleConfig(), [], NOW)
    out = compare("ada", peers_store(data), store, ctx.team, PeopleConfig(), [], NOW)
    assert out["status"] == "disabled" and out["reason"] == DISABLED_REASON and out["measures"] == {}

    for args in (["sync", "--json"], ["compare", "--person", "ada", "--json"]):
        r = cli(data, *args)
        assert r.exit_code == 0, r.output
        got = json.loads(r.output)
        assert got["status"] == "disabled" and got["reason"] == DISABLED_REASON
    for args in (["sync"], ["compare", "--person", "ada"]):
        r = cli(data, *args)
        assert r.exit_code == 0 and DISABLED_REASON in r.output
    assert not (data / "peers").exists()  # nothing synced while off


def test_range_p25_p75_and_positions(tmp_path):
    # Items per week at L3: peers 2, 3, 3, 4 (one of them a 5-pointer); reports ada 6, bo 1, cy 3
    # -> [1, 2, 3, 3, 3, 4, 6].
    reports = {"ada": ("L3", {"items": 6, "prs": 2, "reviews": 1}),
               "bo": ("L3", {"items": 1, "prs": 2, "reviews": 1}),
               "cy": ("L3", {"items": 3, "prs": 2, "reviews": 1})}
    peers = [(f"p{i}", "L3", {"items": n, "big": 1, "cycle_days": 1.0 + i, "prs": 2, "reviews": 1})
             for i, n in enumerate([1, 2, 2, 3])]
    # ada also shows up in the peer store under her own identity: counted once, from the team store.
    dup = activity({"linear": "lin-ada", "github": "ada-synth", "items": 50}, NOW)
    data, team, tstore, pstore, levels = setup(tmp_path, reports, peers,
                                               [level("linear:lin-ada", "L3"), level("github:ada-synth", "L3")])
    pstore.upsert(dup)

    ranges = level_ranges(pstore, tstore, team, ON4, tstore.load(LevelEntry), NOW)
    items = ranges["L3"]["items_per_available_week"]
    assert (items["p25"], items["p75"], items["n_peers"], items["weeks"]) == (2.5, 3.5, 7, 26)
    # Reports' small items take 2 days; peers' 1..4 days; the weekly 5-point item (10 days) is left out.
    ct = ranges["L3"]["cycle_time_small"]
    assert (ct["p25"], ct["p75"], ct["n_peers"]) == (2.0, 2.5, 7)
    prs = ranges["L3"]["prs_merged_per_week"]
    assert (prs["p25"], prs["p75"], prs["n_peers"]) == (2.0, 2.0, 7)
    revs = ranges["L3"]["reviews_given_per_week"]  # self-reviews and bots never count
    assert (revs["p25"], revs["p75"], revs["n_peers"]) == (1.0, 1.0, 7)

    got = {p: compare(p, pstore, tstore, team, ON4, tstore.load(LevelEntry), NOW) for p in reports}
    assert {p: g["measures"]["items_per_available_week"]["position"] for p, g in got.items()} == \
        {"ada": "above", "bo": "below", "cy": "within"}
    ada = got["ada"]
    assert (ada["person"], ada["level"], ada["status"], ada["caveat"]) == ("ada", "L3", "ok", CAVEAT)
    assert CAVEAT == ("Output depends on the kind of work. Compare within the same kind of role "
                      "before drawing conclusions.")
    assert sorted(ada["measures"]) == sorted(MEASURES)
    m = ada["measures"]["items_per_available_week"]
    assert (m["n_peers"], m["weeks"], m["adjusted"]) == (7, 26, False)  # includes unadjusted peers
    assert all(v["adjusted"] is False for v in ada["measures"].values())
    assert "not adjusted" in ada["note"].lower()


def test_not_enough_peers_at_four(tmp_path):
    reports = {"ada": ("L4", {"items": 3, "prs": 1, "reviews": 1})}
    peers = [(f"p{i}", "L4", {"items": 2, "prs": 1, "reviews": 1}) for i in range(3)]
    data, team, tstore, pstore, levels = setup(tmp_path, reports, peers)
    ranges = level_ranges(pstore, tstore, team, ON, levels, NOW)
    few = {"status": "not_enough_peers", "n_peers": "<5", "detail": "fewer than 5 engineers at this level"}
    assert ranges["L4"] == {m: few for m in MEASURES}
    out = compare("ada", pstore, tstore, team, ON, levels, NOW)
    assert out["status"] == "ok"
    assert out["measures"] == {m: few for m in MEASURES}
    r = cli(data, "compare", "--person", "ada")
    assert r.exit_code == 0 and "fewer than 5 engineers at this level" in r.output
    assert "4 engineers" not in r.output and "3 engineers" not in r.output
    assert '"n_peers": 4' not in cli(data, "compare", "--person", "ada", "--json").output


def test_identity_without_data_excluded(tmp_path):
    reports = {"ada": ("L3", {"items": 3, "prs": 1, "reviews": 1})}
    peers = [(f"p{i}", "L3", {"items": 2, "prs": 1, "reviews": 1}) for i in range(4)]
    peers.append(("short", "L3", {"weeks": 7, "items": 2, "prs": 1, "reviews": 1}))  # 7 active weeks < 8
    ghosts = [level("linear:lin-ghost", "L3"), level("github:ghost-login", "L3")]  # no data at all
    data, team, tstore, pstore, levels = setup(tmp_path, reports, peers, ghosts)
    out = compare("ada", pstore, tstore, team, ON, levels, NOW)
    assert out["measures"]["items_per_available_week"]["status"] == "not_enough_peers"

    recs, lv = peer("eight", "L3", weeks=8, items=2, prs=1, reviews=1)  # exactly 8 active weeks counts
    pstore.upsert(recs)
    out = compare("ada", pstore, tstore, team, ON, [*levels, *lv], NOW)
    m = out["measures"]["items_per_available_week"]
    assert (m["status"], m["n_peers"], m["position"]) == ("ok", 6, "above")


def _numbers(obj) -> list:
    if isinstance(obj, bool):
        return []
    if isinstance(obj, (int, float)):
        return [obj]
    if isinstance(obj, dict):
        return [n for v in obj.values() for n in _numbers(v)]
    if isinstance(obj, list):
        return [n for v in obj for n in _numbers(v)]
    return []


def test_compare_json_has_no_peer_names_or_values(tmp_path):
    reports = {"ada": ("L3", {"items": 3, "prs": 1, "reviews": 2})}
    # Distinctive peer values: 7 and 9 items a week, 1.75-day cycle times, 4 PRs a week.
    peers = [(f"zed{i}", "L3", {"items": n, "cycle_days": 1.75, "prs": 4, "reviews": 3})
             for i, n in enumerate([7, 9, 7, 9, 7])]
    data, team, tstore, pstore, levels = setup(tmp_path, reports, peers)
    pstore.upsert([LinearUser(id="lin-zed0", name="Zed Secretname", email="zed@example.com")])

    r = cli(data, "compare", "--person", "ada", "--json")
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out["status"] == "ok" and out["level"] == "L3"
    for planted in ("zed", "Secretname", "lin-zed", "-login", "example.com"):
        assert planted not in r.output
    # The only numbers are peer counts and weeks: no individual values, no range bounds.
    assert set(_numbers(out)) == {6, 26}
    r = cli(data, "compare", "--person", "ada")
    assert r.exit_code == 0 and "zed" not in r.output and CAVEAT in r.output
    assert "items_per_available_week: above" in r.output or "items_per_available_week: below" in r.output


class FakeLinear:
    """Answers the issues and team queries for one peer team; read-only."""

    def __init__(self):
        self.calls: list[str] = []

    def query(self, q: str, variables: dict) -> dict:
        self.calls.append(q.split("(")[0].split()[-1])
        if "query Issues" in q:
            node = {
                "id": "pi-1", "identifier": "PEER-1", "title": "Secret peer roadmap item", "estimate": 2,
                "priority": 1, "sortOrder": 1.0, "projectMilestone": None, "createdAt": "2026-11-01T10:00:00Z",
                "startedAt": "2026-11-02T10:00:00Z", "completedAt": "2026-11-04T10:00:00Z", "canceledAt": None,
                "updatedAt": "2026-11-04T10:00:00Z", "team": {"id": PEER_TEAM_ID}, "project": None,
                "cycle": None, "assignee": {"id": "lin-zed"}, "creator": {"id": "lin-zed"}, "parent": None,
                "state": {"id": "ps-done"}, "labels": {"nodes": [{"name": "SecretLabel"}]},
                "comments": {"nodes": [{"id": "c1", "createdAt": "2026-11-03T10:00:00Z", "user": {"id": "lin-zed"}}]},
                "relations": {"nodes": []}, "attachments": {"nodes": []},
                "history": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}},
            }
            return {"issues": {"nodes": [node], "pageInfo": {"hasNextPage": False, "endCursor": None}}}
        empty = {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}
        return {"team": {"id": PEER_TEAM_ID, "issueEstimationType": "fibonacci", "cyclesEnabled": False,
                         "cycleDuration": None, "states": empty, "labels": empty, "cycles": empty,
                         "projects": empty,
                         "members": {"nodes": [{"id": "lin-zed", "name": "Zed Secretname", "email": "z@x.y"}],
                                     "pageInfo": {"hasNextPage": False, "endCursor": None}}}}


class FakeGitHub:
    def __init__(self):
        self.paths: list[str] = []

    def paginate(self, path: str, params: dict | None = None):
        self.paths.append(path)
        if path == f"/repos/{PEER_REPO}/pulls":
            yield {"number": 7, "title": "Secret PR title", "body": "Secret body", "user": {"login": "zed-login"},
                   "head": {"ref": "secret-branch"}, "labels": [], "created_at": "2026-11-02T10:00:00Z",
                   "merged_at": "2026-11-03T10:00:00Z", "merge_commit_sha": "abc",
                   "updated_at": "2026-11-03T10:00:00Z"}
        elif path == f"/repos/{PEER_REPO}/pulls/7/reviews":
            yield {"id": 1, "user": {"login": "yan-login"}, "state": "APPROVED",
                   "submitted_at": "2026-11-03T09:00:00Z", "body": "Secret review text"}
        else:
            raise AssertionError(f"unexpected request {path}")

    def get(self, path, params=None):
        raise AssertionError(f"unexpected request {path}")


def test_peer_store_separate_root(tmp_path):
    data = tmp_path / "data"
    ctx, team_store = people_ctx({"snapshots": False}, NOW, store_root=data)
    team_store.write_state("cursors", {"linear:EXA": "2026-11-20T00:00:00Z"})
    cfg = ON.model_copy(update={"peers": ON.peers.model_copy(update={
        "linear_team_ids": [PEER_TEAM_ID], "repos": [PEER_REPO]})})
    save_people(cfg, writable_people_path(data))
    lin, gh = FakeLinear(), FakeGitHub()

    out = peer_sync(CONFIG_DIR, data, NOW, linear=lin, github=gh)
    assert out["status"] == "ok" and out["sources"]["linear"]["ok"] and out["sources"]["github"]["ok"]
    assert gh.paths == [f"/repos/{PEER_REPO}/pulls", f"/repos/{PEER_REPO}/pulls/7/reviews"]  # no files/commits/deploys

    peers = JsonlStore(data / "peers")
    assert [i.id for i in peers.load(Issue)] == ["pi-1"] and [p.id for p in peers.load(PullRequest)] == [f"{PEER_REPO}#7"]
    assert [r.author for r in peers.load(PrReview)] == ["yan-login"]
    assert [s.estimation_type for s in peers.load(TeamSettings)] == ["fibonacci"]
    assert peers.load(LinearUser) == [] and peers.load(IssueComment) == []  # no names, no comments kept
    # Nothing landed in the team store, and its cursors are untouched; the peer store has its own.
    assert JsonlStore(data).load(Issue) == [] and JsonlStore(data).load(PullRequest) == []
    assert team_store.read_state("cursors") == {"linear:EXA": "2026-11-20T00:00:00Z"}
    assert set(peers.read_state("cursors")) == {f"linear:{PEER_TEAM_ID}", f"github:{PEER_REPO}"}
    stored = "".join(p.read_text() for p in (data / "peers").rglob("*") if p.is_file())
    for secret in ("Secret", "SecretLabel", "secret-branch", "Zed"):
        assert secret not in stored


# ------------------------------------------------------------------ A9 fairness fixes


def _five_peers(**spec):
    return [(f"p{i}", "L3", {"items": 3, "prs": 1, "reviews": 1, **spec}) for i in range(5)]


def test_report_position_unadjusted_when_range_has_peers(tmp_path):
    # Ada works half time with known time off: 3 items a week is 6 per available week. Peers have no
    # time-off data, so with peers in the range she is placed by her unadjusted 3 a week.
    reports = {"ada": ("L3", {"items": 3, "prs": 1, "reviews": 1})}
    data, team, tstore, pstore, levels = setup(tmp_path, reports, _five_peers(),
                                               people_extra={"ada": {"allocation": 0.5}})
    tstore.upsert([TimeOffCoverage(id="calendar:ada:x", person="ada", source="calendar", start=date(2026, 1, 1),
                                   end=date(2026, 12, 31), recorded_at=NOW)])
    out = compare("ada", pstore, tstore, team, ON, levels, NOW)
    m = out["measures"]["items_per_available_week"]
    assert (m["status"], m["position"], m["adjusted"]) == ("ok", "within", False)
    assert "not adjusted" in out["note"].lower()


def test_ineligible_reports_left_out_of_ranges(tmp_path):
    # ed is ramping and bo left mid-window: neither is in the range or its count.
    reports = {"ada": ("L3", {"items": 3, "prs": 1, "reviews": 1}),
               "ed": ("L3", {"items": 40, "prs": 1, "reviews": 1}),
               "bo": ("L3", {"items": 40, "prs": 1, "reviews": 1})}
    extra = {"ed": {"team_start": date(2026, 10, 1)}, "bo": {"team_end": date(2026, 11, 1)}}
    data, team, tstore, pstore, levels = setup(tmp_path, reports, _five_peers(), people_extra=extra)
    r = level_ranges(pstore, tstore, team, ON, levels, NOW)["L3"]["items_per_available_week"]
    assert (r["n_peers"], r["p25"], r["p75"]) == (6, 3.0, 3.0)
    assert compare("ed", pstore, tstore, team, ON, levels, NOW)["status"] == "ramping"


def test_small_items_estimated_one_to_three(tmp_path):
    reports = {"ada": ("L3", {"items": 3, "points": 2, "prs": 1, "reviews": 1})}
    data, team, tstore, pstore, levels = setup(tmp_path, reports, _five_peers(points=0, cycle_days=9.0))
    ct = level_ranges(pstore, tstore, team, ON, levels, NOW)["L3"]["cycle_time_small"]
    assert ct["status"] == "not_enough_peers"  # estimate 0 is not a small item
    data, team, tstore, pstore, levels = setup(tmp_path / "b", reports, _five_peers(points=1, cycle_days=9.0))
    ct = level_ranges(pstore, tstore, team, ON, levels, NOW)["L3"]["cycle_time_small"]
    assert (ct["status"], ct["p25"]) == ("ok", 9.0)


def test_window_starts_at_latest_level_change(tmp_path):
    reports = {"ada": ("L3", {"items": 3, "prs": 1, "reviews": 1})}
    data, team, tstore, pstore, levels = setup(tmp_path, reports, _five_peers())
    ten_weeks = date(2026, 9, 14)  # Monday, 10 closed weeks before NOW
    tstore.upsert([RoleChange(id="ada:l3", person="ada", on=ten_weeks, level="L3", recorded_at=NOW)])
    out = compare("ada", pstore, tstore, team, ON, levels, NOW)
    m = out["measures"]["items_per_available_week"]
    assert (out["status"], m["weeks"]) == ("ok", 10)
    assert out["window"] == {"from": "2026-09-14", "to": "2026-11-22"}
    tstore.upsert([RoleChange(id="ada:l3", person="ada", on=date(2026, 10, 19), level="L3", recorded_at=NOW)])
    out = compare("ada", pstore, tstore, team, ON, levels, NOW)
    assert (out["status"], out["measures"]) == ("not_enough_history_at_level", {})
    # A level entry's `since` for the person's identity counts as a level change too.
    tstore.delete(RoleChange, ["ada:l3"])
    since = [LevelEntry(id="github:ada-synth", identity="github:ada-synth", level="L3", since=date(2026, 10, 19))]
    out = compare("ada", pstore, tstore, team, ON, [*levels, *since], NOW)
    assert out["status"] == "not_enough_history_at_level"


def test_only_non_reports_count_toward_min_peers(tmp_path):
    # Ruling P16: 4 peers and 3 reports is 7 engineers, but only 4 are not Bryan's reports.
    reports = {p: ("L3", {"items": 3, "prs": 1, "reviews": 1}) for p in ("ada", "bo", "cy")}
    data, team, tstore, pstore, levels = setup(tmp_path, reports, _five_peers()[:4])
    r = level_ranges(pstore, tstore, team, ON, levels, NOW)["L3"]["items_per_available_week"]
    assert r == {"status": "not_enough_peers", "n_peers": "<5", "detail": "fewer than 5 engineers at this level"}
    recs, lv = peer("p4", "L3", items=3, prs=1, reviews=1)
    pstore.upsert(recs)
    r = level_ranges(pstore, tstore, team, ON, [*levels, *lv], NOW)["L3"]["items_per_available_week"]
    assert (r["status"], r["n_peers"]) == ("ok", 8)  # reports are still in the range values


def _sync_cli(tmp_path, monkeypatch, results, *extra):
    from typer.testing import CliRunner
    from em.cli import app
    from em.sources import SyncResult
    data = tmp_path / "data"
    r = CliRunner()
    assert r.invoke(app, ["person", "peers", "enable", "--approved-on", "2026-11-01", "--note", "ok",
                          "--data", str(data)]).exit_code == 0
    monkeypatch.setenv("LINEAR_API_KEY", "x")
    monkeypatch.setenv("GITHUB_TOKEN", "y")
    monkeypatch.setattr("em.people.cli.LinearClient", lambda key: object())
    monkeypatch.setattr("em.people.cli.GitHubClient", lambda key: object())
    monkeypatch.setattr("em.people.peers.sync_explicit",
                        lambda *a, **k: {s: SyncResult(s, ok, error=err) for s, (ok, err) in results.items()})
    return r.invoke(app, ["person", "peers", "sync", "--data", str(data), *extra])


RAW = "Linear team not found: team-payments-9f2 in otherorg/payments-service"


def test_peers_sync_failure_exits_1_with_categories_only(tmp_path, monkeypatch):
    res = _sync_cli(tmp_path, monkeypatch, {"linear": (False, RAW), "github": (False, "HTTP 401 bad")})
    assert res.exit_code == 1
    assert "linear: failed (not_found)" in res.output and "github: failed (auth)" in res.output
    assert "team-payments" not in res.output and "otherorg" not in res.output
    js = _sync_cli(tmp_path, monkeypatch, {"linear": (False, RAW), "github": (False, RAW)}, "--json")
    assert js.exit_code == 1 and "team-payments" not in js.output and "detail" not in js.output


def test_peers_sync_partial_exits_2_and_detail_shows_raw_text(tmp_path, monkeypatch):
    res = _sync_cli(tmp_path, monkeypatch, {"linear": (False, RAW), "github": (True, None)})
    assert res.exit_code == 2 and "team-payments" not in res.output
    res = _sync_cli(tmp_path, monkeypatch, {"linear": (False, RAW), "github": (True, None)}, "--detail")
    assert res.exit_code == 2 and "team-payments-9f2" in res.output


def test_peers_sync_ok_exits_0(tmp_path, monkeypatch):
    assert _sync_cli(tmp_path, monkeypatch, {"linear": (True, None), "github": (True, None)}).exit_code == 0


def test_peer_store_drops_issue_urls():
    from em.model import Issue
    from em.people.peers import _minimal
    t = datetime(2026, 11, 1, tzinfo=UTC)
    issue = Issue(id="i", key="PAY-1", team_id="t", title="x", state_id="s", created_at=t, updated_at=t,
                  url="https://linear.app/other/issue/PAY-1/secret-title")
    assert _minimal(issue).url is None
