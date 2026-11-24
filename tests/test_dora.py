"""DORA metrics on the synthetic team.

Expected values are hand-computed from the weekly table in `fixtures/synth.py`. The synth
repo uses `linked_linear_team` attribution (Ruling R6), so a deploy is a team deploy only
when it ships a team PR: dep-1 (baseline), dep-5 (only #40, no ticket) and dep-8/9/10
(direct commits only) are NOT team deploys. Team, non-baseline deploys:
dep-2 (W41), dep-3 (W42), dep-4 (W43), dep-6 (W45), dep-7 (W46), dep-11 and dep-12 (W47).
"""

from datetime import timedelta

import pytest

from em.metrics.dora import compute_dora, failures, shipped_in
from em.model import PullRequest
from fixtures.synth import REPO, at, by_id, merge_sha, synth_ctx

DORA_IDS = {"dora.deploy_frequency", "dora.lead_time", "dora.change_failure_rate",
            "dora.unattributed_failures", "dora.recovery_time", "dora.rework_rate"}


# ---------------------------------------------------------------- brief tests (adapted per R6)


def test_deploy_with_three_prs_lead_times():
    # dep-7 Wed W46 12:00Z ships #45 (first commit Mon 20:00Z -> 40 h), #46 (Tue 06:00Z -> 30 h),
    # #47 (Tue 16:00Z -> 20 h): median 30, P85 = 30 + 0.7 * (40 - 30) = 37.
    r = by_id(compute_dora(synth_ctx()), period="2026-W46")["dora.lead_time"]
    assert r.n == 3 and r.value == pytest.approx(30.0)
    assert r.extras["p85"] == pytest.approx(37.0)


def test_revert_marks_shipping_deploy_failed():
    f = [x for x in failures(synth_ctx()) if x.kind == "revert"]
    assert len(f) == 1 and f[0].deploy_id == "example-org/app:dep-7"


def test_unlinked_incident_is_unattributed_not_spread():
    # linked_linear_team: W46 has one team deploy (dep-7), failed via the revert -> CFR 1/1.
    base = by_id(compute_dora(synth_ctx()), period="2026-W46")
    r = by_id(compute_dora(synth_ctx(extra_incident_unlinked=True)), period="2026-W46")
    assert r["dora.unattributed_failures"].value == 1
    assert r["dora.unattributed_failures"].extras["attribution_coverage"] == pytest.approx(0.0)
    assert r["dora.change_failure_rate"].value == pytest.approx(1 / 1)
    assert r["dora.change_failure_rate"].value == base["dora.change_failure_rate"].value
    assert r["dora.change_failure_rate"].n == base["dora.change_failure_rate"].n == 1


def test_unlinked_incident_whole_repo_cfr_unchanged():
    r = by_id(compute_dora(synth_ctx(extra_incident_unlinked=True, attribution="whole_repo")),
              period="2026-W46")
    assert r["dora.unattributed_failures"].value == 1
    assert r["dora.change_failure_rate"].value == pytest.approx(1 / 4)


def test_baseline_deploy_excluded():
    # First deploy week W41: dep-1 (baseline) and dep-2 (ships team PR #37) -> 1.
    rows = compute_dora(synth_ctx())
    first_week = min(r.period for r in rows if r.metric_id == "dora.deploy_frequency")
    assert first_week == "2026-W41"
    assert by_id(rows, period=first_week)["dora.deploy_frequency"].value == 1


def test_baseline_deploy_excluded_whole_repo():
    rows = compute_dora(synth_ctx(attribution="whole_repo"))
    assert by_id(rows, period="2026-W41")["dora.deploy_frequency"].value == 1


# ---------------------------------------------------------------- R6: linked vs whole_repo W46


def test_w46_linked_linear_team():
    # dep-8/9/10 ship no team PR -> not team deploys; only dep-7 counts, and it failed.
    r = by_id(compute_dora(synth_ctx()), period="2026-W46")
    assert r["dora.deploy_frequency"].value == 1
    assert r["dora.change_failure_rate"].value == pytest.approx(1.0)
    assert r["dora.change_failure_rate"].n == 1


def test_w46_whole_repo_original_targets():
    r = by_id(compute_dora(synth_ctx(attribution="whole_repo")), period="2026-W46")
    assert r["dora.deploy_frequency"].value == 4
    assert r["dora.change_failure_rate"].value == pytest.approx(1 / 4)
    assert r["dora.change_failure_rate"].n == 4
    assert r["dora.lead_time"].n == 3 and r["dora.lead_time"].value == pytest.approx(30.0)


# ---------------------------------------------------------------- attribution details


def test_shipped_in_first_non_baseline_team_deploy():
    s = shipped_in(synth_ctx())
    assert s[f"{REPO}#37"] == f"{REPO}:dep-2"
    assert s[f"{REPO}#46"] == f"{REPO}:dep-7"
    assert s[f"{REPO}#48"] == f"{REPO}:dep-11"
    assert f"{REPO}#40" not in s          # no-ticket PR is not a team PR
    assert f"{REPO}#36" not in s          # merged before the baseline, never shipped


