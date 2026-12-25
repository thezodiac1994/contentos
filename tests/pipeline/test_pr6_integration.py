"""End-to-end integration tests for PR 6 pipeline wiring and eval delta harness."""
from __future__ import annotations

import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from contentos.pipeline.pipeline_wiring import (
    route_recovery_action,
    run_post_render_production_hook,
    run_pre_render_visual_hook,
    run_pre_tts_preflight,
    run_preflight_with_retry,
)
from contentos.quality.faults import (
    Fault,
    FaultCategory,
    FaultSeverity,
    RecoveryAction,
)
from contentos.router.router_failover import ModelTier
from scripts.eval_episode_delta import (
    evaluate_delta,
    main as eval_main,
    score_manifest,
)


def _pilot_877_rev17_fixture() -> dict:
    """Negative fixture representing pilot 877 rev 17 defects."""
    return {
        "episode_id": "pilot-877-rev17",
        "scenes": [
            {
                "scene_id": "scene_01",
                "composition": "ColdOpen",
                "start_s": 0.0,
                "duration_s": 12.0,
                "narration": "Let's dive in because the answer is Kevlar wraps the case.\nIn summary, that is all.",
                "citations": [],
                "sfx": "tick",
                "max_static_hold_s": 7.5,
            },
            {
                "scene_id": "scene_02",
                "composition": "KineticType",
                "start_s": 12.0,
                "duration_s": 14.0,
                "narration": "The engine spins very fast and stays intact under stress.",
                "citations": [],
                "is_technical_chapter": True,
                "sfx": "tick",
                "max_static_hold_s": 6.2,
            },
            {
                "scene_id": "scene_03",
                "composition": "Outro",
                "start_s": 26.0,
                "duration_s": 10.0,
                "narration": "Fatalities from an uncontained rotor breach can be catastrophic.",
                "citations": [],
                "sfx": "rise",
                "max_static_hold_s": 5.5,
            },
        ],
    }


def _clean_candidate_fixture() -> dict:
    """Clean candidate episode beating pilot 877 rev 17 across all gates."""
    return {
        "episode_id": "pilot-877-pr6-candidate",
        "scenes": [
            {
                "scene_id": "scene_01",
                "composition": "ColdOpen",
                "start_s": 0.0,
                "duration_s": 12.0,
                "narration": "A commercial turbofan can lose 100% of its thrust and still pass certification.",
                "citations": ["FAA 14 CFR 33.94"],
                "sfx": "soft_whoosh",
                "max_static_hold_s": 2.4,
            },
            {
                "scene_id": "scene_02",
                "composition": "DiagramBuild",
                "start_s": 12.0,
                "duration_s": 16.0,
                "narration": "At 12000 RPM the containment ring absorbs 350000 joules without breaching the cowling.",
                "citations": ["FAA AC 33.94-1"],
                "is_technical_chapter": True,
                "sfx": "tick",
                "max_static_hold_s": 3.1,
            },
            {
                "scene_id": "scene_03",
                "composition": "ProcessSteps",
                "start_s": 28.0,
                "duration_s": 14.0,
                "narration": "Load drops through the 4-stage mount path within 45 ms so the wing spar stays intact.",
                "citations": ["FAA 14 CFR 33.94"],
                "is_technical_chapter": True,
                "sfx": "sub_pulse",
                "max_static_hold_s": 2.8,
            },
        ],
    }


def test_recovery_action_separation() -> None:
    infra = Fault(
        scene_id="scene_02",
        rule_id="infra.remotion_timeout",
        category=FaultCategory.INFRA_RENDER,
        severity=FaultSeverity.BLOCKER,
        evidence="Worker timed out",
        fix_instruction="Clear stalled render job and retry.",
        recovery_action=RecoveryAction.RETRY_CLEAR_JOBS,
    )
    assert route_recovery_action(infra).action is RecoveryAction.RETRY_CLEAR_JOBS

    score = Fault(
        scene_id="scene_02",
        rule_id="score.pacing_borderline",
        category=FaultCategory.QUALITY_SCORE,
        severity=FaultSeverity.WARNING,
        evidence="WPM slightly above range",
        fix_instruction="Accept score or tighten pacing.",
        recovery_action=RecoveryAction.ACCEPT_SCORE,
    )
    assert route_recovery_action(score).action is RecoveryAction.ACCEPT_SCORE

    script = Fault(
        scene_id="scene_01",
        rule_id="script.cold_open_no_spoilers",
        category=FaultCategory.SCRIPT_RULE,
        severity=FaultSeverity.BLOCKER,
        evidence="Spoiler in ColdOpen",
        fix_instruction="Patch scene_01 to preserve tension.",
        recovery_action=RecoveryAction.PATCH_SCENE,
    )
    assert route_recovery_action(script).action is RecoveryAction.PATCH_SCENE


