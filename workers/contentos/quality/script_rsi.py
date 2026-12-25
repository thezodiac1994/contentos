"""Deterministic script gates and post-render scorecard for the DesignMargins RSI loop."""
from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from contentos.quality import visual

RULE_VERSION = "script_rsi@2"

SHORT_COMPOSITIONS = frozenset({"ColdOpen", "ChapterCard", "Outro"})
SHORT_MAX_S = 8.0
SCENE_MAX_S = 15.0
GENERIC_COMPOSITIONS = frozenset({"DiagramBuild", "ProcessSteps", "ComparisonTable"})
GENERIC_MAX_SHARE = 0.50
COMPARISON_MIN_ROWS = 3
COMPARISON_MAX_S_PER_ROW = 6.0
SFX_AT_START_S = 0.5
WHOOSH_AT_START_S = SFX_AT_START_S  # alias kept for backwards compatibility
SILENT_SFX_NAMES = frozenset({"", "none", "silence"})

META_PHRASES: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"the title is the claim this video tests",
        r"title is the claim",
        r"this video tests",
        r"the map is only the path",
        r"in this video\b",
        r"we will (?:now )?(?:look|see|explore)",
    )
)

SUMMARY_OPENERS = re.compile(
    r"^(?:so |in short\b|to summarize\b|that means\b|in other words\b|put simply\b|ultimately\b|the takeaway\b)",
    re.IGNORECASE,
)

DATE_OR_YEAR_RE = re.compile(
    r"\b(?:1[0-9]{3}|20[0-9]{2}|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2})\b",
    re.IGNORECASE,
)

NUMERIC_OR_UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:%|mm|cm|m|km|in|ft|mi|g|kg|lb|lbs|n|kn|w|kw|mw|db|rpm|s|ms|min|hr|hrs|c|f|k|psi|bar|pa|mpa|kt|kts|knots|mach)?\b",
    re.IGNORECASE,
)


def scene_duration_s(narration: str, target_wpm: float) -> float:
    words = len(narration.split())
    return max(3.0, words / target_wpm * 60)


def _effective_duration_s(scene: dict[str, Any], target_wpm: float) -> float:
    explicit = scene.get("duration_s")
    if isinstance(explicit, (int, float)) and explicit > 0:
        return float(explicit)
    return scene_duration_s(scene.get("narration") or "", target_wpm)


def _rows(props: dict[str, Any]) -> list[Any]:
    return props.get("rows") or []


def _has_sub_beat_change(scene: dict[str, Any]) -> bool:
    props = scene.get("props") or {}
    if scene.get("has_state_change") or props.get("has_state_change"):
        return True
    for container in (scene.get("sub_beats"), props.get("sub_beats"), props.get("beats"), props.get("states")):
        if isinstance(container, Sequence) and not isinstance(container, (str, bytes)) and len(container) >= 2:
            return True
    return False


def _timeline_labels(props: dict[str, Any]) -> list[str]:
    items = props.get("events") or props.get("items") or props.get("milestones") or props.get("rows") or []
    labels: list[str] = []
    for item in items:
        if isinstance(item, dict):
            parts = [
                str(item.get(k) or "")
                for k in ("label", "date", "year", "title", "period")
            ]
            labels.append(" ".join(p for p in parts if p).strip())
        elif item is not None:
            labels.append(str(item))
    return labels


def _has_technical_citation(scene: dict[str, Any]) -> bool:
    props = scene.get("props") or {}
    citations = scene.get("citations") or props.get("citations") or []
    if isinstance(citations, Sequence) and not isinstance(citations, (str, bytes)) and len(citations) > 0:
        return True
    if props.get("source") or props.get("source_url") or scene.get("source"):
        return True
    return False


