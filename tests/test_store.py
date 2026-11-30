import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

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


# ---------------------------------------------------------------- final finding 3


def _cycle(starts: str):
    from em.model import Cycle
    st = datetime.fromisoformat(starts).replace(tzinfo=timezone.utc)
    return Cycle(id="cyc-1", team_id="t", number=1, starts_at=st, ends_at=st + timedelta(days=7))


def test_partition_field_change_moves_record(tmp_path):
    from em.model import Cycle
    s = JsonlStore(tmp_path)
    s.upsert([_cycle("2026-10-28")])
    assert s.upsert([_cycle("2026-11-02")]) == 1  # the cycle was rescheduled into November
    d = tmp_path/"raw/linear/cycles"
    assert sorted(p.name for p in d.iterdir()) == ["2026-11.jsonl"]  # emptied partition removed
    assert [c.starts_at.month for c in s.load(Cycle)] == [11]
    assert rebuild(s, tmp_path/"c.sqlite")["cycles"] == 1
    assert s.upsert([_cycle("2026-11-02")]) == 0


def test_partition_move_keeps_other_records(tmp_path):
    from em.model import Cycle
    s = JsonlStore(tmp_path)
    other = _cycle("2026-10-05").model_copy(update={"id": "cyc-0"})
    s.upsert([other, _cycle("2026-10-28")])
    s.upsert([_cycle("2026-11-02")])
    assert sorted(c.id for c in s.load(Cycle)) == ["cyc-0", "cyc-1"]


def test_load_dedupes_by_id_last_partition_wins(tmp_path):
    from em.model import Cycle
    d = tmp_path/"raw/linear/cycles"; d.mkdir(parents=True)
    old, new = _cycle("2026-10-28"), _cycle("2026-11-02")
    (d/"2026-10.jsonl").write_text(old.model_dump_json() + "\n")
    (d/"2026-11.jsonl").write_text(new.model_dump_json() + "\n")
    assert [c.starts_at for c in JsonlStore(tmp_path).load(Cycle)] == [new.starts_at]


# ---------------------------------------------------------------- final finding 12


def _crash_on_replace(monkeypatch):
    import em.store.jsonl as jsonl_mod

    def boom(src, dst):
        raise OSError("simulated crash before rename")

    monkeypatch.setattr(jsonl_mod.os, "replace", boom)


def _assert_untouched(tmp_path, before):
    assert snapshot_bytes(tmp_path) == before  # old content intact, no temp file left behind


def test_upsert_write_is_atomic(tmp_path, monkeypatch):
    import pytest
    s = JsonlStore(tmp_path); s.upsert([issue("a", title="x")])
    before = snapshot_bytes(tmp_path)
    _crash_on_replace(monkeypatch)
    with pytest.raises(OSError):
        s.upsert([issue("a", title="y")])
    _assert_untouched(tmp_path, before)


def test_state_write_is_atomic(tmp_path, monkeypatch):
    import pytest
    s = JsonlStore(tmp_path); s.write_state("cursors", {"a": 1})
    before = snapshot_bytes(tmp_path)
    _crash_on_replace(monkeypatch)
    with pytest.raises(OSError):
        s.write_state("cursors", {"a": 2})
    _assert_untouched(tmp_path, before)


def test_partition_write_is_atomic(tmp_path, monkeypatch):
    import pytest
    s = JsonlStore(tmp_path); s.write_partition("snapshots/metrics/2026-11.jsonl", {"x": {"id": "x", "v": 1}})
    before = snapshot_bytes(tmp_path)
    _crash_on_replace(monkeypatch)
    with pytest.raises(OSError):
        s.write_partition("snapshots/metrics/2026-11.jsonl", {"x": {"id": "x", "v": 2}})
    _assert_untouched(tmp_path, before)


def test_delete_removes_ids_across_partitions_and_drops_empty_files(tmp_path):
    s = JsonlStore(tmp_path)
    s.upsert([issue("a", created="2026-10-03"), issue("b", created="2026-10-04"), issue("c", created="2026-11-01")])
    assert s.delete(Issue, ["a", "c", "missing"]) == 2
    assert [i.id for i in s.load(Issue)] == ["b"]
    assert sorted(p.name for p in (tmp_path/"raw/linear/issues").iterdir()) == ["2026-10.jsonl"]
    assert s.delete(Issue, ["a"]) == 0
    assert JsonlStore(tmp_path / "empty").delete(Issue, ["a"]) == 0