def test_pre_tts_preflight_applies_deletion_critic_and_sfx_policy() -> None:
    dirty = _pilot_877_rev17_fixture()["scenes"]
    res = run_pre_tts_preflight(dirty)
    assert res.deletion_report.deleted_count >= 1
    # Somber scene_03 must be silenced to "none" and consecutive "tick" cleared.
    assert res.scenes[2]["sfx"] == "none"
    assert res.scenes[1]["sfx"] != res.scenes[0]["sfx"]
    # ScriptJudge / RSI still catch missing numeric anchors & citations.
    assert not res.passed
    assert "TARGETED PATCH FEEDBACK" in res.prompt_feedback


def test_preflight_retry_loop_escalates_and_passes() -> None:
    seen_tiers: list[ModelTier] = []
    failing_scenes = _pilot_877_rev17_fixture()["scenes"]
    clean_scenes = _clean_candidate_fixture()["scenes"]

    def fake_patch(scenes, prompt_feedback, tier: ModelTier, model: str):
        seen_tiers.append(tier)
        assert "TARGETED PATCH FEEDBACK" in prompt_feedback
        # First patch still leaves a defect to trigger escalation on attempt 2.
        if len(seen_tiers) == 1:
            return [dict(s) for s in scenes], Decimal("0.05")
        return [dict(s) for s in clean_scenes], Decimal("0.12")

    res = run_preflight_with_retry(
        failing_scenes,
        patch_scene_fn=fake_patch,
        max_attempts=3,
    )
    assert res.passed
    assert res.attempts == 3
    assert res.total_cost_usd == Decimal("0.17")
    assert len(seen_tiers) == 2
    assert seen_tiers[1] in {ModelTier.PRIMARY, ModelTier.ESCALATION}


def test_pre_and_post_render_hooks_return_verdicts() -> None:
    vis_verdict = run_pre_render_visual_hook(_clean_candidate_fixture()["scenes"])
    assert vis_verdict.layer
    prod_verdict = run_post_render_production_hook({})
    assert prod_verdict.layer


def test_eval_episode_delta_pilot_877_loses_to_clean_candidate(tmp_path: Path) -> None:
    baseline_path = tmp_path / "pilot_877_rev17.json"
    candidate_path = tmp_path / "clean_candidate.json"
    baseline_path.write_text(json.dumps(_pilot_877_rev17_fixture()), encoding="utf-8")
    candidate_path.write_text(json.dumps(_clean_candidate_fixture()), encoding="utf-8")

    b_metrics = score_manifest(_pilot_877_rev17_fixture(), label="pilot_877_rev17")
    c_metrics = score_manifest(_clean_candidate_fixture(), label="clean_candidate")
    ok, reasons = evaluate_delta(b_metrics, c_metrics)
    assert ok, f"Expected clean candidate to beat pilot 877, got: {reasons}"
    assert c_metrics.blocker_faults < b_metrics.blocker_faults
    assert c_metrics.generic_template_pct < b_metrics.generic_template_pct
    assert c_metrics.consecutive_sfx_repeats < b_metrics.consecutive_sfx_repeats

    # CLI exits 0 when candidate beats baseline, non-zero when reversed.
    assert eval_main(["--baseline", str(baseline_path), "--candidate", str(candidate_path)]) == 0
    assert eval_main(["--baseline", str(candidate_path), "--candidate", str(baseline_path)]) == 1


def test_pipeline_run_cli_still_exposes_force_restart_and_once() -> None:
    out = subprocess.run(
        [sys.executable, "-m", "contentos.pipeline.run", "--help"],
        cwd=_REPO_ROOT,
        env={**dict(__import__("os").environ), "PYTHONPATH": str(_REPO_ROOT / "workers")},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "--force-restart" in out
    assert "--once" in out
