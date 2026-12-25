"""ContentOS v2 quality judges: Script, Visual/Storyboard (pre-render), and Final Production (post-render)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from contentos.quality.faults import (
    Fault,
    FaultCategory,
    FaultSeverity,
    RecoveryAction,
)

DEFAULT_BENCHMARKS_PATH = Path(__file__).with_name("benchmarks.json")

_NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?(?:\s*(?:%|s|sec|ms|m|km|ft|in|kg|lb|N|kN|MW|kW|kts|mph|deg|°|x))?\b", re.I)
_SELF_SUMMARY_RE = re.compile(
    r"\b(?:to sum up|in summary|in conclusion|to recap|as we(?:'ve| have) seen|that's what we learned|"
    r"all in all|wrapping up this section)\b",
    re.I,
)


def load_benchmarks(path: Path | None = None) -> dict[str, Any]:
    """Load objective structural calibration ranges from benchmarks.json."""
    target = path or DEFAULT_BENCHMARKS_PATH
    return json.loads(target.read_text(encoding="utf-8"))


def _resolve_profile(benchmarks: dict[str, Any], profile: str | None) -> dict[str, Any]:
    base = benchmarks["global"]
    if not profile:
        return base
    prof = benchmarks.get("profiles", {}).get(profile, {})
    return {
        "hook_pacing": base["hook_pacing"],
        "visual_pacing": {**base["visual_pacing"], **prof.get("visual_pacing", {})},
        "narration": {**base["narration"], **prof.get("narration", {})},
        "sfx": {**base["sfx"], **prof.get("sfx", {})},
        "script_rules": base["script_rules"],
        "production_qc": base["production_qc"],
    }


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9']+", text)


@dataclass
class JudgeVerdict:
    layer: str
    passed: bool
    faults: list[Fault] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


def _verdict_passed(faults: Sequence[Fault]) -> bool:
    """Blockers and errors fail the layer; warnings stay visible in faults/metrics only."""
    return not any(
        f.severity in (FaultSeverity.BLOCKER, FaultSeverity.ERROR) for f in faults
    )


class ScriptJudge:
    """Binary pass/fail script checks backed by quoted line evidence."""

    def __init__(self, benchmarks: dict[str, Any] | None = None, profile: str = "aviation_mega_engineering") -> None:
        self.benchmarks = benchmarks or load_benchmarks()
        self.profile = profile
        self.cfg = _resolve_profile(self.benchmarks, profile)

    def evaluate(self, scenes: Sequence[dict[str, Any]]) -> JudgeVerdict:
        faults: list[Fault] = []
        rules = self.cfg["script_rules"]
        narration_cfg = self.cfg["narration"]
        wpm_range = narration_cfg.get("wpm") or narration_cfg["wpm_overall"]

        banned_phrases = [p.lower() for p in rules["banned_meta_phrases"]]
        spoiler_markers = [p.lower() for p in rules["spoiler_markers"]]
        filler_words = [w.lower() for w in rules["filler_words"]]
        min_anchors = int(rules["min_cited_numeric_anchors_per_tech_chapter"])

        total_words = 0
        total_duration_s = 0.0
        total_numbers = 0
        total_fillers = 0

        for scene in scenes:
            scene_id = str(scene.get("scene_id") or "unknown")
            composition = str(scene.get("composition") or "")
            text = str(scene.get("narration") or "")
            duration_s = float(scene.get("duration_s") or 0.0)
            citations = list(scene.get("citations") or [])
            is_tech = bool(scene.get("is_technical_chapter", composition in {"DiagramBuild", "ComparisonTable", "ProcessSteps"}))

            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            lower_text = text.lower()
            words = _words(text)
            total_words += len(words)
            total_duration_s += duration_s
            total_numbers += len(_NUMBER_RE.findall(text))
            for fw in filler_words:
                total_fillers += len(re.findall(rf"\b{re.escape(fw)}\b", lower_text))

            # 1. Zero spoilers in ColdOpen (0-30s)
            if composition == "ColdOpen" or scene.get("start_s", 999) < self.cfg["hook_pacing"]["spoiler_free_window_s"]["max"]:
                for marker in spoiler_markers:
                    if marker in lower_text:
                        quoted = next((ln for ln in lines if marker in ln.lower()), text[:140])
                        faults.append(
                            Fault(
                                scene_id=scene_id,
                                rule_id="script.cold_open_no_spoilers",
                                category=FaultCategory.SCRIPT_RULE,
                                severity=FaultSeverity.BLOCKER,
                                evidence=f'Quoted line: "{quoted}" (matched spoiler marker "{marker}")',
                                fix_instruction="Remove the spoiler/resolution from ColdOpen; preserve the tension hook without giving away the answer.",
                                recovery_action=RecoveryAction.PATCH_SCENE,
                            )
                        )
                        break

            # 2. Banned meta-framing
            for phrase in banned_phrases:
                if phrase in lower_text:
                    quoted = next((ln for ln in lines if phrase in ln.lower()), text[:140])
                    faults.append(
                        Fault(
                            scene_id=scene_id,
                            rule_id="script.banned_meta_framing",
                            category=FaultCategory.SCRIPT_RULE,
                            severity=FaultSeverity.ERROR,
                            evidence=f'Quoted line: "{quoted}" (matched banned phrase "{phrase}")',
                            fix_instruction="Delete meta-framing and jump directly into the concrete engineering fact or tension.",
                            recovery_action=RecoveryAction.PATCH_SCENE,
                        )
                    )
                    break

            # 3. Zero trailing self-summaries
            if lines:
                tail = lines[-1]
                if _SELF_SUMMARY_RE.search(tail):
                    faults.append(
                        Fault(
                            scene_id=scene_id,
                            rule_id="script.no_trailing_self_summary",
                            category=FaultCategory.SCRIPT_RULE,
                            severity=FaultSeverity.ERROR,
                            evidence=f'Quoted trailing line: "{tail}"',
                            fix_instruction="Replace the trailing summary sentence with a forward handoff or concrete takeaway.",
                            recovery_action=RecoveryAction.PATCH_SCENE,
                        )
                    )

            # 4. >=2 cited numeric anchors per technical chapter
            if is_tech:
                num_count = len(_NUMBER_RE.findall(text))
                if num_count < min_anchors or len(citations) < 1:
                    faults.append(
                        Fault(
                            scene_id=scene_id,
                            rule_id="script.tech_chapter_numeric_anchors",
                            category=FaultCategory.SCRIPT_RULE,
                            severity=FaultSeverity.ERROR,
                            evidence=(
                                f"Technical chapter {scene_id} has {num_count} numeric anchors "
                                f"and {len(citations)} citations (requires >= {min_anchors} numbers and >= 1 citation)."
                            ),
                            fix_instruction=f"Add at least {min_anchors} source-backed numeric anchors with matching citations.",
                            recovery_action=RecoveryAction.PATCH_SCENE,
                        )
                    )

        # Global narration calibration checks
        minutes = total_duration_s / 60.0 if total_duration_s > 0 else 0.0
        wpm = round(total_words / minutes, 1) if minutes > 0 else 0.0
        numbers_per_min = round(total_numbers / minutes, 2) if minutes > 0 else 0.0
        filler_ratio = round(total_fillers / total_words, 4) if total_words > 0 else 0.0

        if minutes > 0 and not (wpm_range["min"] <= wpm <= wpm_range["max"]):
            faults.append(
                Fault(
                    scene_id=scenes[0].get("scene_id") if scenes else None,
                    rule_id="script.wpm_out_of_range",
                    category=FaultCategory.QUALITY_SCORE,
                    severity=FaultSeverity.WARNING,
                    evidence=f"Overall WPM {wpm} outside [{wpm_range['min']}, {wpm_range['max']}] for profile {self.profile}.",
                    fix_instruction="Tighten or expand narration phrasing to bring pacing into the calibrated WPM range.",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )

        if filler_ratio > float(narration_cfg["filler_max_ratio"]):
            faults.append(
                Fault(
                    scene_id=scenes[0].get("scene_id") if scenes else None,
                    rule_id="script.filler_ratio_exceeded",
                    category=FaultCategory.SCRIPT_RULE,
                    severity=FaultSeverity.WARNING,
                    evidence=f"Filler word ratio {filler_ratio:.2%} exceeds max {narration_cfg['filler_max_ratio']:.0%}.",
                    fix_instruction="Trim filler qualifiers (actually, basically, really, very, just).",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )

        metrics = {
            "wpm": wpm,
            "numbers_per_min": numbers_per_min,
            "filler_ratio": filler_ratio,
            "scene_count": len(scenes),
        }
        return JudgeVerdict(layer="script", passed=_verdict_passed(faults), faults=faults, metrics=metrics)


class VisualStoryboardJudge:
    """Pre-render judge inspecting Remotion props + 1 rendered still metadata per scene."""

    def __init__(self, benchmarks: dict[str, Any] | None = None, profile: str = "aviation_mega_engineering") -> None:
        self.benchmarks = benchmarks or load_benchmarks()
        self.profile = profile
        self.cfg = _resolve_profile(self.benchmarks, profile)

    def evaluate(self, scenes: Sequence[dict[str, Any]]) -> JudgeVerdict:
        faults: list[Fault] = []
        qc = self.cfg["production_qc"]
        visual_cfg = self.cfg["visual_pacing"]
        max_on_screen = int(self.cfg["script_rules"]["max_on_screen_words"])

        min_rows = int(qc["min_table_rows"])
        min_cols = int(qc["min_table_cols"])
        max_repeat = int(qc["max_consecutive_same_layout"])

        prev_layout: str | None = None
        repeat_run = 0
        custom_visual_count = 0

        for scene in scenes:
            scene_id = str(scene.get("scene_id") or "unknown")
            layout = str(scene.get("composition") or scene.get("layout") or "")
            props = scene.get("remotion_props") or {}
            still = scene.get("still") or {}

            if scene.get("is_custom_visual", layout in {"DiagramBuild", "MapJourney", "ComparisonTable", "ProcessSteps", "ColdOpen"}):
                custom_visual_count += 1

            # 1. Repeating layouts
            if layout and layout == prev_layout:
                repeat_run += 1
            else:
                prev_layout = layout
                repeat_run = 1
            if repeat_run > max_repeat:
                faults.append(
                    Fault(
                        scene_id=scene_id,
                        rule_id="visual.repeating_layout",
                        category=FaultCategory.VISUAL_SYNC,
                        severity=FaultSeverity.ERROR,
                        evidence=f"Layout '{layout}' repeated {repeat_run} consecutive times (max {max_repeat}).",
                        fix_instruction="Swap this scene to a contrasting composition (e.g. DiagramBuild, KineticType, or MapJourney).",
                        recovery_action=RecoveryAction.PATCH_SCENE,
                    )
                )

            # 2. Thin or empty tables
            if layout == "ComparisonTable" or "rows" in props:
                rows = list(props.get("rows") or [])
                cols = list(props.get("columns") or (rows[0] if rows and isinstance(rows[0], (list, dict)) else []))
                if len(rows) < min_rows or len(cols) < min_cols:
                    faults.append(
                        Fault(
                            scene_id=scene_id,
                            rule_id="visual.thin_or_empty_table",
                            category=FaultCategory.VISUAL_SYNC,
                            severity=FaultSeverity.ERROR,
                            evidence=f"ComparisonTable has {len(rows)} rows x {len(cols)} cols (min {min_rows}x{min_cols}).",
                            fix_instruction="Populate at least 2 rows and 2 columns with concrete compared values, or switch compositions.",
                            recovery_action=RecoveryAction.PATCH_SCENE,
                        )
                    )

            # 3. Clipped / overflowing text
            on_screen_text = str(props.get("on_screen_text") or props.get("headline") or "")
            clipped = bool(still.get("clipped_text", False))
            if clipped or len(_words(on_screen_text)) > max_on_screen:
                faults.append(
                    Fault(
                        scene_id=scene_id,
                        rule_id="visual.clipped_text",
                        category=FaultCategory.VISUAL_SYNC,
                        severity=FaultSeverity.ERROR,
                        evidence=(
                            f"Still clipped_text={clipped}; on-screen text has "
                            f"{len(_words(on_screen_text))} words (max {max_on_screen}): \"{on_screen_text[:100]}\""
                        ),
                        fix_instruction=f"Shorten on-screen text to <= {max_on_screen} words and keep inside safe margin.",
                        recovery_action=RecoveryAction.PATCH_SCENE,
                    )
                )

            # 4. Slide-deck look (bullet walls / static cards)
            bullets = list(props.get("bullets") or [])
            if bool(still.get("slide_deck_look", False)) or len(bullets) >= 4:
                faults.append(
                    Fault(
                        scene_id=scene_id,
                        rule_id="visual.slide_deck_look",
                        category=FaultCategory.VISUAL_SYNC,
                        severity=FaultSeverity.ERROR,
                        evidence=f"Scene looks like a static slide deck (bullets={len(bullets)}, flagged={bool(still.get('slide_deck_look', False))}).",
                        fix_instruction="Convert bullet list into an animated diagram, kinetic callout, or staged visual reveal.",
                        recovery_action=RecoveryAction.PATCH_SCENE,
                    )
                )

        custom_ratio = round(custom_visual_count / len(scenes), 3) if scenes else 0.0
        min_custom = float(visual_cfg["custom_visual_ratio"]["min"])
        if scenes and custom_ratio < min_custom:
            faults.append(
                Fault(
                    scene_id=scenes[0].get("scene_id"),
                    rule_id="visual.low_custom_visual_ratio",
                    category=FaultCategory.QUALITY_SCORE,
                    severity=FaultSeverity.WARNING,
                    evidence=f"Custom visual ratio {custom_ratio:.1%} below calibrated minimum {min_custom:.0%}.",
                    fix_instruction="Replace generic text cards with code-rendered diagrams, maps, or data tables.",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )

        return JudgeVerdict(
            layer="visual_storyboard",
            passed=_verdict_passed(faults),
            faults=faults,
            metrics={"custom_visual_ratio": custom_ratio, "scene_count": len(scenes)},
        )


class FinalProductionJudge:
    """Post-render judge inspecting sampled keyframes + audio/transcript timing."""

    def __init__(self, benchmarks: dict[str, Any] | None = None, profile: str = "aviation_mega_engineering") -> None:
        self.benchmarks = benchmarks or load_benchmarks()
        self.profile = profile
        self.cfg = _resolve_profile(self.benchmarks, profile)

    def evaluate(
        self,
        *,
        keyframes: Sequence[dict[str, Any]],
        sfx_events: Sequence[dict[str, Any]],
        duration_s: float,
        av_sync_events: Sequence[dict[str, Any]] = (),
    ) -> JudgeVerdict:
        faults: list[Fault] = []
        max_static = float(self.cfg["visual_pacing"]["max_static_s"])
        max_drift = float(self.cfg["production_qc"]["max_av_drift_s"])
        sfx_cfg = self.cfg["sfx"]
        max_identical_sfx = int(sfx_cfg["max_consecutive_identical_cues"])

        # 1. Long static holds from sampled keyframes
        for kf in keyframes:
            hold_s = float(kf.get("static_hold_s") or 0.0)
            if hold_s > max_static:
                faults.append(
                    Fault(
                        scene_id=kf.get("scene_id"),
                        rule_id="production.long_static_hold",
                        category=FaultCategory.PRODUCTION_QC,
                        severity=FaultSeverity.ERROR,
                        evidence=f"Static hold of {hold_s:.1f}s at t={kf.get('t_s', 0)}s exceeds max {max_static:.1f}s.",
                        fix_instruction="Insert a camera push, diagram state transition, or callout reveal before 5.0s.",
                        recovery_action=RecoveryAction.PATCH_SCENE,
                    )
                )

        # 2. Audio-visual loop / drift (e.g. repeating step bubbles out of sync with narration)
        for ev in av_sync_events:
            drift_s = abs(float(ev.get("drift_s") or 0.0))
            is_looping = bool(ev.get("repeating_bubble", False))
            if drift_s > max_drift or is_looping:
                faults.append(
                    Fault(
                        scene_id=ev.get("scene_id"),
                        rule_id="production.av_sync_drift",
                        category=FaultCategory.VISUAL_SYNC,
                        severity=FaultSeverity.BLOCKER,
                        evidence=(
                            f"AV drift {drift_s:.2f}s (max {max_drift:.2f}s), "
                            f"repeating_bubble={is_looping} for cue '{ev.get('label', '')}'."
                        ),
                        fix_instruction="Lock visual cue triggers to exact narration word timestamps and disable looping step bubbles.",
                        recovery_action=RecoveryAction.PATCH_SCENE,
                    )
                )

        # 3. SFX monotony & cues/min calibration
        minutes = duration_s / 60.0 if duration_s > 0 else 0.0
        cues_per_min = round(len(sfx_events) / minutes, 2) if minutes > 0 else 0.0
        prev_cue: str | None = None
        run_len = 0
        for sfx in sfx_events:
            cue = str(sfx.get("cue_id") or "")
            if cue and cue == prev_cue:
                run_len += 1
            else:
                prev_cue = cue
                run_len = 1
            if run_len > max_identical_sfx:
                faults.append(
                    Fault(
                        scene_id=sfx.get("scene_id"),
                        rule_id="production.sfx_monotony",
                        category=FaultCategory.PRODUCTION_QC,
                        severity=FaultSeverity.WARNING,
                        evidence=f"SFX cue '{cue}' repeated {run_len} consecutive times (max {max_identical_sfx}).",
                        fix_instruction="Rotate distinct SFX cues so no identical sound repeats more than twice in a row.",
                        recovery_action=RecoveryAction.PATCH_SCENE,
                    )
                )

        min_cpm = float(sfx_cfg["cues_per_min"]["min"])
        max_cpm = float(sfx_cfg["cues_per_min"]["max"])
        if minutes > 0 and not (min_cpm <= cues_per_min <= max_cpm):
            faults.append(
                Fault(
                    scene_id=sfx_events[0].get("scene_id") if sfx_events else None,
                    rule_id="production.sfx_density_out_of_range",
                    category=FaultCategory.PRODUCTION_QC,
                    severity=FaultSeverity.WARNING,
                    evidence=f"SFX density {cues_per_min} cues/min outside [{min_cpm}, {max_cpm}].",
                    fix_instruction="Add or prune SFX cues to stay within the calibrated 1.5-4.0 cues/min band.",
                    recovery_action=RecoveryAction.PATCH_SCENE,
                )
            )

        return JudgeVerdict(
            layer="final_production",
            passed=_verdict_passed(faults),
            faults=faults,
            metrics={"cues_per_min": cues_per_min, "keyframe_count": len(keyframes)},
        )
