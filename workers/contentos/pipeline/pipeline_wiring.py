"""PR 6 pipeline wiring: orchestrates pre-TTS deletion critic, SFX policy,
deterministic script_rsi@2 gates, binary Script Judge, scene-scoped fault retry
with 3-tier failover escalation, and safe pre-/post-render judge hooks.

Designed as clean, self-contained adapters so the live preflight/render handler
can adopt PR 2 & PR 3 modules incrementally without breaking existing callers or
CLI flags (--force-restart, --once).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from contentos.quality.deletion_critic import (
    DEFAULT_BANNED_META_PHRASES,
    DeletionCriticReport,
    run_deletion_critic,
)
from contentos.quality.faults import (
    Fault,
    FaultCategory,
    FaultSeverity,
    RecoveryAction,
    format_fault_feedback_for_prompt,
)
from contentos.quality.judges_v2 import (
    FinalProductionJudge,
    JudgeVerdict,
    ScriptJudge,
    VisualStoryboardJudge,
    load_benchmarks,
)
from contentos.quality.sfx_policy import (
    SfxValidationResult,
    enforce_sfx_policy,
    validate_scene_sfx,
)
from contentos.router.router_failover import (
    DEFAULT_VIDEO_BUDGET_MAX_USD,
    FailoverExhaustedError,
    ModelTier,
    clear_rule_failure,
    record_rule_failure,
    run_with_failover,
)

GENERIC_TEMPLATES: frozenset[str] = frozenset({"KineticType", "KeyTerm", "Outro"})

# Callback signature for plugging in the real script_rsi@2 deterministic gate.
ScriptRsiGateFn = Callable[[Sequence[dict[str, Any]]], list[Fault]]

# Callback signature for LLM-backed scene patching inside run_with_failover.
ScenePatchFn = Callable[
    [list[dict[str, Any]], str, ModelTier, str],
    tuple[list[dict[str, Any]], Decimal] | list[dict[str, Any]],
]


@dataclass(frozen=True)
class RecoveryDecision:
    """Strict recovery routing decision derived from a typed Fault."""

    category: FaultCategory
    action: RecoveryAction
    scene_id: str | None
    rule_id: str
    reason: str


def route_recovery_action(fault: Fault) -> RecoveryDecision:
    """Enforce strict separation of recovery actions by fault category.

    - ``infra_render``  -> ``retry_clear_jobs`` (never waived as accepted score)
    - ``quality_score`` -> ``accept_score`` (or ``patch_scene`` if explicitly set)
    - ``script_rule``   -> ``patch_scene``
    """
    if fault.category is FaultCategory.INFRA_RENDER:
        if fault.recovery_action is not RecoveryAction.RETRY_CLEAR_JOBS:
            raise ValueError(
                f"infra_render fault {fault.rule_id!r} must use retry_clear_jobs, "
                f"got {fault.recovery_action.value!r}"
            )
        return RecoveryDecision(
            category=fault.category,
            action=RecoveryAction.RETRY_CLEAR_JOBS,
            scene_id=fault.scene_id,
            rule_id=fault.rule_id,
            reason="Infrastructure/render failure requires clearing stalled jobs and retrying.",
        )

    if fault.category is FaultCategory.QUALITY_SCORE:
        action = (
            fault.recovery_action
            if fault.recovery_action in {RecoveryAction.ACCEPT_SCORE, RecoveryAction.PATCH_SCENE}
            else RecoveryAction.ACCEPT_SCORE
        )
        return RecoveryDecision(
            category=fault.category,
            action=action,
            scene_id=fault.scene_id,
            rule_id=fault.rule_id,
            reason="Quality score variance may be explicitly accepted or patched.",
        )

    if fault.category is FaultCategory.SCRIPT_RULE:
        if fault.recovery_action is not RecoveryAction.PATCH_SCENE:
            raise ValueError(
                f"script_rule fault {fault.rule_id!r} must use patch_scene, "
                f"got {fault.recovery_action.value!r}"
            )
        return RecoveryDecision(
            category=fault.category,
            action=RecoveryAction.PATCH_SCENE,
            scene_id=fault.scene_id,
            rule_id=fault.rule_id,
            reason="Deterministic script rule violation requires targeted scene patching.",
        )

    return RecoveryDecision(
        category=fault.category,
        action=fault.recovery_action,
        scene_id=fault.scene_id,
        rule_id=fault.rule_id,
        reason=f"Routed via typed fault recovery policy for {fault.category.value}.",
    )


def default_script_rsi_v2_gate(scenes: Sequence[dict[str, Any]]) -> list[Fault]:
    """Fallback deterministic ``script_rsi@2`` gate for standalone/shadow runs.

    Checks non-empty narration, citation presence on technical chapters, and
    duplicate scene IDs. Callers with the repo's full ``script_rsi@2`` runner
    should pass it explicitly via ``script_rsi_gate=``.
    """
    faults: list[Fault] = []
    seen_ids: set[str] = set()
    for scene in scenes:
        scene_id = str(scene.get("scene_id") or "unknown")
        if scene_id in seen_ids:
            faults.append(
                Fault(
                    scene_id=scene_id,
                    rule_id="rsi.duplicate_scene_id",
                    category=FaultCategory.SCRIPT_RULE,
                    severity=FaultSeverity.BLOCKER,
                    evidence=f"Duplicate scene_id {scene_id!r} detected in script.",
                    fix_instruction="Assign a unique scene_id to every scene.",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )
        seen_ids.add(scene_id)

        narration = str(scene.get("narration") or "").strip()
        if not narration:
            faults.append(
                Fault(
                    scene_id=scene_id,
                    rule_id="rsi.empty_narration",
                    category=FaultCategory.SCRIPT_RULE,
                    severity=FaultSeverity.BLOCKER,
                    evidence=f"Scene {scene_id} has empty narration.",
                    fix_instruction="Provide source-backed narration or remove the empty scene.",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )

        composition = str(scene.get("composition") or "")
        is_tech = bool(
            scene.get(
                "is_technical_chapter",
                composition in {"DiagramBuild", "ComparisonTable", "ProcessSteps"},
            )
        )
        citations = list(scene.get("citations") or [])
        if is_tech and not citations:
            faults.append(
                Fault(
                    scene_id=scene_id,
                    rule_id="rsi.missing_tech_citation",
                    category=FaultCategory.SCRIPT_RULE,
                    severity=FaultSeverity.ERROR,
                    evidence=f"Technical scene {scene_id} ({composition}) has no citations.",
                    fix_instruction="Attach at least one primary authoritative citation.",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )
    return faults


@dataclass
class PreflightResult:
    """Aggregate result of the ordered pre-TTS pipeline pass."""

    passed: bool
    scenes: list[dict[str, Any]]
    deletion_report: DeletionCriticReport
    sfx_result: SfxValidationResult
    rsi_faults: list[Fault] = field(default_factory=list)
    script_verdict: JudgeVerdict | None = None
    all_faults: list[Fault] = field(default_factory=list)
    recovery_decisions: list[RecoveryDecision] = field(default_factory=list)
    prompt_feedback: str = ""
    attempts: int = 1
    total_cost_usd: Decimal = Decimal("0.00")
    escalated_tiers: list[str] = field(default_factory=list)


def _apply_deletion_patches(
    scenes: Sequence[dict[str, Any]],
    report: DeletionCriticReport,
) -> list[dict[str, Any]]:
    patched: list[dict[str, Any]] = []
    for scene in scenes:
        sid = str(scene.get("scene_id") or "unknown")
        patch = report.patches.get(sid)
        if patch is not None and patch.changed and patch.patched_narration.strip():
            patched.append({**scene, "narration": patch.patched_narration})
        else:
            patched.append(dict(scene))
    return patched


def run_pre_tts_preflight(
    scenes: Sequence[dict[str, Any]],
    *,
    benchmarks: dict[str, Any] | None = None,
    profile: str = "aviation_mega_engineering",
    banned_meta_phrases: Sequence[str] = DEFAULT_BANNED_META_PHRASES,
    script_rsi_gate: ScriptRsiGateFn | None = None,
    auto_apply_deletion_critic: bool = True,
    auto_enforce_sfx: bool = True,
    neighbor_radius: int = 1,
) -> PreflightResult:
    """Run one ordered pre-TTS pass:

    1. Deletion critic (``deletion_critic.py``)
    2. SFX policy (``sfx_policy.py``)
    3. Deterministic gates (``script_rsi@2``)
    4. Binary Script Judge (``judges_v2.py``)
    """
    working = [dict(s) for s in scenes]
    all_scene_ids = [str(s.get("scene_id") or "unknown") for s in working]

    # 1. Pre-TTS deletion critic
    deletion_report = run_deletion_critic(
        working,
        banned_meta_phrases=banned_meta_phrases,
        neighbor_radius=neighbor_radius,
    )
    if auto_apply_deletion_critic and deletion_report.deleted_count > 0:
        working = _apply_deletion_patches(working, deletion_report)

    # 2. SFX policy validation (and optional auto-normalization)
    sfx_result = validate_scene_sfx(working)
    if auto_enforce_sfx and not sfx_result.passed:
        working = enforce_sfx_policy(working)
        sfx_result = validate_scene_sfx(working)

    # 3. Deterministic script_rsi@2 gates
    rsi_fn = script_rsi_gate or default_script_rsi_v2_gate
    rsi_faults = list(rsi_fn(working))

    # 4. Binary Script Judge
    bm = benchmarks or load_benchmarks()
    script_judge = ScriptJudge(benchmarks=bm, profile=profile)
    script_verdict = script_judge.evaluate(working)

    combined_faults: list[Fault] = [
        *sfx_result.faults,
        *rsi_faults,
        *script_verdict.faults,
    ]
    if not auto_apply_deletion_critic:
        combined_faults = [*deletion_report.faults, *combined_faults]

    decisions = [route_recovery_action(f) for f in combined_faults]
    prompt_feedback = format_fault_feedback_for_prompt(
        combined_faults,
        scene_window=all_scene_ids,
        neighbor_radius=neighbor_radius,
    )
    blocking = [
        f for f in combined_faults
        if f.severity in (FaultSeverity.BLOCKER, FaultSeverity.ERROR)
    ]

    return PreflightResult(
        passed=len(blocking) == 0,
        scenes=working,
        deletion_report=deletion_report,
        sfx_result=sfx_result,
        rsi_faults=rsi_faults,
        script_verdict=script_verdict,
        all_faults=combined_faults,
        recovery_decisions=decisions,
        prompt_feedback=prompt_feedback,
    )


def run_preflight_with_retry(
    scenes: Sequence[dict[str, Any]],
    *,
    patch_scene_fn: ScenePatchFn | None = None,
    max_attempts: int = 3,
    benchmarks: dict[str, Any] | None = None,
    profile: str = "aviation_mega_engineering",
    script_rsi_gate: ScriptRsiGateFn | None = None,
    budget_ceiling_usd: Decimal = DEFAULT_VIDEO_BUDGET_MAX_USD,
    neighbor_radius: int = 1,
    auto_apply_deletion_critic: bool = True,
    auto_enforce_sfx: bool = True,
) -> PreflightResult:
    """Execute the pre-TTS preflight with a scene-scoped Fault retry loop.

    Uses ``router_failover.run_with_failover`` to escalate across the 3-tier
    ladder whenever the same ``(scene_id, rule_id)`` fails repeatedly.
    ``infra_render`` faults are never patched or waived—they halt immediately
    with ``retry_clear_jobs`` routing.
    """
    working = [dict(s) for s in scenes]
    consecutive_failures: dict[tuple[str, str], int] = {}
    spent_usd = Decimal("0.00")
    escalated_tiers: list[str] = []
    last_result: PreflightResult | None = None

    for attempt in range(1, max(1, max_attempts) + 1):
        result = run_pre_tts_preflight(
            working,
            benchmarks=benchmarks,
            profile=profile,
            script_rsi_gate=script_rsi_gate,
            auto_apply_deletion_critic=auto_apply_deletion_critic,
            auto_enforce_sfx=auto_enforce_sfx,
            neighbor_radius=neighbor_radius,
        )
        result.attempts = attempt
        result.total_cost_usd = spent_usd
        result.escalated_tiers = list(escalated_tiers)
        last_result = result

        if result.passed:
            for (sid, rid) in list(consecutive_failures.keys()):
                clear_rule_failure(consecutive_failures, scene_id=sid, rule_id=rid)
            return result

        # Separate non-patchable faults immediately (strict recovery separation).
        patchable = [
            f
            for f in result.all_faults
            if route_recovery_action(f).action is RecoveryAction.PATCH_SCENE
        ]
        if not patchable or patch_scene_fn is None or attempt >= max_attempts:
            return result

        primary = patchable[0]
        target_scene = primary.scene_id or "GLOBAL"
        record_rule_failure(
            consecutive_failures,
            scene_id=target_scene,
            rule_id=primary.rule_id,
        )

        try:
            failover = run_with_failover(
                lambda tier, model: patch_scene_fn(
                    working, result.prompt_feedback, tier, model
                ),
                scene_id=target_scene,
                rule_id=primary.rule_id,
                consecutive_rule_failures=consecutive_failures,
                starting_tier=ModelTier.DRAFT,
                budget_ceiling_usd=budget_ceiling_usd,
                spent_usd=spent_usd,
            )
            working = [dict(s) for s in failover.output]
            spent_usd += failover.total_cost_usd
            escalated_tiers.append(f"{failover.tier_used.value}/{failover.model_used}")
        except FailoverExhaustedError as exc:
            result.all_faults.append(exc.fault)
            result.recovery_decisions.append(route_recovery_action(exc.fault))
            result.passed = False
            result.total_cost_usd = spent_usd
            result.escalated_tiers = list(escalated_tiers)
            return result

    assert last_result is not None
    return last_result


def run_pre_render_visual_hook(
    storyboard: Sequence[dict[str, Any]],
    *,
    benchmarks: dict[str, Any] | None = None,
    profile: str = "aviation_mega_engineering",
) -> JudgeVerdict:
    """Safe pre-render Visual/Storyboard Judge hook.

    Returns a binary ``JudgeVerdict`` without raising on missing optional fields.
    """
    bm = benchmarks or load_benchmarks()
    judge = VisualStoryboardJudge(benchmarks=bm, profile=profile)
    return judge.evaluate(list(storyboard))


def run_post_render_production_hook(
    render_report: dict[str, Any],
    *,
    benchmarks: dict[str, Any] | None = None,
    profile: str = "aviation_mega_engineering",
) -> JudgeVerdict:
    """Safe post-render Final Production Judge hook.

    Evaluates rendered output metrics (loudness, silence, duration drift, etc.)
    and returns a typed ``JudgeVerdict``.
    """
    bm = benchmarks or load_benchmarks()
    judge = FinalProductionJudge(benchmarks=bm, profile=profile)
    return judge.evaluate(
        keyframes=list(render_report.get("keyframes") or ()),
        sfx_events=list(render_report.get("sfx_events") or ()),
        duration_s=float(render_report.get("duration_s") or 0.0),
        av_sync_events=list(render_report.get("av_sync_events") or ()),
    )


def _sfx_field_name(scene: dict[str, Any]) -> str:
    sfx = scene.get("sfx")
    if isinstance(sfx, str):
        return sfx.strip().lower() or "none"
    if isinstance(sfx, Sequence) and sfx:
        item = sfx[0]
        if isinstance(item, dict):
            return str(item.get("name") or "none").strip().lower() or "none"
        return str(item).strip().lower() or "none"
    return "none"


def cut_scenes_to_wiring(
    scenes: Sequence[dict[str, Any]],
    *,
    target_wpm: float = 160.0,
) -> list[dict[str, Any]]:
    """Map DB/manifest scene rows to PR6 wiring scene dicts."""
    wired: list[dict[str, Any]] = []
    for s in scenes:
        scene_no = int(s["scene_no"])
        narr = s.get("narration") or ""
        words = len(str(narr).split())
        dur = None
        if s.get("start_s") is not None and s.get("end_s") is not None:
            dur = float(s["end_s"]) - float(s["start_s"])
        elif words > 0:
            dur = max(3.0, words / target_wpm * 60.0)
        wired.append(
            {
                "scene_id": f"scene_{scene_no:02d}",
                "scene_no": scene_no,
                "composition": s.get("composition_id") or s.get("composition") or "",
                "narration": narr,
                "citations": list(s.get("citations") or []),
                "sfx": _sfx_field_name(s),
                "duration_s": dur or 10.0,
                "start_s": float(s.get("start_s") or 0.0),
                "is_technical_chapter": (s.get("composition_id") or "") in {
                    "DiagramBuild",
                    "ComparisonTable",
                    "ProcessSteps",
                },
            }
        )
    return wired


def wiring_scenes_to_manifest_updates(
    wired: Sequence[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Narration + sfx updates keyed by scene_no for writing back to ``scenes`` rows."""
    updates: dict[int, dict[str, Any]] = {}
    for s in wired:
        scene_no = int(s.get("scene_no") or 0)
        if not scene_no:
            continue
        sfx_name = _sfx_field_name(s)
        sfx_row = [{"name": sfx_name, "at_s": 0.0}] if sfx_name not in ("none", "silence", "") else []
        updates[scene_no] = {"narration": s.get("narration") or "", "sfx": sfx_row}
    return updates


