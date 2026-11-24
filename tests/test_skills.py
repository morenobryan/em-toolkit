import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name", ["em-setup", "em-sync", "em-metrics"])
def test_skill_frontmatter_and_no_agent_specific_tools(name):
    text = (ROOT / f"skills/{name}/SKILL.md").read_text()
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["name"] == name and len(fm["description"]) > 40
    assert not re.search(r"\b(Bash|Read|Write|Edit|Grep|Glob) tool\b", text)


def test_codex_path_points_at_skills():
    assert (ROOT / ".agents/skills").resolve() == (ROOT / "skills").resolve()


def test_codex_manifests_have_required_fields():
    root = json.loads((ROOT / "plugin.json").read_text())
    compat = json.loads((ROOT / ".codex-plugin/plugin.json").read_text())
    assert root["$schema"].startswith("https://agent-plugins.org/schemas/") and "skills" not in root
    assert compat["skills"] == "./skills/" and "$schema" not in compat
    for k in ["displayName", "shortDescription", "longDescription", "developerName",
              "category", "capabilities", "composerIcon", "logo"]:
        assert k in compat["interface"]
    assert len(compat["interface"]["displayName"]) <= 30
    assert len(compat["interface"]["shortDescription"]) <= 30
    assert (ROOT / compat["interface"]["logo"]).is_file()


def test_claude_manifest():
    m = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
    assert m["name"] == "em-toolkit" and m["version"] == "0.1.0"


def test_metrics_skill_forbids_self_computation():
    t = (ROOT / "skills/em-metrics/SKILL.md").read_text().lower()
    assert "never compute" in t and "rank" in t


def test_schedule_and_setup_docs_exist():
    s = (ROOT / "schedules/sync.md").read_text()
    assert "em data pull" in s and "em run --json" in s and "em data push" in s
    d = (ROOT / "docs/setup.md").read_text()
    assert "7 8,10,12,14,16,18 * * 1-5" in d and "api.linear.app" in d