def test_get_reads_one_record_from_its_partition(tmp_path):
    store = JsonlStore(tmp_path)
    a, b = issue("1", created="2026-10-03"), issue("2", created="2026-11-03")
    store.upsert([a, b])
    created = datetime(2026, 10, 9, tzinfo=timezone.utc)
    assert Issue.partition_key(created) == a.partition() == "2026-10"
    assert store.get(Issue, "1", Issue.partition_key(created)) == a
    assert store.get(Issue, "2", "2026-10") is None  # it lives in another partition
    assert store.get(Issue, "3", "2026-10") is None
    assert store.get(Issue, "1", "1999-01") is None  # no file


def test_concurrent_cache_rebuilds_all_succeed(tmp_path):
    """I4: `em query` rebuilds the cache on every call; three at once used to crash on a table one
    of the others had just created."""
    import subprocess
    import sys
    s = JsonlStore(tmp_path)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    s.upsert([Issue(id=f"i{n}", key=f"EXA-{n}", team_id="t", title="x", state_id="s",
                    created_at=t0 + timedelta(hours=n), updated_at=t0) for n in range(2000)])
    script = ("import sys; from pathlib import Path; from em.store.jsonl import JsonlStore; "
              "from em.store.sqlite import rebuild\n"
              "for _ in range(10): rebuild(JsonlStore(Path(sys.argv[1])), Path(sys.argv[1]) / 'cache.sqlite')")
    procs = [subprocess.Popen([sys.executable, "-c", script, str(tmp_path)], stderr=subprocess.PIPE, text=True)
             for _ in range(3)]
    errors = [p.communicate(timeout=120)[1] for p in procs]
    assert [p.returncode for p in procs] == [0, 0, 0], errors
    con = sqlite3.connect(tmp_path / "cache.sqlite")
    assert con.execute('SELECT count(*) FROM "issues"').fetchone() == (2000,)
    con.close()
    assert not list(tmp_path.glob("cache.sqlite.*"))  # no temp file left behind


def test_ensure_cache_rebuilds_only_when_the_store_changed(tmp_path):
    from em.store.sqlite import ensure_cache
    s = JsonlStore(tmp_path)
    s.upsert([issue("a")])
    db = tmp_path / "cache.sqlite"
    assert ensure_cache(s, db) is True
    assert ensure_cache(s, db) is False
    s.upsert([issue("b")])
    assert ensure_cache(s, db) is True
    con = sqlite3.connect(db)
    assert con.execute('SELECT count(*) FROM "issues"').fetchone() == (2,)
    con.close()
    snap = tmp_path / "snapshots" / "metrics"
    snap.mkdir(parents=True)
    (snap / "2026-W47.jsonl").write_text(json.dumps({"id": "x", "metric_id": "m", "team": "t", "period": "p"}) + "\n")
    assert ensure_cache(s, db) is True
    db.unlink()
    assert ensure_cache(s, db) is True  # a missing cache is always built


def test_moved_record_is_written_before_it_leaves_its_old_partition(tmp_path, monkeypatch):
    """M7: a failure while writing the new partition must not lose the record."""
    import pytest

    import em.store.jsonl as jsonl
    s = JsonlStore(tmp_path)
    s.upsert([issue("a", created="2026-10-03")])
    real = jsonl.atomic_write

    def failing(path, text):
        if path.name == "2026-11.jsonl":
            raise OSError("disk full")
        real(path, text)

    monkeypatch.setattr(jsonl, "atomic_write", failing)
    with pytest.raises(OSError):
        s.upsert([issue("a", created="2026-11-02")])
    assert [i.id for i in s.load(Issue)] == ["a"]


def test_ensure_cache_sees_a_same_size_rewrite_within_one_mtime_tick(tmp_path):
    """Review fix (I4): on a coarse-mtime file system a same-size rewrite in the same tick keeps
    size and mtime; atomic_write's rename gives it a new inode and ctime."""
    import os
    from em.store.sqlite import ensure_cache
    store = JsonlStore(tmp_path)
    rel = "snapshots/metrics/2026-11.jsonl"
    store.write_partition(rel, {"a": {"id": "a", "metric_id": "m", "team": "t", "period": "p", "value": 1.0}})
    p = tmp_path / rel
    st = p.stat()
    db = tmp_path / "cache.sqlite"
    assert ensure_cache(store, db) is True
    store.write_partition(rel, {"a": {"id": "a", "metric_id": "m", "team": "t", "period": "p", "value": 2.0}})
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))  # what a 1-2 s mtime FS gives in the same tick
    assert p.stat().st_size == st.st_size and p.stat().st_mtime_ns == st.st_mtime_ns
    assert ensure_cache(store, db) is True
    con = sqlite3.connect(db)
    assert '"value":2.0' in con.execute('SELECT data FROM "metric_rows"').fetchone()[0]
    con.close()


