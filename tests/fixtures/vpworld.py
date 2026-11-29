"""The VP-page test world: six comparison teams with private labels and another team's repo, our own team,
and planted canaries (health-check and after-hours rows, accepted evidence) that must never reach the page."""

import shutil
from datetime import UTC, date, datetime
from pathlib import Path

from conftest import NOW
from em.compare.config import load_compare, save_compare, writable_compare_path
from em.compute import write_snapshots
from em.config import save_team
from em.metrics.rows import MetricRow
from em.people.evidence import EvidenceEntry
from em.store.jsonl import JsonlStore
from fixtures.comparefix import compare_world
from fixtures.synth import REPO, synth_config

CONFIG = Path(__file__).resolve().parent.parent.parent / "config"
LABELS = {"t1": "CANARY-LABEL-ALPHA", "t3": "CANARY-LABEL-GAMMA"}
OTHER_REPO = "canary-org/secret-service"


def build_vp_world(root: Path) -> dict:
    """Build the world under `root`; returns {"root", "data", "store", "cfg"}."""
    ours, cfg, _ = compare_world(6, NOW, {"t2": {"shared": True}, "t3": {"weeks": 8}, "t4": {"weeks": 9},
                                          "t5": {"weeks": 7}}, root=root)
    data = root / "data"
    cc = load_compare(CONFIG, data)
    for t in cc.teams:
        t.label = LABELS.get(t.key)
        t.repos = [OTHER_REPO if r == REPO else r for r in t.repos] if t.key == "t4" else t.repos
    cc.vp_page.focus = ["Cut PR review time"]
    save_compare(cc, writable_compare_path(data))
    shutil.copytree(root / "ours", data, dirs_exist_ok=True)
    save_team(synth_config(), data / "config" / "teams" / "exa.yaml")
    store = JsonlStore(data)
    t = datetime(2026, 11, 20, tzinfo=UTC)

    def planted(mid, value, **extras):
        return MetricRow(metric_id=mid, team="EXA", period_kind="week", period="W47", period_start=t, value=value,
                         n=1, coverage=1.0, method_version=1, data_as_of=t, computed_at=t, status="ok",
                         extras=extras, signals=["CANARY-SIGNAL"])
    write_snapshots(store, [planted("health_check.fun", 4.4421), planted("wellbeing.after_hours_share", 0.31337),
                  planted("people.stuck", 1.0, note="CANARY-PACKET")])
    store.upsert([EvidenceEntry(id="e1", person="alex", date=date(2026, 11, 20), theme="delivery", kind="pr",
                                title="CANARY-EVIDENCE", link="https://x/CANARY-EVIDENCE", source="manual",
                                source_ref="r1", status="accepted", found_at=t)])
    return {"root": root, "data": data, "store": store, "cfg": cfg}
