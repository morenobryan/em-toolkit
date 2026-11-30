"""`em demo generate` never writes into the data repo or over a folder that is not a demo sandbox."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from em.cli import app
from em.demo.safety import MARKER, MARKER_TEXT


def _storage(config_dir: Path, local_path: str) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "storage.yaml").write_text(f"owner: x\nrepo: y\nlocal_path: {local_path}\n")


@pytest.fixture(autouse=True)
def _light_generate(monkeypatch):
    """These tests are about the target folder, not the content: generate no teams (the full build takes ~40 s)."""
    import em.demo.generate as gen

    monkeypatch.setattr(gen, "OWN_TEAMS", ())
    monkeypatch.setattr(gen, "tour_steps", lambda *a, **k: [])


@pytest.fixture
def cfg(tmp_path):
    """A config dir whose storage.yaml protects <tmp>/realdata."""
    d = tmp_path / "cfg"
    _storage(d, str(tmp_path / "realdata"))
    return d


@pytest.fixture
def cfg_without_storage(tmp_path):
    d = tmp_path / "cfg-empty"
    d.mkdir()
    return d


def _run(out, config, *extra):
    return CliRunner().invoke(app, ["demo", "generate", "--out", str(out), "--config", str(config), *extra])


def test_writes_into_missing_folder(tmp_path, cfg_without_storage):
    out = tmp_path / "demo"
    r = _run(out, cfg_without_storage)
    assert r.exit_code == 0, r.output
    assert (out / MARKER).read_text() == MARKER_TEXT
    assert (out / "config").is_dir() and (out / "data").is_dir()
    assert f"next: open {out.resolve()}/TOUR.md" in r.output


def test_accepts_existing_empty_folder(tmp_path, cfg):
    out = tmp_path / "demo"
    out.mkdir()
    r = _run(out, cfg)
    assert r.exit_code == 0, r.output
    assert (out / MARKER).read_text() == MARKER_TEXT


def test_refuses_non_empty_folder_without_marker(tmp_path, cfg):
    out = tmp_path / "demo"
    out.mkdir()
    (out / "notes.txt").write_text("mine")
    r = _run(out, cfg)
    assert r.exit_code == 1 and "not a demo sandbox" in r.output
    assert sorted(p.name for p in out.iterdir()) == ["notes.txt"]


def test_marker_without_force_refuses(tmp_path, cfg):
    out = tmp_path / "demo"
    out.mkdir()
    (out / MARKER).write_text(MARKER_TEXT)
    (out / "TOUR.md").write_text("old")
    r = _run(out, cfg)
    assert r.exit_code == 1 and "--force" in r.output
    assert (out / "TOUR.md").read_text() == "old"


def test_force_removes_only_owned_entries(tmp_path, cfg):
    out = tmp_path / "demo"
    (out / "config").mkdir(parents=True)
    (out / "config" / "old.yaml").write_text("a: 1")
    (out / "data" / "stale").mkdir(parents=True)
    (out / "data" / "stale" / "x.jsonl").write_text("{}")
    (out / "pages").mkdir()
    (out / "pages" / "a.html").write_text("<p>")
    (out / "TOUR.md").write_text("old")
    (out / MARKER).write_text(MARKER_TEXT)
    r = _run(out, cfg, "--force")
    assert r.exit_code == 0, r.output
    assert not (out / "config" / "old.yaml").exists() and not (out / "data" / "stale").exists()
    assert (out / "TOUR.md").read_text() != "old"  # replaced by the new tour
    assert (out / "pages" / "a.html").exists()


def test_refuses_data_repo_path(tmp_path, cfg):
    r = _run(tmp_path / "realdata", cfg)
    assert r.exit_code == 1 and "data repo" in r.output


def test_refuses_inside_data_repo(tmp_path, cfg):
    r = _run(tmp_path / "realdata" / "demo", cfg)
    assert r.exit_code == 1 and "data repo" in r.output
    assert not (tmp_path / "realdata").exists()


def test_refuses_symlink_into_data_repo(tmp_path, cfg):
    (tmp_path / "realdata" / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "realdata" / "sub")
    r = _run(link, cfg)
    assert r.exit_code == 1 and "data repo" in r.output
    assert list((tmp_path / "realdata" / "sub").iterdir()) == []


def test_refuses_tilde_path_into_data_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    d = tmp_path / "cfg"
    _storage(d, "~/realdata")
    r = _run("~/realdata/demo", d)
    assert r.exit_code == 1 and "data repo" in r.output
    assert not (tmp_path / "realdata").exists()


def test_relative_local_path_resolves_against_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "cfg"
    _storage(d, "data")
    assert _run("data/demo", d).exit_code == 1
    assert _run("demo", d).exit_code == 0


def test_no_storage_yaml_skips_the_check(tmp_path, cfg_without_storage):
    assert _run(tmp_path / "realdata" / "demo", cfg_without_storage).exit_code == 0


def test_invalid_storage_yaml_refuses(tmp_path):
    d = tmp_path / "cfg"
    d.mkdir()
    (d / "storage.yaml").write_text("owner: [")
    r = _run(tmp_path / "demo", d)
    assert r.exit_code == 1 and "storage.yaml" in r.output
    assert not (tmp_path / "demo").exists()


def test_force_refuses_symlinked_owned_dir(tmp_path, cfg):
    out = tmp_path / "demo"
    out.mkdir()
    (out / MARKER).write_text(MARKER_TEXT)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("keep")
    (out / "data").symlink_to(elsewhere)
    r = _run(out, cfg, "--force")
    assert r.exit_code == 1
    assert (elsewhere / "keep.txt").exists()


def test_refuses_out_that_is_a_file(tmp_path, cfg):
    f = tmp_path / "afile"
    f.write_text("x")
    r = _run(f, cfg)
    assert r.exit_code == 1
    assert f.read_text() == "x"


def test_force_validates_every_owned_entry_before_deleting_any(tmp_path, cfg):
    out = tmp_path / "demo"
    (out / "config").mkdir(parents=True)
    (out / "config" / "keep.yaml").write_text("a: 1")
    (out / MARKER).write_text(MARKER_TEXT)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (out / "data").symlink_to(elsewhere)
    r = _run(out, cfg, "--force")
    assert r.exit_code == 1
    assert (out / "config" / "keep.yaml").exists()


def test_refuses_sandbox_that_contains_the_data_repo(tmp_path):
    out = tmp_path / "demo"
    (out / "data").mkdir(parents=True)
    (out / "data" / "x.jsonl").write_text("{}")
    (out / MARKER).write_text(MARKER_TEXT)
    d = tmp_path / "cfg"
    _storage(d, str(out / "data"))
    r = _run(out, d, "--force")
    assert r.exit_code == 1 and "data repo" in r.output
    assert (out / "data" / "x.jsonl").exists()


def _case_insensitive(tmp_path) -> bool:
    (tmp_path / "CaseProbe").write_text("x")
    return (tmp_path / "caseprobe").exists()


def test_refuses_case_changed_path_into_data_repo(tmp_path):
    if not _case_insensitive(tmp_path):
        pytest.skip("case-sensitive filesystem: a case-changed path is a different folder")
    (tmp_path / "CaseRepo").mkdir()
    d = tmp_path / "cfg"
    _storage(d, str(tmp_path / "CaseRepo"))
    r = _run(tmp_path / "caserepo" / "sub", d)
    assert r.exit_code == 1 and "data repo" in r.output
    assert list((tmp_path / "CaseRepo").iterdir()) == []


def test_refuses_case_changed_sandbox_around_the_data_repo(tmp_path):
    if not _case_insensitive(tmp_path):
        pytest.skip("case-sensitive filesystem: a case-changed path is a different folder")
    out = tmp_path / "Demo"
    (out / "data").mkdir(parents=True)
    (out / MARKER).write_text(MARKER_TEXT)
    d = tmp_path / "cfg"
    _storage(d, str(out / "data"))
    r = _run(tmp_path / "demo", d, "--force")
    assert r.exit_code == 1 and "data repo" in r.output
    assert (out / "data").exists()
