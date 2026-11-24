import json
import sqlite3
from datetime import datetime, timezone

from conftest import issue, snapshot_bytes

from em.model import Deploy, Issue, PullRequest
from em.store.jsonl import JsonlStore
from em.store.sqlite import rebuild


def test_upsert_is_idempotent_and_byte_identical(tmp_path):
    s = JsonlStore(tmp_path); recs = [issue("a"), issue("b")]
    assert s.upsert(recs) == 2
    before = snapshot_bytes(tmp_path)
    assert s.upsert(recs) == 0
    assert snapshot_bytes(tmp_path) == before


def test_upsert_changed_record_replaces_in_place(tmp_path):
    s = JsonlStore(tmp_path); s.upsert([issue("a", title="x")])
    assert s.upsert([issue("a", title="y")]) == 1
    assert [i.title for i in s.load(Issue)] == ["y"]


def test_partition_by_month(tmp_path):
    s = JsonlStore(tmp_path); s.upsert([issue("a", created="2026-10-03"), issue("b", created="2026-11-01")])
    assert sorted(p.name for p in (tmp_path/"raw/linear/issues").iterdir()) == ["2026-10.jsonl", "2026-11.jsonl"]


def test_sqlite_rebuild_counts(tmp_path):
    s = JsonlStore(tmp_path); s.upsert([issue("a"), issue("b")])
    assert rebuild(s, tmp_path/"c.sqlite")["issues"] == 2


def test_deterministic_format_and_sorted_by_id(tmp_path):
    s = JsonlStore(tmp_path); s.upsert([issue("b"), issue("a")])
    text = (tmp_path/"raw/linear/issues/2026-10.jsonl").read_text()
    lines = text.splitlines()
    assert text.endswith("\n") and [json.loads(l)["id"] for l in lines] == ["a", "b"]
    assert lines[0] == json.dumps(json.loads(lines[0]), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert "2026-10-03T00:00:00Z" in lines[0]


def test_state_roundtrip_and_missing(tmp_path):
    s = JsonlStore(tmp_path)
    assert s.read_state("x") == {}
    s.write_state("x", {"b": 1, "a": 2})
    assert s.read_state("x") == {"a": 2, "b": 1}


def test_pull_request_files_and_github_source(tmp_path):
    ts = datetime(2026, 10, 1, tzinfo=timezone.utc)
    pr = PullRequest(id="o/r#1", repo="o/r", number=1, author="u", title="t", body="", head_ref="h",
                     labels=[], created_at=ts, merged_at=None, merge_commit_sha=None, first_commit_at=None,
                     additions=1, deletions=2, linear_keys=[], reverts_shas=[], reverts_pr=None, updated_at=ts)
    assert pr.files == [] and PullRequest.SOURCE == "github" and PullRequest.ENTITY == "pull_requests"
    s = JsonlStore(tmp_path); s.upsert([pr])
    assert (tmp_path/"raw/github/pull_requests/2026-10.jsonl").exists()
    d = Deploy(id="d", repo="o/r", sha="x", at=ts, environment="prod", source="gha", status="success",
               commit_shas=[], baseline=False)
    assert d.partition() == "2026-10"


def test_sqlite_tables_and_metric_rows(tmp_path):
    s = JsonlStore(tmp_path); s.upsert([issue("a", labels=["x"])])
    snap = tmp_path/"snapshots/metrics"; snap.mkdir(parents=True)
    (snap/"2026-10.jsonl").write_text(json.dumps({"metric_id": "m", "team": "t", "period": "2026-10", "value": 1}) + "\n")
    db = tmp_path/"c.sqlite"
    counts = rebuild(s, db); assert counts["metric_rows"] == 1 and counts["pull_requests"] == 0
    assert rebuild(s, db) == counts
    row = sqlite3.connect(db).execute("select labels from issues").fetchone()
    assert json.loads(row[0]) == ["x"]


def test_unicode_line_separators_roundtrip(tmp_path):
    title = "a b c\u0085d"
    s = JsonlStore(tmp_path); recs = [issue("a", title=title)]
    assert s.upsert(recs) == 1
    assert [i.title for i in s.load(Issue)] == [title]
    assert s.upsert(recs) == 0
    snap = tmp_path/"snapshots/metrics"; snap.mkdir(parents=True)
    (snap/"m.jsonl").write_text(json.dumps({"metric_id": "m", "note": title}, ensure_ascii=False) + "\n", encoding="utf-8")
    counts = rebuild(s, tmp_path/"c.sqlite")
    assert counts["issues"] == 1 and counts["metric_rows"] == 1
