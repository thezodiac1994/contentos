"""Pre-TTS deletion-only script critic pass for ContentOS.

Removes sentences that add no new fact, number, mechanism, or consequence,
blocks meta-framing and trailing self-summaries, and emits scene-scoped
patch prompts via ``format_fault_feedback_for_prompt`` so passing scenes
remain untouched.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from contentos.quality.faults import (
    Fault,
    FaultCategory,
    FaultSeverity,
    RecoveryAction,
    format_fault_feedback_for_prompt,
)

# Default banned meta-framing phrases aligned with benchmarks.json
DEFAULT_BANNED_META_PHRASES: tuple[str, ...] = (
    "in this video",
    "let's dive in",
    "lets dive in",
    "without further ado",
    "smash that like button",
    "don't forget to subscribe",
    "you won't believe",
    "before we get started",
    "stay tuned until the end",
    "as we just saw",
    "to summarize what we covered",
)

_TRAILING_SELF_SUMMARY_RE = re.compile(
    r"\b(?:to sum up|in summary|in conclusion|to recap|as we(?:'ve| have) seen|"
    r"that's what we learned|all in all|wrapping up this section|"
    r"that wraps up|to put it simply|in short)\b",
    re.I,
)

_NUMBER_OR_UNIT_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?(?:\s*(?:%|s|sec|ms|m|km|ft|in|kg|lb|t|N|kN|MN|MW|kW|"
    r"Pa|kPa|MPa|bar|psi|rpm|kts|mph|km/h|deg|°|x|J|kJ|MJ))?\b",
    re.I,
)

# Verbs/connectors signaling a physical mechanism, engineering constraint, or consequence.
_MECHANISM_OR_CONSEQUENCE_RE = re.compile(
    r"\b(?:because|therefore|causes?|triggers?|prevents?|absorbs?|fails?|breaks?|"
    r"shears?|fractures?|buckles?|melts?|seals?|redirects?|contains?|dissipates?|"
    r"reduces?|increases?|forces?|locks?|trips?|drops?|spikes?|collapses?|"
    r"exceeds?|limits?|requires?|balances?|trades?|costs?|loses?|saves?|"
    r"unless|until|instead|otherwise|consequently|meaning|so that)\b",
    re.I,
)

_EMPTY_FILLER_SENTENCE_RE = re.compile(
    r"^(?:and|but|so|well|now|here's the thing|the thing is|interestingly|"
    r"amazingly|incredibly|surprisingly|believe it or not|importantly|"
    r"it turns out|let's look at|moving on|next up|keep in mind|remember)\b",
    re.I,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

DELETION_CRITIC_PROMPT_TEMPLATE = """You are a strict deletion-only script editor for ContentOS.
Your ONLY permitted operation is DELETION. You may NOT add facts, rewrite hooks, soften claims, or pad transitions.

Rules:
1. Delete any sentence that adds no new fact, number, physical mechanism, or concrete consequence.
2. Delete all meta-framing (e.g., "in this video", "let's dive in", "as we just saw").
3. Delete trailing self-summaries (e.g., "in summary", "to recap", "all in all").
4. Leave passing scenes completely untouched.

Return JSON with:
- "scene_patches": list of {{"scene_id": str, "kept_sentences": list[str], "deleted_sentences": list[{{"text": str, "reason": str}}]}}

Target scene window and prior faults:
{fault_feedback}

Candidate scenes:
{scenes_block}
"""


@dataclass(frozen=True)
class DeletedSentence:
    """Single sentence removed by the deterministic deletion critic."""

    scene_id: str
    text: str
    reason: str
    rule_id: str


@dataclass
class ScenePatch:
    """Scene-scoped patch keeping only substantive sentences."""

    scene_id: str
    original_narration: str
    patched_narration: str
    deleted: list[DeletedSentence] = field(default_factory=list)
    faults: list[Fault] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.deleted)


@dataclass
class DeletionCriticReport:
    """Aggregate output of a pre-TTS deletion-only critic pass."""

    patches: dict[str, ScenePatch] = field(default_factory=dict)
    faults: list[Fault] = field(default_factory=list)
    deleted_count: int = 0
    kept_count: int = 0
    prompt: str = ""

    @property
    def passed(self) -> bool:
        return len(self.faults) == 0

    @property
    def failing_scene_ids(self) -> list[str]:
        return sorted({p.scene_id for p in self.patches.values() if p.changed})


def split_sentences(text: str) -> list[str]:
    """Split narration text into non-empty stripped sentences."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(cleaned) if s.strip()]


def _has_new_substance(sentence: str) -> bool:
    """Return True if a sentence carries a number, mechanism/consequence, or named entity."""
    if _NUMBER_OR_UNIT_RE.search(sentence):
        return True
    if _MECHANISM_OR_CONSEQUENCE_RE.search(sentence):
        return True
    words = sentence.split()
    # Proper noun / acronym anchored beyond the first word (e.g., FAA, Kevlar, Boeing, NTSB)
    for w in words[1:]:
        bare = re.sub(r"[^A-Za-z0-9]", "", w)
        if not bare:
            continue
        if bare.isupper() and len(bare) >= 2:
            return True
        if bare[0].isupper() and bare != "I":
            return True
    return False


