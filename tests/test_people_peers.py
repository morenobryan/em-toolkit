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
from em.people.roles import LevelEntry
from em.store.jsonl import JsonlStore
from fixtures.peoplefix import PEER_REPO, PEER_TEAM_ID, activity, people_ctx
from fixtures.synth import CATALOGUE, REPO, TEAM_ID

runner = CliRunner()
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
CONFIG_DIR = Path(CATALOGUE).parent
ON = PeopleConfig(peers=PeersConfig(enabled=True, approved_on=date(2026, 11, 1), approval_note="HR and works council"))


def level(identity: str, lvl: str) -> LevelEntry:
    return LevelEntry(id=identity, identity=identity, level=lvl)


def peer(name: str, lvl: str, **spec) -> tuple[list, list[LevelEntry]]:
    """Activity in the peer store for a peer with both identities, plus their level entries."""
    lin, gh = f"lin-{name}", f"{name}-login"
    return (activity({"linear": lin, "github": gh, **spec}, NOW),
            [level(f"linear:{lin}", lvl), level(f"github:{gh}", lvl)])


def setup(tmp_path, reports: dict[str, tuple[str, dict]], peers: list[tuple[str, str, dict]],
          extra_levels: list[LevelEntry] = (), cfg: PeopleConfig = ON):
    """Team store (with the reports' activity) and peer store under tmp_path/data."""
    data = tmp_path / "data"
    people = [{"id": pid, "level": lvl} for pid, (lvl, _) in reports.items()]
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

    ranges = level_ranges(pstore, tstore, team, ON, tstore.load(LevelEntry), NOW)
    items = ranges["L3"]["items_per_available_week"]
    assert (items["p25"], items["p75"], items["n_peers"], items["weeks"]) == (2.5, 3.5, 7, 26)
    # Reports' small items take 2 days; peers' 1..4 days; the weekly 5-point item (10 days) is left out.
    ct = ranges["L3"]["cycle_time_small"]
    assert (ct["p25"], ct["p75"], ct["n_peers"]) == (2.0, 2.5, 7)
    prs = ranges["L3"]["prs_merged_per_week"]
    assert (prs["p25"], prs["p75"], prs["n_peers"]) == (2.0, 2.0, 7)
    revs = ranges["L3"]["reviews_given_per_week"]  # self-reviews and bots never count
    assert (revs["p25"], revs["p75"], revs["n_peers"]) == (1.0, 1.0, 7)

    got = {p: compare(p, pstore, tstore, team, ON, tstore.load(LevelEntry), NOW) for p in reports}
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
    assert ranges["L4"] == {m: {"status": "not_enough_peers", "n_peers": 4} for m in MEASURES}
    out = compare("ada", pstore, tstore, team, ON, levels, NOW)
    assert out["status"] == "ok"
    assert out["measures"] == {m: {"status": "not_enough_peers", "n_peers": 4} for m in MEASURES}


def test_identity_without_data_excluded(tmp_path):
    reports = {"ada": ("L3", {"items": 3, "prs": 1, "reviews": 1})}
    peers = [(f"p{i}", "L3", {"items": 2, "prs": 1, "reviews": 1}) for i in range(3)]
    peers.append(("short", "L3", {"weeks": 7, "items": 2, "prs": 1, "reviews": 1}))  # 7 active weeks < 8
    ghosts = [level("linear:lin-ghost", "L3"), level("github:ghost-login", "L3")]  # no data at all
    data, team, tstore, pstore, levels = setup(tmp_path, reports, peers, ghosts)
    out = compare("ada", pstore, tstore, team, ON, levels, NOW)
    assert out["measures"]["items_per_available_week"] == {"status": "not_enough_peers", "n_peers": 4}

    recs, lv = peer("eight", "L3", weeks=8, items=2, prs=1, reviews=1)  # exactly 8 active weeks counts
    pstore.upsert(recs)
    out = compare("ada", pstore, tstore, team, ON, [*levels, *lv], NOW)
    m = out["measures"]["items_per_available_week"]
    assert (m["status"], m["n_peers"], m["position"]) == ("ok", 5, "above")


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