def make_script_rsi_gate(
    *,
    target_wpm: float,
    thesis: str = "",
) -> ScriptRsiGateFn:
    """Bridge ``script_rsi.draft_faults`` strings into typed ``Fault`` objects."""
    from contentos.quality import script_rsi

    def _gate(scenes: Sequence[dict[str, Any]]) -> list[Fault]:
        rsi_scenes = []
        for s in scenes:
            scene_no = int(s.get("scene_no") or 0)
            if not scene_no and str(s.get("scene_id", "")).startswith("scene_"):
                try:
                    scene_no = int(str(s["scene_id"]).split("_", 1)[1])
                except ValueError:
                    scene_no = len(rsi_scenes) + 1
            rsi_scenes.append(
                {
                    "scene_no": scene_no or len(rsi_scenes) + 1,
                    "composition_id": s.get("composition") or s.get("composition_id") or "",
                    "narration": s.get("narration") or "",
                    "duration_s": float(s.get("duration_s") or 10.0),
                    "props": s.get("props") or {},
                    "citations": list(s.get("citations") or []),
                    "sfx": [{"name": _sfx_field_name(s), "at_s": 0.0}],
                }
            )
        faults: list[Fault] = []
        for msg in script_rsi.draft_faults(rsi_scenes, target_wpm=target_wpm, thesis=thesis):
            faults.append(
                Fault(
                    scene_id=str(rsi_scenes[0]["scene_no"]) if rsi_scenes else None,
                    rule_id="script_rsi.rule",
                    category=FaultCategory.SCRIPT_RULE,
                    severity=FaultSeverity.ERROR,
                    evidence=msg,
                    fix_instruction="Revise the scene to satisfy script_rsi@2 deterministic gates.",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )
        return faults

    return _gate


def pipeline_wiring_enabled() -> bool:
    import os

    return os.environ.get("CONTENTOS_PIPELINE_WIRING", "").strip().lower() in ("1", "true", "yes")
