#!/usr/bin/env python3
"""Objective before/after episode evaluation harness for ContentOS.

Shadow-scores a baseline manifest (e.g. pilot 877 rev 17) and a candidate
manifest using ``script_rsi@2``, ``judges_v2``, and ``sfx_policy``, prints a
side-by-side metric delta table, and exits non-zero if the candidate regresses
on any blocker gate or fails to beat the baseline.

Usage:
    python scripts/eval_episode_delta.py \\
        --baseline fixtures/pilot_877_rev17.json \\
        --candidate out/candidate_manifest.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

from contentos.pipeline.pipeline_wiring import (
    GENERIC_TEMPLATES,
    default_script_rsi_v2_gate,
)
from contentos.quality.faults import Fault, FaultSeverity
from contentos.quality.judges_v2 import (
    FinalProductionJudge,
    ScriptJudge,
    VisualStoryboardJudge,
    load_benchmarks,
)
from contentos.quality.sfx_policy import SfxCue, validate_scene_sfx

_NUMBER_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?(?:\s*(?:%|s|sec|ms|m|km|ft|in|kg|lb|t|N|kN|MN|MW|kW|kts|mph|deg|°|x))?\b",
    re.I,
)


@dataclass(frozen=True)
class EpisodeMetrics:
    """Objective structural and quality metrics for one episode manifest."""

    label: str
    scene_count: int
    rsi_faults: int
    blocker_faults: int
    generic_template_pct: float
    longest_static_hold_s: float
    consecutive_sfx_repeats: int
    numeric_anchor_density: float
    script_passed: bool
    visual_passed: bool
    production_passed: bool
    total_faults: int


def _count_consecutive_sfx_repeats(scenes: Sequence[dict[str, Any]]) -> int:
    repeats = 0
    prev_cue: str | None = None
    for scene in scenes:
        raw = str(scene.get("sfx") or "").strip().lower()
        if not raw or raw == SfxCue.NONE.value:
            prev_cue = SfxCue.NONE.value
            continue
        if prev_cue == raw:
            repeats += 1
        prev_cue = raw
    return repeats


def _compute_generic_template_pct(scenes: Sequence[dict[str, Any]]) -> float:
    if not scenes:
        return 0.0
    generic = sum(
        1 for s in scenes if str(s.get("composition") or "") in GENERIC_TEMPLATES
    )
    return round(100.0 * generic / len(scenes), 1)


def _compute_longest_static_hold_s(
    scenes: Sequence[dict[str, Any]],
    storyboard: Sequence[dict[str, Any]],
) -> float:
    max_hold = 0.0
    for item in storyboard:
        hold = item.get("max_static_hold_s")
        if hold is not None:
            max_hold = max(max_hold, float(hold))
    for scene in scenes:
        hold = scene.get("max_static_hold_s")
        if hold is not None:
            max_hold = max(max_hold, float(hold))
        elif scene.get("state_changes") == 0 and scene.get("duration_s"):
            max_hold = max(max_hold, float(scene["duration_s"]))
    return round(max_hold, 2)


def _compute_numeric_anchor_density(scenes: Sequence[dict[str, Any]]) -> float:
    total_duration_s = sum(float(s.get("duration_s") or 0.0) for s in scenes)
    total_numbers = sum(
        len(_NUMBER_RE.findall(str(s.get("narration") or ""))) for s in scenes
    )
    if total_duration_s <= 0:
        return 0.0
    return round(total_numbers / (total_duration_s / 60.0), 2)


def score_manifest(
    manifest: dict[str, Any],
    *,
    label: str = "episode",
    benchmarks: dict[str, Any] | None = None,
    profile: str = "aviation_mega_engineering",
) -> EpisodeMetrics:
    """Shadow-score an episode manifest across RSI, judges_v2, and sfx_policy."""
    bm = benchmarks or load_benchmarks()
    scenes: list[dict[str, Any]] = list(manifest.get("scenes") or [])
    storyboard: list[dict[str, Any]] = list(manifest.get("storyboard") or scenes)
    production: dict[str, Any] | None = manifest.get("production_report")

    rsi_faults = default_script_rsi_v2_gate(scenes)
    sfx_result = validate_scene_sfx(scenes)
    script_verdict = ScriptJudge(benchmarks=bm, profile=profile).evaluate(scenes)
    visual_verdict = VisualStoryboardJudge(benchmarks=bm, profile=profile).evaluate(
        storyboard
    )
    if production is not None:
        prod_verdict = FinalProductionJudge(benchmarks=bm, profile=profile).evaluate(
            production
        )
        prod_faults: list[Fault] = list(prod_verdict.faults)
        prod_passed = prod_verdict.passed
    else:
        prod_faults = []
        prod_passed = True

    all_faults: list[Fault] = [
        *rsi_faults,
        *sfx_result.faults,
        *script_verdict.faults,
        *visual_verdict.faults,
        *prod_faults,
    ]
    blocker_faults = sum(
        1 for f in all_faults if f.severity is FaultSeverity.BLOCKER
    )

    return EpisodeMetrics(
        label=label,
        scene_count=len(scenes),
        rsi_faults=len(rsi_faults),
        blocker_faults=blocker_faults,
        generic_template_pct=_compute_generic_template_pct(scenes),
        longest_static_hold_s=_compute_longest_static_hold_s(scenes, storyboard),
        consecutive_sfx_repeats=_count_consecutive_sfx_repeats(scenes),
        numeric_anchor_density=_compute_numeric_anchor_density(scenes),
        script_passed=script_verdict.passed,
        visual_passed=visual_verdict.passed,
        production_passed=prod_passed,
        total_faults=len(all_faults),
    )


def evaluate_delta(
    baseline: EpisodeMetrics,
    candidate: EpisodeMetrics,
) -> tuple[bool, list[str]]:
    """Return ``(ok, reasons)`` verifying no blocker regression and net improvement."""
    reasons: list[str] = []

    if candidate.blocker_faults > baseline.blocker_faults:
        reasons.append(
            f"Blocker fault regression: {baseline.blocker_faults} -> {candidate.blocker_faults}"
        )
    if candidate.rsi_faults > baseline.rsi_faults:
        reasons.append(
            f"RSI fault regression: {baseline.rsi_faults} -> {candidate.rsi_faults}"
        )
    if candidate.consecutive_sfx_repeats > baseline.consecutive_sfx_repeats:
        reasons.append(
            "Consecutive SFX repeat regression: "
            f"{baseline.consecutive_sfx_repeats} -> {candidate.consecutive_sfx_repeats}"
        )
    if candidate.longest_static_hold_s > baseline.longest_static_hold_s:
        reasons.append(
            "Longest static hold regression: "
            f"{baseline.longest_static_hold_s}s -> {candidate.longest_static_hold_s}s"
        )
    if baseline.script_passed and not candidate.script_passed:
        reasons.append("ScriptJudge regressed from PASS to FAIL")
    if baseline.visual_passed and not candidate.visual_passed:
        reasons.append("VisualStoryboardJudge regressed from PASS to FAIL")
    if baseline.production_passed and not candidate.production_passed:
        reasons.append("FinalProductionJudge regressed from PASS to FAIL")

    # Must strictly improve on at least one objective dimension.
    improvements = sum(
        [
            candidate.blocker_faults < baseline.blocker_faults,
            candidate.rsi_faults < baseline.rsi_faults,
            candidate.total_faults < baseline.total_faults,
            candidate.generic_template_pct < baseline.generic_template_pct,
            candidate.longest_static_hold_s < baseline.longest_static_hold_s,
            candidate.consecutive_sfx_repeats < baseline.consecutive_sfx_repeats,
            candidate.numeric_anchor_density > baseline.numeric_anchor_density,
        ]
    )
    if improvements == 0:
        reasons.append("Candidate failed to beat baseline on any tracked metric")

    return (len(reasons) == 0, reasons)


def format_delta_table(baseline: EpisodeMetrics, candidate: EpisodeMetrics) -> str:
    """Format a crisp side-by-side Markdown/ASCII delta table."""
    rows = [
        ("RSI faults", f"{baseline.rsi_faults}", f"{candidate.rsi_faults}", f"{candidate.rsi_faults - baseline.rsi_faults:+d}"),
        ("Blocker faults", f"{baseline.blocker_faults}", f"{candidate.blocker_faults}", f"{candidate.blocker_faults - baseline.blocker_faults:+d}"),
        ("Generic template %", f"{baseline.generic_template_pct:.1f}%", f"{candidate.generic_template_pct:.1f}%", f"{candidate.generic_template_pct - baseline.generic_template_pct:+.1f}%"),
        ("Longest static hold", f"{baseline.longest_static_hold_s:.2f}s", f"{candidate.longest_static_hold_s:.2f}s", f"{candidate.longest_static_hold_s - baseline.longest_static_hold_s:+.2f}s"),
        ("Consecutive SFX repeats", f"{baseline.consecutive_sfx_repeats}", f"{candidate.consecutive_sfx_repeats}", f"{candidate.consecutive_sfx_repeats - baseline.consecutive_sfx_repeats:+d}"),
        ("Numeric anchor density", f"{baseline.numeric_anchor_density:.2f}/m", f"{candidate.numeric_anchor_density:.2f}/m", f"{candidate.numeric_anchor_density - baseline.numeric_anchor_density:+.2f}/m"),
        ("Total faults", f"{baseline.total_faults}", f"{candidate.total_faults}", f"{candidate.total_faults - baseline.total_faults:+d}"),
    ]
    header = f"{'Metric':<26} | {'Baseline':>10} | {'Candidate':>10} | {'Delta':>10}"
    sep = "-" * len(header)
    lines = [header, sep]
    for name, b_val, c_val, delta in rows:
        lines.append(f"{name:<26} | {b_val:>10} | {c_val:>10} | {delta:>10}")
    return "\n".join(lines)


def _load_manifest(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare baseline vs candidate ContentOS episode manifests."
    )
    parser.add_argument("--baseline", required=True, type=Path, help="Baseline manifest JSON (e.g. pilot 877 rev 17)")
    parser.add_argument("--candidate", required=True, type=Path, help="Candidate manifest JSON")
    parser.add_argument("--benchmarks", type=Path, default=None, help="Optional benchmarks.json override")
    parser.add_argument("--profile", default="aviation_mega_engineering", help="Benchmark profile name")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary instead of table")
    args = parser.parse_args(argv)

    bm = load_benchmarks(args.benchmarks) if args.benchmarks else load_benchmarks()
    baseline_metrics = score_manifest(
        _load_manifest(args.baseline),
        label=args.baseline.name,
        benchmarks=bm,
        profile=args.profile,
    )
    candidate_metrics = score_manifest(
        _load_manifest(args.candidate),
        label=args.candidate.name,
        benchmarks=bm,
        profile=args.profile,
    )
    ok, reasons = evaluate_delta(baseline_metrics, candidate_metrics)

    if args.json:
        print(
            json.dumps(
                {
                    "passed": ok,
                    "reasons": reasons,
                    "baseline": asdict(baseline_metrics),
                    "candidate": asdict(candidate_metrics),
                },
                indent=2,
            )
        )
    else:
        print(format_delta_table(baseline_metrics, candidate_metrics))
        if ok:
            print("\nRESULT: PASS — candidate beats baseline with no blocker regressions.")
        else:
            print("\nRESULT: FAIL")
            for reason in reasons:
                print(f"  - {reason}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
