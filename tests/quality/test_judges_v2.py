"""Pytest suite for ContentOS PR 2 quality judges, faults, and benchmarks."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from contentos.quality.faults import (
    Fault,
    FaultCategory,
    FaultSeverity,
    RecoveryAction,
    expand_scene_window,
    format_fault_feedback_for_prompt,
)
from contentos.quality.judges_v2 import (
    FinalProductionJudge,
    ScriptJudge,
    VisualStoryboardJudge,
    load_benchmarks,
)


def test_benchmarks_json_loads_expected_ranges():
    bm = load_benchmarks()
    g = bm["global"]
    assert g["hook_pacing"]["tension_window_s"] == {"min": 3.0, "max": 8.0}
    assert g["hook_pacing"]["first_number_s"] == {"min": 8.0, "max": 18.0}
    assert g["hook_pacing"]["spoiler_free_window_s"] == {"min": 0.0, "max": 30.0}
    assert g["visual_pacing"]["state_change_interval_s"] == {"min": 3.0, "max": 5.5}
    assert g["visual_pacing"]["max_static_s"] == 5.0
    assert g["visual_pacing"]["custom_visual_ratio"] == {"min": 0.72, "max": 0.88}
    assert g["narration"]["wpm_overall"] == {"min": 140, "max": 165}
    assert bm["profiles"]["aviation_mega_engineering"]["narration"]["wpm"] == {"min": 135, "max": 160}
    assert g["narration"]["numbers_per_min"] == {"min": 2.5, "max": 4.5}
    assert g["narration"]["filler_max_ratio"] == 0.05
    assert g["sfx"]["cues_per_min"] == {"min": 1.5, "max": 4.0}
    assert g["sfx"]["max_consecutive_identical_cues"] == 2


def test_fault_recovery_separation_blocks_infra_accept_score():
    with pytest.raises(ValidationError):
        Fault(
            scene_id="scene_03",
            rule_id="infra.remotion_timeout",
            category=FaultCategory.INFRA_RENDER,
            severity=FaultSeverity.BLOCKER,
            evidence="Remotion worker timed out after 300s",
            fix_instruction="Clear stalled render job and retry.",
            recovery_action=RecoveryAction.ACCEPT_SCORE,
        )

    valid = Fault(
        scene_id="scene_03",
        rule_id="infra.remotion_timeout",
        category=FaultCategory.INFRA_RENDER,
        severity=FaultSeverity.BLOCKER,
        evidence="Remotion worker timed out after 300s",
        fix_instruction="Clear stalled render job and retry.",
        recovery_action=RecoveryAction.RETRY_CLEAR_JOBS,
        stderr_snippet="TimeoutError: Chromium frame capture hung",
    )
    assert valid.recovery_action == RecoveryAction.RETRY_CLEAR_JOBS


def test_prompt_feedback_scopes_to_failing_scene_plus_neighbors():
    all_scenes = [f"scene_{i:02d}" for i in range(1, 20)]
    window = expand_scene_window(["scene_07"], all_scenes, neighbor_radius=1)
    assert window == ["scene_06", "scene_07", "scene_08"]

    fault = Fault(
        scene_id="scene_07",
        rule_id="script.banned_meta_framing",
        category=FaultCategory.SCRIPT_RULE,
        severity=FaultSeverity.ERROR,
        evidence='Quoted line: "Let\'s dive in to the data."',
        fix_instruction="Remove meta-framing.",
        recovery_action=RecoveryAction.PATCH_SCENE,
    )
    prompt = format_fault_feedback_for_prompt([fault], scene_window=all_scenes)
    assert "scene_06, scene_07, scene_08" in prompt
    assert "scene_15" not in prompt
    assert "script.banned_meta_framing" in prompt


def test_script_judge_positive_and_negative():
    judge = ScriptJudge()

    good_scenes = [
        {
            "scene_id": "scene_01",
            "composition": "ColdOpen",
            "start_s": 0.0,
            "duration_s": 12.0,
            "narration": "A commercial turbofan can lose every ounce of thrust and still pass certification.",
            "citations": ["FAA 14 CFR 33.94"],
        },
        {
            "scene_id": "scene_02",
            "composition": "DiagramBuild",
            "start_s": 12.0,
            "duration_s": 16.0,
            "narration": "At 12000 RPM the containment ring absorbs 350000 joules without breaching the cowling.",
            "citations": ["FAA AC 33.94-1"],
            "is_technical_chapter": True,
        },
    ]
    assert judge.evaluate(good_scenes).passed

    bad_scenes = [
        {
            "scene_id": "scene_01",
            "composition": "ColdOpen",
            "start_s": 0.0,
            "duration_s": 10.0,
            "narration": "Let's dive in because the answer is Kevlar wraps the case.\nIn summary, that is all.",
            "citations": [],
        },
        {
            "scene_id": "scene_02",
            "composition": "DiagramBuild",
            "start_s": 10.0,
            "duration_s": 10.0,
            "narration": "The engine spins very fast and stays intact under stress.",
            "citations": [],
            "is_technical_chapter": True,
        },
    ]
    verdict = judge.evaluate(bad_scenes)
    assert not verdict.passed
    rule_ids = {f.rule_id for f in verdict.faults}
    assert "script.cold_open_no_spoilers" in rule_ids
    assert "script.banned_meta_framing" in rule_ids
    assert "script.no_trailing_self_summary" in rule_ids
    assert "script.tech_chapter_numeric_anchors" in rule_ids


def test_visual_storyboard_judge_positive_and_negative():
    judge = VisualStoryboardJudge()

    good_scenes = [
        {
            "scene_id": "scene_01",
            "composition": "ColdOpen",
            "remotion_props": {"headline": "Engine passes with zero thrust"},
            "still": {"clipped_text": False, "slide_deck_look": False},
        },
        {
            "scene_id": "scene_02",
            "composition": "ComparisonTable",
            "remotion_props": {
                "columns": ["Metric", "Value"],
                "rows": [["RPM", "12,000"], ["Mass", "180 kg"]],
                "headline": "Containment trade-off",
            },
            "still": {"clipped_text": False, "slide_deck_look": False},
        },
    ]
    assert judge.evaluate(good_scenes).passed

    bad_scenes = [
        {
            "scene_id": "scene_01",
            "composition": "KineticType",
            "remotion_props": {"headline": "One two three four five six seven eight nine ten eleven twelve thirteen fourteen"},
            "still": {"clipped_text": True, "slide_deck_look": False},
        },
        {
            "scene_id": "scene_02",
            "composition": "KineticType",
            "remotion_props": {"bullets": ["A", "B", "C", "D"]},
            "still": {"slide_deck_look": True},
        },
        {
            "scene_id": "scene_03",
            "composition": "KineticType",
            "remotion_props": {"rows": [["Only one"]]},
            "still": {},
        },
    ]
    verdict = judge.evaluate(bad_scenes)
    assert not verdict.passed
    rule_ids = {f.rule_id for f in verdict.faults}
    assert "visual.clipped_text" in rule_ids
    assert "visual.slide_deck_look" in rule_ids
    assert "visual.repeating_layout" in rule_ids
    assert "visual.thin_or_empty_table" in rule_ids


def test_final_production_judge_positive_and_negative():
    judge = FinalProductionJudge()

    good = judge.evaluate(
        keyframes=[{"scene_id": "scene_01", "t_s": 4.0, "static_hold_s": 3.5}],
        sfx_events=[
            {"scene_id": "scene_01", "cue_id": "tick"},
            {"scene_id": "scene_02", "cue_id": "whoosh"},
        ],
        duration_s=60.0,
        av_sync_events=[{"scene_id": "scene_02", "label": "step_1", "drift_s": 0.1, "repeating_bubble": False}],
    )
    assert good.passed

    bad = judge.evaluate(
        keyframes=[{"scene_id": "scene_01", "t_s": 10.0, "static_hold_s": 7.2}],
        sfx_events=[
            {"scene_id": "scene_01", "cue_id": "tick"},
            {"scene_id": "scene_01", "cue_id": "tick"},
            {"scene_id": "scene_01", "cue_id": "tick"},
        ],
        duration_s=30.0,
        av_sync_events=[{"scene_id": "scene_04", "label": "step_bubble", "drift_s": 1.4, "repeating_bubble": True}],
    )
    assert not bad.passed
    rule_ids = {f.rule_id for f in bad.faults}
    assert "production.long_static_hold" in rule_ids
    assert "production.av_sync_drift" in rule_ids
    assert "production.sfx_monotony" in rule_ids
    assert "production.sfx_density_out_of_range" in rule_ids
