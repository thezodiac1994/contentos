"""Typed fault models, strict recovery separation, and scene-scoped prompt feedback."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FaultCategory(str, Enum):
    INFRA_RENDER = "infra_render"
    QUALITY_SCORE = "quality_score"
    DAY_CAP = "day_cap"
    UPLOAD_DEFERRAL = "upload_deferral"
    SCRIPT_RULE = "script_rule"
    VISUAL_SYNC = "visual_sync"
    PRODUCTION_QC = "production_qc"


class RecoveryAction(str, Enum):
    RETRY_CLEAR_JOBS = "retry_clear_jobs"
    PATCH_SCENE = "patch_scene"
    ACCEPT_SCORE = "accept_score"
    APPROVE_CAP = "approve_cap"
    DEFER_UPLOAD = "defer_upload"


class FaultSeverity(str, Enum):
    BLOCKER = "blocker"
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


# Strict separation of concerns: infrastructure failures must never be waived as
# accepted quality scores, and spend/upload controls stay isolated from scene patches.
ALLOWED_RECOVERY_BY_CATEGORY: dict[FaultCategory, frozenset[RecoveryAction]] = {
    FaultCategory.INFRA_RENDER: frozenset({RecoveryAction.RETRY_CLEAR_JOBS}),
    FaultCategory.QUALITY_SCORE: frozenset({RecoveryAction.ACCEPT_SCORE, RecoveryAction.PATCH_SCENE}),
    FaultCategory.DAY_CAP: frozenset({RecoveryAction.APPROVE_CAP}),
    FaultCategory.UPLOAD_DEFERRAL: frozenset({RecoveryAction.DEFER_UPLOAD}),
    FaultCategory.SCRIPT_RULE: frozenset({RecoveryAction.PATCH_SCENE}),
    FaultCategory.VISUAL_SYNC: frozenset({RecoveryAction.PATCH_SCENE, RecoveryAction.RETRY_CLEAR_JOBS}),
    FaultCategory.PRODUCTION_QC: frozenset({RecoveryAction.PATCH_SCENE, RecoveryAction.RETRY_CLEAR_JOBS}),
}

DEFAULT_RECOVERY_BY_CATEGORY: dict[FaultCategory, RecoveryAction] = {
    FaultCategory.INFRA_RENDER: RecoveryAction.RETRY_CLEAR_JOBS,
    FaultCategory.QUALITY_SCORE: RecoveryAction.PATCH_SCENE,
    FaultCategory.DAY_CAP: RecoveryAction.APPROVE_CAP,
    FaultCategory.UPLOAD_DEFERRAL: RecoveryAction.DEFER_UPLOAD,
    FaultCategory.SCRIPT_RULE: RecoveryAction.PATCH_SCENE,
    FaultCategory.VISUAL_SYNC: RecoveryAction.PATCH_SCENE,
    FaultCategory.PRODUCTION_QC: RecoveryAction.PATCH_SCENE,
}


class AttemptRecord(BaseModel):
    """History entry for a prior patch/retry attempt."""

    model_config = ConfigDict(extra="forbid")

    attempt: int = Field(ge=1)
    action: RecoveryAction
    outcome: str
    note: str = ""


class Fault(BaseModel):
    """Structured fault emitted by ContentOS v2 quality judges and pipeline stages."""

    model_config = ConfigDict(extra="forbid")

    scene_id: str | None = Field(
        default=None,
        description="Target scene identifier (e.g. 'scene_04'), or None for global/pipeline faults.",
    )
    rule_id: str = Field(min_length=1)
    category: FaultCategory
    severity: FaultSeverity = FaultSeverity.ERROR
    evidence: str = Field(min_length=1)
    fix_instruction: str = Field(min_length=1)
    recovery_action: RecoveryAction
    stderr_snippet: str | None = None
    attempt_history: list[AttemptRecord | dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_recovery_separation(self) -> Fault:
        allowed = ALLOWED_RECOVERY_BY_CATEGORY[self.category]
        if self.recovery_action not in allowed:
            allowed_names = ", ".join(sorted(a.value for a in allowed))
            raise ValueError(
                f"Invalid recovery_action {self.recovery_action.value!r} for category "
                f"{self.category.value!r}; allowed: [{allowed_names}]"
            )
        return self


def default_recovery_for(category: FaultCategory) -> RecoveryAction:
    return DEFAULT_RECOVERY_BY_CATEGORY[category]


def expand_scene_window(
    failing_scene_ids: Iterable[str],
    all_scene_ids: Sequence[str],
    neighbor_radius: int = 1,
) -> list[str]:
    """Return failing scenes plus +/- `neighbor_radius` adjacent scenes, in timeline order."""
    if not all_scene_ids:
        return sorted({sid for sid in failing_scene_ids if sid})
    index_by_id = {sid: idx for idx, sid in enumerate(all_scene_ids)}
    selected: set[int] = set()
    for sid in failing_scene_ids:
        idx = index_by_id.get(sid)
        if idx is None:
            continue
        start = max(0, idx - neighbor_radius)
        end = min(len(all_scene_ids) - 1, idx + neighbor_radius)
        selected.update(range(start, end + 1))
    return [all_scene_ids[i] for i in sorted(selected)]


def format_fault_feedback_for_prompt(
    faults: Sequence[Fault],
    scene_window: Sequence[str] | None = None,
    *,
    neighbor_radius: int = 1,
) -> str:
    """Format targeted, scene-scoped fault feedback for agent patch prompts.

    When `scene_window` is provided (ordered list of all scene IDs in the script/storyboard),
    the output instructs the agent to patch only the failing scenes plus `neighbor_radius`
    neighbors before/after (default 1), preventing blind full-script regeneration.
    """
    if not faults:
        return "No faults detected. Do not modify any scenes."

    failing_ids = [f.scene_id for f in faults if f.scene_id]
    scoped_ids: list[str] = []
    if scene_window is not None and failing_ids:
        scoped_ids = expand_scene_window(failing_ids, scene_window, neighbor_radius=neighbor_radius)
    elif failing_ids:
        scoped_ids = list(dict.fromkeys(failing_ids))

    lines: list[str] = ["TARGETED PATCH FEEDBACK"]
    if scoped_ids:
        lines.append(
            f"Patch scope (edit ONLY these scenes; preserve all others verbatim): {', '.join(scoped_ids)}"
        )
    else:
        lines.append("Patch scope: global / non-scene faults only.")

    lines.append("")
    for idx, fault in enumerate(faults, start=1):
        target = fault.scene_id or "GLOBAL"
        lines.append(
            f"{idx}. [{fault.severity.value.upper()}] {target} | "
            f"{fault.rule_id} ({fault.category.value}) -> action={fault.recovery_action.value}"
        )
        lines.append(f"   Evidence: {fault.evidence}")
        lines.append(f"   Fix: {fault.fix_instruction}")
        if fault.stderr_snippet:
            snippet = fault.stderr_snippet.strip().replace("\n", " ")[:240]
            lines.append(f"   Stderr: {snippet}")
        if fault.attempt_history:
            lines.append(f"   Prior attempts: {len(fault.attempt_history)}")

    return "\n".join(lines)
