"""Deterministic script gates and post-render scorecard for the DesignMargins RSI loop."""
from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from contentos.quality import visual

RULE_VERSION = "script_rsi@1"

SHORT_COMPOSITIONS = frozenset({"ColdOpen", "ChapterCard", "Outro"})
SHORT_MAX_S = 8.0
SCENE_MAX_S = 15.0
GENERIC_COMPOSITIONS = frozenset({"DiagramBuild", "ProcessSteps", "ComparisonTable"})
GENERIC_MAX_SHARE = 0.50
COMPARISON_MIN_ROWS = 3
WHOOSH_AT_START_S = 0.5

META_PHRASES: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"title is the claim",
        r"this video tests",
        r"the map is only the path",
        r"in this video\b",
        r"we will (?:now )?(?:look|see|explore)",
    )
)

SUMMARY_OPENERS = re.compile(
    r"^(?:so |in short |to summarize |that means |in other words )", re.IGNORECASE | re.MULTILINE
)


def scene_duration_s(narration: str, target_wpm: float) -> float:
    words = len(narration.split())
    return max(3.0, words / target_wpm * 60)


def _rows(props: dict) -> list:
    return props.get("rows") or []


def draft_faults(
    scenes: Sequence[dict[str, Any]],
    *,
    target_wpm: float,
    thesis: str = "",
) -> list[str]:
    """Code-checkable faults before judges run. Each string is one broken rule."""
    faults: list[str] = []
    durations: list[float] = []
    generic_s = 0.0
    total_s = 0.0
    prev_comp: str | None = None
    prev_whoosh_start = False

    for s in scenes:
        comp = s["composition_id"]
        narr = s.get("narration") or ""
        dur = scene_duration_s(narr, target_wpm)
        durations.append(dur)
        total_s += dur
        if comp in GENERIC_COMPOSITIONS:
            generic_s += dur

        if comp in SHORT_COMPOSITIONS and dur > SHORT_MAX_S:
            faults.append(f"scene {s['scene_no']} {comp}: estimated {dur:.1f}s exceeds {SHORT_MAX_S}s cap")
        elif comp not in SHORT_COMPOSITIONS and dur > SCENE_MAX_S:
            faults.append(f"scene {s['scene_no']} {comp}: estimated {dur:.1f}s exceeds {SCENE_MAX_S}s without a shorter beat")

        if comp == "ComparisonTable" and len(_rows(s.get("props") or {})) < COMPARISON_MIN_ROWS:
            faults.append(
                f"scene {s['scene_no']} ComparisonTable: {len(_rows(s.get('props') or {}))} rows; "
                f"need at least {COMPARISON_MIN_ROWS}"
            )

        if prev_comp and prev_comp == comp:
            faults.append(f"scene {s['scene_no']}: back-to-back {comp}")
        prev_comp = comp

        lower = narr.lower()
        for pat in META_PHRASES:
            if pat.search(narr):
                faults.append(f"scene {s['scene_no']}: meta-framing ({pat.pattern})")
                break

        sfx_list = s.get("sfx") or []
        whoosh_start = any(
            e.get("name") == "whoosh" and float(e.get("at_s", 0)) <= WHOOSH_AT_START_S for e in sfx_list
        )
        if whoosh_start and prev_whoosh_start:
            faults.append(f"scene {s['scene_no']}: whoosh at scene start follows another whoosh-at-start")
        prev_whoosh_start = whoosh_start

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
    manifest: dict,
    *,
    target_wpm: float = 160,
    master_static_s: float | None = None,
) -> dict:
    """Post-render RSI metrics for STUDIO_STATE and regression compares."""
    scenes = manifest.get("scenes") or []
    script = " ".join(s.get("narration", "") for s in scenes)
    durations = [scene_duration_s(s.get("narration", ""), target_wpm) for s in scenes]
    generic_s = sum(
        scene_duration_s(s.get("narration", ""), target_wpm)
        for s in scenes
        if s.get("composition_id") in GENERIC_COMPOSITIONS
    )
    total_s = sum(durations) or 1.0
    composition_counts: dict[str, int] = {}
    whoosh_starts = 0
    for s in scenes:
        composition_counts[s["composition_id"]] = composition_counts.get(s["composition_id"], 0) + 1
        sfx = s.get("sfx") or []
        if any(e.get("name") == "whoosh" and float(e.get("at_s", 0)) <= WHOOSH_AT_START_S for e in sfx):
            whoosh_starts += 1

    rsi_faults = draft_faults(scenes, target_wpm=target_wpm, thesis=manifest.get("thesis", ""))

    return {
        "rule_version": RULE_VERSION,
        "video_id": manifest.get("video_id"),
        "revision": manifest.get("revision"),
        "scene_count": len(scenes),
        "estimated_duration_s": round(total_s, 1),
        "generic_template_share": round(generic_s / total_s, 3),
        "whoosh_at_start_count": whoosh_starts,
        "longest_estimated_scene_s": round(max(durations) if durations else 0, 1),
        "composition_counts": composition_counts,
        "rsi_rule_faults": rsi_faults,
        "rsi_rule_fault_count": len(rsi_faults),
        "longest_static_s": master_static_s,
        "passed_rsi_rules": len(rsi_faults) == 0,
    }


def longest_static_s_from_file(master: Path) -> float:
    return visual.longest_static_s(master)