def _scene_start_sfx(scene: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for e in scene.get("sfx") or []:
        name = str(e.get("name") or "").strip().lower()
        if name in SILENT_SFX_NAMES:
            continue
        if float(e.get("at_s", 0)) <= SFX_AT_START_S:
            names.append(name)
    return names


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def _has_trailing_self_summary(narration: str) -> str | None:
    parts = _sentences(narration)
    if not parts:
        return None
    tail = parts[-1]
    if SUMMARY_OPENERS.match(tail):
        return tail
    return None


def draft_faults(
    scenes: Sequence[dict[str, Any]],
    *,
    target_wpm: float,
    thesis: str = "",
) -> list[str]:
    """Code-checkable faults before TTS and judges run. Each string is one broken rule."""
    faults: list[str] = []
    generic_s = 0.0
    total_s = 0.0
    prev_comp: str | None = None
    prev_start_sfx: set[str] = set()

    for s in scenes:
        scene_no = s["scene_no"]
        comp = s["composition_id"]
        props = s.get("props") or {}
        narr = s.get("narration") or ""
        dur = _effective_duration_s(s, target_wpm)
        total_s += dur
        if comp in GENERIC_COMPOSITIONS:
            generic_s += dur

        # 1. Duration caps
        if comp in SHORT_COMPOSITIONS and dur > SHORT_MAX_S:
            faults.append(f"scene {scene_no} {comp}: duration {dur:.1f}s exceeds {SHORT_MAX_S}s cap")
        elif comp not in SHORT_COMPOSITIONS and dur > SCENE_MAX_S and not _has_sub_beat_change(s):
            faults.append(
                f"scene {scene_no} {comp}: duration {dur:.1f}s exceeds {SCENE_MAX_S}s without a sub-beat state change"
            )

        # 2. Prop density floors
        if comp == "ComparisonTable":
            row_count = len(_rows(props))
            if row_count < COMPARISON_MIN_ROWS:
                faults.append(
                    f"scene {scene_no} ComparisonTable: {row_count} rows; need at least {COMPARISON_MIN_ROWS}"
                )
            if row_count > 0 and dur / row_count > COMPARISON_MAX_S_PER_ROW:
                faults.append(
                    f"scene {scene_no} ComparisonTable: {dur / row_count:.1f}s/row exceeds "
                    f"{COMPARISON_MAX_S_PER_ROW:.1f}s/row cap"
                )

        if comp == "Timeline":
            labels = _timeline_labels(props)
            if not labels or not any(DATE_OR_YEAR_RE.search(lbl) for lbl in labels):
                faults.append(f"scene {scene_no} Timeline: requires at least one real year or date in labels")

        if comp == "DiagramBuild" and _has_technical_citation(s):
            diagram_text = " ".join(
                str(props.get(k) or "") for k in ("title", "headline", "subhead", "caption", "label", "labels", "callouts", "notes", "value")
            )
            if not NUMERIC_OR_UNIT_RE.search(diagram_text):
                faults.append(
                    f"scene {scene_no} DiagramBuild: cites a technical source but includes no numeric value or unit"
                )

        # 3. Visual variety
        if prev_comp and prev_comp == comp:
            faults.append(f"scene {scene_no}: back-to-back {comp}")
        prev_comp = comp

        # 4. Meta-framing & trailing self-summary
        for pat in META_PHRASES:
            if pat.search(narr):
                faults.append(f"scene {scene_no}: meta-framing ({pat.pattern})")
                break

        tail_summary = _has_trailing_self_summary(narr)
        if tail_summary:
            faults.append(f"scene {scene_no}: trailing self-summary ({tail_summary[:60]})")

        # 5. SFX discipline (consecutive identical scene-start SFX; silence/"none" allowed)
        curr_start_sfx = set(_scene_start_sfx(s))
        repeated_sfx = sorted(curr_start_sfx & prev_start_sfx)
        if repeated_sfx:
            faults.append(
                f"scene {scene_no}: consecutive scene-start SFX repeat ({', '.join(repeated_sfx)})"
            )
        prev_start_sfx = curr_start_sfx

    if total_s > 0 and generic_s / total_s > GENERIC_MAX_SHARE:
        faults.append(
            f"generic templates (DiagramBuild/ProcessSteps/ComparisonTable) are "
            f"{generic_s / total_s:.0%} of runtime; cap is {GENERIC_MAX_SHARE:.0%}"
        )

    if thesis:
        for pat in META_PHRASES:
            if pat.search(thesis):
                faults.append(f"thesis: meta-framing ({pat.pattern})")
                break

    return faults


def scorecard_from_manifest(
    manifest: dict[str, Any],
    *,
    target_wpm: float = 160,
    master_static_s: float | None = None,
) -> dict[str, Any]:
    """Post-render RSI metrics for STUDIO_STATE and regression compares."""
    scenes = manifest.get("scenes") or []
    durations = [_effective_duration_s(s, target_wpm) for s in scenes]
    generic_s = sum(
        _effective_duration_s(s, target_wpm)
        for s in scenes
        if s.get("composition_id") in GENERIC_COMPOSITIONS
    )
    total_s = sum(durations) or 1.0
    composition_counts: dict[str, int] = {}
    whoosh_starts = 0
    consecutive_sfx_repeats = 0
    self_summary_count = 0
    prev_start_sfx: set[str] = set()

    for s in scenes:
        comp = s["composition_id"]
        composition_counts[comp] = composition_counts.get(comp, 0) + 1
        start_sfx = set(_scene_start_sfx(s))
        if "whoosh" in start_sfx:
            whoosh_starts += 1
        if start_sfx & prev_start_sfx:
            consecutive_sfx_repeats += 1
        prev_start_sfx = start_sfx
        if _has_trailing_self_summary(s.get("narration") or ""):
            self_summary_count += 1

    rsi_faults = draft_faults(scenes, target_wpm=target_wpm, thesis=manifest.get("thesis", ""))
    baseline_bars = manifest.get("baseline_bars") or {}

    return {
        "rule_version": RULE_VERSION,
        "video_id": manifest.get("video_id"),
        "revision": manifest.get("revision"),
        "scene_count": len(scenes),
        "estimated_duration_s": round(total_s, 1),
        "generic_template_share": round(generic_s / total_s, 3),
        "whoosh_at_start_count": whoosh_starts,
        "consecutive_sfx_repeat_count": consecutive_sfx_repeats,
        "self_summary_count": self_summary_count,
        "longest_estimated_scene_s": round(max(durations) if durations else 0, 1),
        "composition_counts": composition_counts,
        "baseline_bars": baseline_bars,
        "rsi_rule_faults": rsi_faults,
        "rsi_rule_fault_count": len(rsi_faults),
        "longest_static_s": master_static_s,
        "passed_rsi_rules": len(rsi_faults) == 0,
    }


def longest_static_s_from_file(master: Path) -> float:
    return visual.longest_static_s(master)