def test_revert_times():
    # #48 created Mon W47 08:00Z, shipped in dep-11 Mon W47 15:00Z -> 7 h.
    f = next(x for x in failures(synth_ctx()) if x.kind == "revert")
    assert f.source_id == f"{REPO}#48"
    assert f.detected_at == at(47, 0, 8) and f.restored_at == at(47, 0, 15)


def test_revert_by_pr_number_resolves():
    ctx = synth_ctx()
    ctx.prs = [p.model_copy(update={"reverts_shas": [], "reverts_pr": 46}) if p.number == 48 else p
               for p in ctx.prs]
    f = [x for x in failures(ctx) if x.kind == "revert"]
    assert len(f) == 1 and f[0].deploy_id == f"{REPO}:dep-7"


def test_use_reverts_false_drops_revert_failures():
    ctx = synth_ctx()
    ctx.team.incidents.use_reverts = False
    assert not [x for x in failures(ctx) if x.kind == "revert"]


def test_linked_incident_attributed_to_dep3():
    # EXA-169 (incident) relates to EXA-164, whose PR #38 shipped in dep-3 (W42).
    f = [x for x in failures(synth_ctx()) if x.kind == "incident"]
    assert len(f) == 1
    assert f[0].deploy_id == f"{REPO}:dep-3" and f[0].source_id == "exa-169"
    rows = compute_dora(synth_ctx())
    assert by_id(rows, "2026-W42")["dora.change_failure_rate"].value == pytest.approx(1.0)
    # Incident is detected (created) in W43; dep-4 in W43 is NOT blamed by time proximity.
    assert by_id(rows, "2026-W43")["dora.change_failure_rate"].value == pytest.approx(0.0)
    w43 = by_id(rows, "2026-W43")["dora.unattributed_failures"]
    assert w43.value == 0 and w43.extras["attribution_coverage"] == pytest.approx(1.0)


def _hotfix(number: int, key: str, created, merged) -> PullRequest:
    return PullRequest(
        id=f"{REPO}#{number}", repo=REPO, number=number, author="ada-synth", title="Hotfix",
        body="", head_ref=f"hotfix/{key.lower()}", created_at=created, merged_at=merged,
        merge_commit_sha=merge_sha(number), first_commit_at=created, additions=1, deletions=1,
        linear_keys=[key], updated_at=merged)


def test_hotfix_linked_to_shipped_issue():
    # Hotfix for EXA-180 (PR #45 shipped in dep-7) created Thu W46 09:00Z, never deployed.
    pr = _hotfix(60, "EXA-180", at(46, 3, 9), at(46, 3, 9) + timedelta(minutes=30))
    ctx = synth_ctx(extra_prs=[pr])
    f = [x for x in failures(ctx) if x.kind == "hotfix"]
    assert len(f) == 1 and f[0].deploy_id == f"{REPO}:dep-7" and f[0].restored_at is None
    w46 = by_id(compute_dora(ctx), "2026-W46")
    assert w46["dora.change_failure_rate"].value == pytest.approx(1.0)   # dep-7 counted once
    assert w46["dora.recovery_time"].value is None
    assert w46["dora.recovery_time"].extras["unrestored"] == 1


def test_hotfix_label_also_counts():
    pr = _hotfix(61, "EXA-180", at(46, 3, 9), at(46, 3, 10)).model_copy(
        update={"head_ref": "ada/fix", "labels": ["hotfix"]})
    f = [x for x in failures(synth_ctx(extra_prs=[pr])) if x.kind == "hotfix"]
    assert len(f) == 1 and f[0].deploy_id == f"{REPO}:dep-7"


def test_hotfix_without_link_is_not_a_failure():
    pr = _hotfix(62, "EXA-999", at(46, 3, 9), at(46, 3, 10))
    assert not [x for x in failures(synth_ctx(extra_prs=[pr])) if x.kind == "hotfix"]


# ---------------------------------------------------------------- recovery, rework, empty weeks


def test_recovery_time_by_detection_week():
    rows = compute_dora(synth_ctx())
    # Incident EXA-169: created Tue W43 08:00Z, done Wed W43 15:00Z -> 31 h.
    assert by_id(rows, "2026-W43")["dora.recovery_time"].value == pytest.approx(31.0)
    # Revert #48: 7 h, detected W47.
    w47 = by_id(rows, "2026-W47")["dora.recovery_time"]
    assert w47.value == pytest.approx(7.0) and w47.n == 1 and w47.extras["unrestored"] == 0


def test_rework_rate_w47():
    # W47 team deploys dep-11 (ships revert #48) and dep-12 (#49) -> 1/2.
    r = by_id(compute_dora(synth_ctx()), "2026-W47")["dora.rework_rate"]
    assert r.value == pytest.approx(0.5) and r.n == 2