def _evaluate_sentence(
    sentence: str,
    *,
    is_trailing: bool,
    banned_phrases: Sequence[str],
) -> tuple[str | None, str | None]:
    """Return ``(rule_id, reason)`` if the sentence must be deleted, else ``(None, None)``."""
    lower = sentence.lower().replace("\u2019", "'")

    for phrase in banned_phrases:
        if phrase in lower:
            return (
                "script.banned_meta_framing",
                f'Matches banned meta-framing phrase "{phrase}".',
            )

    if _TRAILING_SELF_SUMMARY_RE.search(sentence) and (is_trailing or len(sentence.split()) <= 20):
        return (
            "script.no_trailing_self_summary",
            "Trailing self-summary adds no new fact, number, mechanism, or consequence.",
        )

    if not _has_new_substance(sentence):
        if _EMPTY_FILLER_SENTENCE_RE.search(sentence) or len(sentence.split()) <= 12:
            return (
                "script.deletion_no_new_substance",
                "Sentence adds no new fact, number, mechanism, or consequence.",
            )

    return None, None


def build_deletion_critic_prompt(
    scenes: Sequence[dict[str, Any]],
    faults: Sequence[Fault],
    *,
    neighbor_radius: int = 1,
) -> str:
    """Render the deletion-only critic prompt scoped to failing scenes + neighbors."""
    all_scene_ids = [str(s.get("scene_id") or "") for s in scenes if s.get("scene_id")]
    fault_feedback = (
        format_fault_feedback_for_prompt(
            faults,
            scene_window=all_scene_ids,
            neighbor_radius=neighbor_radius,
        )
        if faults
        else "No prior faults; run baseline deletion-only audit across listed scenes."
    )
    scenes_lines = [
        f"[{s.get('scene_id', 'unknown')}] {str(s.get('narration') or '').strip()}"
        for s in scenes
    ]
    return DELETION_CRITIC_PROMPT_TEMPLATE.format(
        fault_feedback=fault_feedback,
        scenes_block="\n".join(scenes_lines),
    )


def run_deletion_critic(
    scenes: Sequence[dict[str, Any]],
    *,
    banned_meta_phrases: Sequence[str] = DEFAULT_BANNED_META_PHRASES,
    prior_faults: Sequence[Fault] = (),
    neighbor_radius: int = 1,
) -> DeletionCriticReport:
    """Run the deterministic pre-TTS deletion-only post-filter over ``scenes``.

    Good scenes are left untouched. Failing scenes receive typed ``Fault``
    objects with ``RecoveryAction.PATCH_SCENE`` and a scene-scoped prompt via
    ``format_fault_feedback_for_prompt``.
    """
    normalized_banned = tuple(p.lower().strip() for p in banned_meta_phrases if p.strip())
    patches: dict[str, ScenePatch] = {}
    all_faults: list[Fault] = []
    deleted_count = 0
    kept_count = 0

    for scene in scenes:
        scene_id = str(scene.get("scene_id") or "unknown")
        narration = str(scene.get("narration") or "")
        sentences = split_sentences(narration)
        kept: list[str] = []
        deleted: list[DeletedSentence] = []
        scene_faults: list[Fault] = []

        for idx, sent in enumerate(sentences):
            is_trailing = idx == len(sentences) - 1
            rule_id, reason = _evaluate_sentence(
                sent,
                is_trailing=is_trailing,
                banned_phrases=normalized_banned,
            )
            if rule_id is not None and reason is not None:
                deleted.append(
                    DeletedSentence(
                        scene_id=scene_id,
                        text=sent,
                        reason=reason,
                        rule_id=rule_id,
                    )
                )
                severity = (
                    FaultSeverity.ERROR
                    if rule_id in {"script.banned_meta_framing", "script.no_trailing_self_summary"}
                    else FaultSeverity.WARNING
                )
                scene_faults.append(
                    Fault(
                        scene_id=scene_id,
                        rule_id=rule_id,
                        category=FaultCategory.SCRIPT_RULE,
                        severity=severity,
                        evidence=f'Quoted sentence: "{sent}"',
                        fix_instruction=f"Delete this sentence without rewriting surrounding facts. ({reason})",
                        recovery_action=RecoveryAction.PATCH_SCENE,
                    )
                )
            else:
                kept.append(sent)

        deleted_count += len(deleted)
        kept_count += len(kept)
        patched_text = " ".join(kept)
        patches[scene_id] = ScenePatch(
            scene_id=scene_id,
            original_narration=narration,
            patched_narration=patched_text,
            deleted=deleted,
            faults=scene_faults,
        )
        all_faults.extend(scene_faults)

    combined_faults = list(prior_faults) + all_faults
    prompt = build_deletion_critic_prompt(
        scenes,
        combined_faults,
        neighbor_radius=neighbor_radius,
    )
    return DeletionCriticReport(
        patches=patches,
        faults=all_faults,
        deleted_count=deleted_count,
        kept_count=kept_count,
        prompt=prompt,
    )


def apply_scene_patches(
    scenes: Sequence[dict[str, Any]],
    report: DeletionCriticReport,
) -> list[dict[str, Any]]:
    """Return a new list of scenes with only failing scenes patched."""
    updated: list[dict[str, Any]] = []
    for scene in scenes:
        scene_id = str(scene.get("scene_id") or "unknown")
        patch = report.patches.get(scene_id)
        if patch and patch.changed:
            updated.append({**scene, "narration": patch.patched_narration})
        else:
            updated.append(dict(scene))
    return updated