def test_cache_version_is_part_of_the_fingerprint(monkeypatch):
    import em.store.sqlite as sq
    store = JsonlStore(Path("/nonexistent-store"))
    before = sq.fingerprint(store)
    monkeypatch.setattr(sq, "CACHE_VERSION", sq.CACHE_VERSION + 1)
    assert sq.fingerprint(store) != before


def test_duplicate_id_after_a_crash_loads_the_newer_copy(tmp_path, monkeypatch):
    """Review fix (M7): a crash between writing a moved record's new partition and dropping its
    old one leaves the id in two files; load prefers the more recently written file, not the
    one that sorts last."""
    import os

    import pytest
    s = JsonlStore(tmp_path)
    s.upsert([issue("a", title="old", created="2026-11-02")])
    old = tmp_path / "raw/linear/issues/2026-11.jsonl"
    st = old.stat()
    os.utime(old, ns=(st.st_atime_ns, st.st_mtime_ns - 10**9))

    def crash(*a, **kw):
        raise OSError("crash")

    monkeypatch.setattr(JsonlStore, "_drop_moved", crash)
    with pytest.raises(OSError):
        s.upsert([issue("a", title="new", created="2026-10-03")])  # moved to the earlier partition
    assert old.exists() and (tmp_path / "raw/linear/issues/2026-10.jsonl").exists()
    assert [i.title for i in s.load(Issue)] == ["new"]


def test_crash_after_rewriting_a_moved_records_old_partition_keeps_the_new_copy(tmp_path, monkeypatch):
    """Review repro (dup_load_order.py): c1 moves to October while c2, still in November, changes
    in the same upsert. A crash before the drop must not leave the stale c1 in the newer file."""
    import time

    import pytest

    from em.model import Cycle

    def cyc(i, start, n):
        return Cycle(id=i, team_id="t", number=n, starts_at=datetime(*start, tzinfo=timezone.utc),
                     ends_at=datetime(*start, 20, tzinfo=timezone.utc))

    s = JsonlStore(tmp_path)
    s.upsert([cyc("c1", (2026, 11, 3), 1), cyc("c2", (2026, 11, 10), 2)])
    time.sleep(0.01)

    def boom(*a, **k):
        raise KeyboardInterrupt("crash")

    monkeypatch.setattr(s, "_drop_moved", boom)
    with pytest.raises(KeyboardInterrupt):
        s.upsert([cyc("c1", (2026, 10, 27), 1), cyc("c2", (2026, 11, 10), 3)])
    got = {c.id: c for c in JsonlStore(tmp_path).load(Cycle)}
    assert got["c1"].starts_at == datetime(2026, 10, 27, tzinfo=timezone.utc) and got["c2"].number == 3


def test_two_partitions_swapping_records_lose_nothing_on_a_crash(tmp_path, monkeypatch):
    import pytest
    s = JsonlStore(tmp_path)
    s.upsert([issue("a", title="a0", created="2026-10-03"), issue("b", title="b0", created="2026-11-03")])

    def boom(*a, **k):
        raise KeyboardInterrupt("crash")

    monkeypatch.setattr(s, "_drop_moved", boom)
    with pytest.raises(KeyboardInterrupt):
        s.upsert([issue("a", title="a1", created="2026-11-04"), issue("b", title="b1", created="2026-10-04")])
    assert sorted(i.title for i in JsonlStore(tmp_path).load(Issue)) == ["a1", "b1"]
    monkeypatch.undo()
    s.upsert([issue("a", title="a1", created="2026-11-04"), issue("b", title="b1", created="2026-10-04")])
    for f in (tmp_path / "raw/linear/issues").glob("*.jsonl"):
        assert len(f.read_text().splitlines()) == 1  # one copy each after a clean upsert