def test_empty_week_rows():
    # W44: dep-5 ships only #40 (no ticket) -> no team deploy under linked_linear_team.
    r = by_id(compute_dora(synth_ctx()), "2026-W44")
    assert set(r) == DORA_IDS
    assert r["dora.deploy_frequency"].value == 0 and r["dora.deploy_frequency"].status == "ok"
    assert r["dora.change_failure_rate"].value is None
    assert r["dora.rework_rate"].value is None
    assert r["dora.lead_time"].value is None


def test_no_rows_before_deploy_history_or_after_now():
    rows = compute_dora(synth_ctx())
    periods = {r.period for r in rows}
    assert min(periods) == "2026-W41" and max(periods) == "2026-W47"


def test_incidents_needs_review_not_configured():
    ctx = synth_ctx()
    ctx.team.incidents.review.status = "needs_review"
    rows = compute_dora(ctx)
    assert rows and all(r.status == "not_configured" and r.value is None for r in rows)


def test_catalogue_entries():
    cat = synth_ctx().catalogue
    for mid in DORA_IDS:
        d = cat.get(mid)
        assert d.requires == ["repos", "incidents"] and d.cross_team_safe
    assert cat.get("dora.change_failure_rate").sources == ["github", "linear"]
    assert cat.get("dora.lead_time").min_n == 5


def test_incident_relation_stored_on_ticket_side_is_attributed():
    # Move the EXA-169 <-> EXA-164 link to the ticket: EXA-164.relations -> exa-169, and
    # EXA-169.relations empty. EXA-164's PR #38 shipped in dep-3 -> still attributed there.
    from em.model import Relation
    ctx = synth_ctx()
    ctx.issues = [
        i.model_copy(update={"relations": []}) if i.key == "EXA-169"
        else i.model_copy(update={"relations": [Relation(type="related", issue_id="exa-169")]})
        if i.key == "EXA-164" else i
        for i in ctx.issues]
    f = [x for x in failures(ctx) if x.kind == "incident"]
    assert len(f) == 1 and f[0].deploy_id == f"{REPO}:dep-3"
    w43 = by_id(compute_dora(ctx), "2026-W43")["dora.unattributed_failures"]
    assert w43.value == 0 and w43.extras["attribution_coverage"] == pytest.approx(1.0)


def test_incident_linked_only_to_later_deploy_is_unattributed():
    # EXA-900 (created Wed W46 13:00Z) links to PR #49, which only ships in dep-12 (Fri W47):
    # a deploy after detection cannot have caused it.
    ctx = synth_ctx(extra_incident_unlinked=True)
    ctx.issues = [i.model_copy(update={"pr_urls": [f"https://github.com/{REPO}/pull/49"]})
                  if i.key == "EXA-900" else i for i in ctx.issues]
    f = next(x for x in failures(ctx) if x.source_id == "exa-900")
    assert f.deploy_id is None
    # Linking it to #46 (shipped in dep-7, Wed W46 12:00Z, before detection) attributes it.
    ctx.issues = [i.model_copy(update={"pr_urls": [f"https://github.com/{REPO}/pull/46"]})
                  if i.key == "EXA-900" else i for i in ctx.issues]
    f = next(x for x in failures(ctx) if x.source_id == "exa-900")
    assert f.deploy_id == f"{REPO}:dep-7"


# ---------------------------------------------------------------- final findings 1, 2


def test_dora_weeks_start_at_first_non_baseline_team_deploy():
    # Move the baseline dep-1 two weeks earlier (W39): it marks where deploy tracking began
    # but ships nothing, so W39/W40 would be false zeros. The series starts at dep-2 (W41).
    ctx = synth_ctx()
    ctx.deploys = [d.model_copy(update={"at": at(39, 1)}) if d.baseline else d for d in ctx.deploys]
    assert min(r.period for r in compute_dora(ctx)) == "2026-W41"


def _unknown_dep11(ctx):
    ctx.deploys = [d.model_copy(update={"commit_shas": [], "commits_unknown": True})
                   if d.id == f"{REPO}:dep-11" else d for d in ctx.deploys]
    return ctx


def test_commits_unknown_deploy_lowers_coverage_linked():
    # dep-11 (W47) compare failed: it cannot be attributed to the team. W47 counts only dep-12,
    # with coverage 1 known / (1 known + 1 unknown).
    r = by_id(compute_dora(_unknown_dep11(synth_ctx())), "2026-W47")
    df = r["dora.deploy_frequency"]
    assert df.value == 1 and df.coverage == pytest.approx(0.5)
    assert df.extras["commits_unknown_deploys"] == 1
    assert r["dora.change_failure_rate"].coverage == pytest.approx(0.5)
    assert r["dora.rework_rate"].coverage == pytest.approx(0.5)


def test_commits_unknown_deploy_lowers_coverage_whole_repo():
    r = by_id(compute_dora(_unknown_dep11(synth_ctx(attribution="whole_repo"))), "2026-W47")
    df = r["dora.deploy_frequency"]
    assert df.value == 2 and df.coverage == pytest.approx(0.5)


def test_known_commits_full_coverage():
    df = by_id(compute_dora(synth_ctx()), "2026-W47")["dora.deploy_frequency"]
    assert df.coverage == 1.0 and df.extras["commits_unknown_deploys"] == 0
