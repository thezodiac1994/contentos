"""Pytest suite for ContentOS PR 3: deletion_critic, sfx_policy, and router_failover."""
from __future__ import annotations

from decimal import Decimal

import pytest

from contentos.llm.router_failover import (
    FailoverExhaustedError,
    ModelTier,
    record_rule_failure,
    run_with_failover,
    select_starting_tier,
)
from contentos.quality.deletion_critic import (
    apply_scene_patches,
    run_deletion_critic,
)
from contentos.quality.faults import FaultCategory, RecoveryAction
from contentos.quality.sfx_policy import (
    SfxCue,
    enforce_sfx_policy,
    is_somber_line,
    validate_scene_sfx,
)


def test_deletion_critic_leaves_good_scene_untouched_and_patches_bad_scene():
    scenes = [
        {
            "scene_id": "scene_01",
            "narration": "At 12000 RPM the containment ring absorbs 350000 joules without breaching the cowling.",
        },
        {
            "scene_id": "scene_02",
            "narration": (
                "Let's dive in to how the ring works. "
                "Titanium alloy walls stretch 4.2% to absorb blade impact energy. "
                "In summary, that is what we learned."
            ),
        },
    ]

    report = run_deletion_critic(scenes)
    assert not report.passed
    assert report.failing_scene_ids == ["scene_02"]
    assert not report.patches["scene_01"].changed
    assert report.patches["scene_02"].changed

    patched = apply_scene_patches(scenes, report)
    assert patched[0]["narration"] == scenes[0]["narration"]
    assert "Let's dive in" not in patched[1]["narration"]
    assert "In summary" not in patched[1]["narration"]
    assert "4.2%" in patched[1]["narration"]
    assert "scene_02" in report.prompt
    assert "script.banned_meta_framing" in report.prompt


def test_deletion_critic_removes_filler_sentence_with_no_substance():
    scenes = [
        {
            "scene_id": "scene_03",
            "narration": "It is truly amazing. The bolt shears at 48 kN before the frame yields.",
        }
    ]
    report = run_deletion_critic(scenes)
    assert report.deleted_count == 1
    assert report.kept_count == 1
    patched = apply_scene_patches(scenes, report)
    assert patched[0]["narration"] == "The bolt shears at 48 kN before the frame yields."


def test_sfx_policy_enum_consecutive_duplicate_and_somber_silence():
    assert is_somber_line("Two crew members lost their lives in the test.")
    assert not is_somber_line("The valve opens in 14 milliseconds.")

    bad_scenes = [
        {"scene_id": "scene_01", "sfx": "soft_whoosh", "narration": "A blade exits at 900 km/h."},
        {"scene_id": "scene_02", "sfx": "soft_whoosh", "narration": "The ring slows it in 12 ms."},
        {"scene_id": "scene_03", "sfx": "tick", "narration": "The crash killed three engineers."},
        {"scene_id": "scene_04", "sfx": "invalid_boom", "narration": "Pressure drops to 2 bar."},
    ]
    result = validate_scene_sfx(bad_scenes)
    assert not result.passed
    rule_ids = {f.rule_id for f in result.faults}
    assert "sfx.consecutive_duplicate_cue" in rule_ids
    assert "sfx.somber_requires_silence" in rule_ids
    assert "sfx.unknown_cue" in rule_ids

    enforced = enforce_sfx_policy(bad_scenes)
    assert enforced[0]["sfx"] == SfxCue.SOFT_WHOOSH.value
    assert enforced[1]["sfx"] == SfxCue.NONE.value
    assert enforced[2]["sfx"] == SfxCue.NONE.value
    assert enforced[3]["sfx"] == SfxCue.NONE.value


def test_router_failover_escalates_on_repeat_rule_failure():
    failures: dict[tuple[str, str], int] = {}
    assert select_starting_tier(scene_id="scene_04", rule_id="script.banned_meta_framing", consecutive_rule_failures=failures) == ModelTier.DRAFT

    record_rule_failure(failures, scene_id="scene_04", rule_id="script.banned_meta_framing")
    assert select_starting_tier(scene_id="scene_04", rule_id="script.banned_meta_framing", consecutive_rule_failures=failures) == ModelTier.PRIMARY

    record_rule_failure(failures, scene_id="scene_04", rule_id="script.banned_meta_framing")
    assert select_starting_tier(scene_id="scene_04", rule_id="script.banned_meta_framing", consecutive_rule_failures=failures) == ModelTier.ESCALATION

    seen: list[tuple[ModelTier, str]] = []

    def invoke(tier: ModelTier, model: str):
        seen.append((tier, model))
        return "patched scene text", Decimal("0.25")

    res = run_with_failover(
        invoke,
        scene_id="scene_04",
        rule_id="script.banned_meta_framing",
        consecutive_rule_failures=failures,
        budget_ceiling_usd=Decimal("10.00"),
    )
    assert res.tier_used == ModelTier.ESCALATION
    assert seen[0][0] == ModelTier.ESCALATION
    assert res.total_cost_usd == Decimal("0.25")
    assert ("scene_04", "script.banned_meta_framing") not in failures


def test_router_failover_raises_typed_fault_on_exhaustion_and_budget():
    def always_fail(tier: ModelTier, model: str):
        raise RuntimeError(f"{tier.value}/{model} down")

    with pytest.raises(FailoverExhaustedError) as exc_info:
        run_with_failover(
            always_fail,
            scene_id="scene_05",
            rule_id="script.tech_chapter_numeric_anchors",
            models_by_tier={
                ModelTier.DRAFT: ("draft-m",),
                ModelTier.PRIMARY: ("primary-m",),
                ModelTier.ESCALATION: ("esc-m",),
            },
        )
    fault = exc_info.value.fault
    assert fault.category == FaultCategory.INFRA_RENDER
    assert fault.recovery_action == RecoveryAction.RETRY_CLEAR_JOBS
    assert len(exc_info.value.attempts) == 3

    with pytest.raises(FailoverExhaustedError) as cap_exc:
        run_with_failover(
            lambda t, m: ("ok", Decimal("0.10")),
            scene_id="scene_05",
            rule_id="script.tech_chapter_numeric_anchors",
            budget_ceiling_usd=Decimal("10.00"),
            spent_usd=Decimal("10.00"),
        )
    assert cap_exc.value.fault.category == FaultCategory.DAY_CAP
    assert cap_exc.value.fault.recovery_action == RecoveryAction.APPROVE_CAP
