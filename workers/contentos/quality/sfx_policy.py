"""Expanded SFX cue enum and scene-cue validator for ContentOS.

Enforces:
- Allowed SFX palette: ``tick``, ``click``, ``rise``, ``sub_pulse``,
  ``ambient_duck``, ``soft_whoosh``, ``none``.
- Bans identical consecutive scene-start cues (no back-to-back repeats).
- Defaults/enforces silence (``"none"``) on somber or fatality lines.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from contentos.quality.faults import (
    Fault,
    FaultCategory,
    FaultSeverity,
    RecoveryAction,
)


class SfxCue(str, Enum):
    """Approved SFX cues for ContentOS scene transitions and emphasis."""

    TICK = "tick"
    CLICK = "click"
    RISE = "rise"
    SUB_PULSE = "sub_pulse"
    AMBIENT_DUCK = "ambient_duck"
    SOFT_WHOOSH = "soft_whoosh"
    NONE = "none"


SOMBER_OR_FATALITY_RE = re.compile(
    r"\b(?:fatal|fatality|fatalities|died|death|deaths|killed|casualties|casualty|"
    r"victims?|survivors?\s+none|no\s+survivors?|lost\s+their\s+lives|"
    r"tragedy|tragic|memorial|tribute|mourn|bereaved|crash\s+killed|"
    r"perished|deceased|funeral|grief)\b",
    re.I,
)


def is_somber_line(text: str) -> bool:
    """Return True if narration/line contains somber or fatality language."""
    return bool(SOMBER_OR_FATALITY_RE.search(text or ""))


def normalize_sfx_cue(raw: str | SfxCue | None, *, narration: str = "") -> SfxCue:
    """Normalize a raw SFX cue string; default to ``SfxCue.NONE`` on somber lines or empty values."""
    if is_somber_line(narration):
        return SfxCue.NONE
    if raw is None:
        return SfxCue.NONE
    if isinstance(raw, SfxCue):
        return raw
    key = str(raw).strip().lower()
    if not key:
        return SfxCue.NONE
    return SfxCue(key)


@dataclass
class SfxValidationResult:
    """Validation result for a sequence of scene SFX cues."""

    passed: bool
    faults: list[Fault] = field(default_factory=list)
    normalized_cues: dict[str, SfxCue] = field(default_factory=dict)


def validate_scene_sfx(scenes: Sequence[dict[str, Any]]) -> SfxValidationResult:
    """Validate scene-start SFX cues across an ordered scene list.

    Checks:
    1. Every cue is a member of ``SfxCue`` (unknown cues emit ``sfx.unknown_cue``).
    2. Somber/fatality lines must use ``"none"`` (otherwise ``sfx.somber_requires_silence``).
    3. Identical consecutive non-``"none"`` scene-start cues are banned
       (emits ``sfx.consecutive_duplicate_cue``).
    """
    faults: list[Fault] = []
    normalized: dict[str, SfxCue] = {}
    prev_cue: SfxCue | None = None
    prev_scene_id: str | None = None

    for scene in scenes:
        scene_id = str(scene.get("scene_id") or "unknown")
        narration = str(scene.get("narration") or "")
        raw_cue = scene.get("sfx")
        somber = is_somber_line(narration)

        # 1. Enum membership check
        try:
            cue = SfxCue.NONE if raw_cue is None or str(raw_cue).strip() == "" else SfxCue(str(raw_cue).strip().lower())
        except ValueError:
            allowed = ", ".join(c.value for c in SfxCue)
            faults.append(
                Fault(
                    scene_id=scene_id,
                    rule_id="sfx.unknown_cue",
                    category=FaultCategory.PRODUCTION_QC,
                    severity=FaultSeverity.ERROR,
                    evidence=f"Unknown SFX cue {raw_cue!r} on {scene_id}.",
                    fix_instruction=f"Replace with one of: [{allowed}].",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )
            normalized[scene_id] = SfxCue.NONE
            prev_cue = SfxCue.NONE
            prev_scene_id = scene_id
            continue

        # 2. Somber/fatality silence rule
        if somber and cue is not SfxCue.NONE:
            faults.append(
                Fault(
                    scene_id=scene_id,
                    rule_id="sfx.somber_requires_silence",
                    category=FaultCategory.PRODUCTION_QC,
                    severity=FaultSeverity.BLOCKER,
                    evidence=f'Cue "{cue.value}" used on somber/fatality narration: "{narration[:140]}"',
                    fix_instruction='Set "sfx" to "none" on somber or fatality lines.',
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )
            normalized[scene_id] = SfxCue.NONE
            prev_cue = SfxCue.NONE
            prev_scene_id = scene_id
            continue

        # 3. Ban identical consecutive non-silence scene-start cues
        if cue is not SfxCue.NONE and prev_cue == cue:
            faults.append(
                Fault(
                    scene_id=scene_id,
                    rule_id="sfx.consecutive_duplicate_cue",
                    category=FaultCategory.PRODUCTION_QC,
                    severity=FaultSeverity.ERROR,
                    evidence=f'Scene-start cue "{cue.value}" repeats immediately after {prev_scene_id}.',
                    fix_instruction='Vary the scene-start cue or set it to "none" so consecutive scenes do not repeat.',
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )

        normalized[scene_id] = cue
        prev_cue = cue
        prev_scene_id = scene_id

    return SfxValidationResult(
        passed=len(faults) == 0,
        faults=faults,
        normalized_cues=normalized,
    )


def enforce_sfx_policy(scenes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a copy of ``scenes`` with somber lines silenced and duplicate consecutive cues cleared to ``"none"``."""
    out: list[dict[str, Any]] = []
    prev_cue: SfxCue | None = None

    for scene in scenes:
        narration = str(scene.get("narration") or "")
        try:
            cue = normalize_sfx_cue(scene.get("sfx"), narration=narration)
        except ValueError:
            cue = SfxCue.NONE

        if cue is not SfxCue.NONE and cue == prev_cue:
            cue = SfxCue.NONE

        out.append({**scene, "sfx": cue.value})
        prev_cue = cue

    return out
