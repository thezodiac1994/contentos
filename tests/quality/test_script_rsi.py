"""RSI script rules reject known-bad patterns from pilot 877c549c and pass clean scripts."""
from __future__ import annotations

import json
from pathlib import Path

from contentos.quality import script_rsi

FIXTURE = Path(__file__).with_name("fixtures") / "pilot877_negative_snippet.json"

CLEAN_POSITIVE_MANIFEST = {
    "video_id": "clean-positive-fixture",
    "revision": 1,
    "thesis": "A turbofan can lose all thrust during blade-out and still pass certification.",
    "scenes": [
        {
            "scene_no": 1,
            "composition_id": "ColdOpen",
            "duration_s": 6.5,
            "narration": "A fan blade snaps at full thrust, and the engine is allowed to shut down.",
            "props": {"headline": "Zero Thrust, Still Passes"},
            "sfx": [{"name": "impact_soft", "at_s": 0}],
        },
        {
            "scene_no": 2,
            "composition_id": "ChapterCard",
            "duration_s": 4.0,
            "narration": "Containment boundary.",
            "props": {"headline": "1. The Ring"},
            "sfx": [{"name": "none", "at_s": 0}],
        },
        {
            "scene_no": 3,
            "composition_id": "DiagramBuild",
            "duration_s": 12.0,
            "narration": "The shroud absorbs radial energy within a 15 mm deflection margin.",
            "citations": ["https://www.faa.gov/aircraft/air_cert"],
            "props": {"title": "Fan Case Margin", "callouts": ["15 mm clearance", "Kevlar wrap"]},
            "sfx": [{"name": "none", "at_s": 0}],
        },
        {
            "scene_no": 4,
            "composition_id": "Timeline",
            "duration_s": 11.0,
            "narration": "Standards tightened after uncontained rotor events in the 1970s and 1990s.",
            "props": {
                "events": [
                    {"label": "1974", "title": "Initial fan-blade rule"},
                    {"label": "1996", "title": "Updated containment criteria"},
                ]
            },
            "sfx": [{"name": "tick", "at_s": 0}],
        },
        {
            "scene_no": 5,
            "composition_id": "ComparisonTable",
            "duration_s": 14.0,
            "narration": "Three certification checks compare thrust retention, casing integrity, and fire isolation.",
            "props": {
                "columns": ["Check", "Target"],
                "rows": [
                    {"label": "Thrust", "values": ["May drop to zero"]},
                    {"label": "Case", "values": ["No uncontained debris"]},
                    {"label": "Fire", "values": ["Contained inside nacelle"]},
                ],
            },
            "sfx": [{"name": "whoosh", "at_s": 0}],
        },
        {
            "scene_no": 6,
            "composition_id": "KeyTerm",
            "duration_s": 18.0,
            "has_state_change": True,
            "narration": "Parasitic weight is extra mass carried on every flight solely to satisfy a rare fault case.",
            "props": {"term": "Parasitic Weight", "beats": ["Definition", "Fuel cost trade-off"]},
            "sfx": [{"name": "chime", "at_s": 0}],
        },
        {
            "scene_no": 7,
            "composition_id": "Outro",
            "duration_s": 5.5,
            "narration": "Next up: how acoustic liners cut takeoff noise without choking airflow.",
            "props": {"headline": "Next Episode"},
            "sfx": [{"name": "none", "at_s": 0}],
        },
    ],
}


def test_pilot877_negative_fixture_triggers_all_rsi_rules():
    manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    faults = script_rsi.draft_faults(manifest["scenes"], target_wpm=160, thesis=manifest["thesis"])
    joined = " ".join(faults).lower()

    assert "coldopen" in joined and "24.9s" in joined
    assert "chaptercard" in joined and "21.5s" in joined
    assert "comparisontable" in joined and "row" in joined and "30.6s/row" in joined
    assert "timeline" in joined and "year or date" in joined
    assert "diagrambuild" in joined and "numeric value or unit" in joined
    assert "back-to-back" in joined
    assert "whoosh" in joined and "consecutive" in joined
    assert "meta-framing" in joined
    assert "trailing self-summary" in joined
    assert "generic templates" in joined


def test_clean_positive_fixture_passes_all_rsi_rules():
    faults = script_rsi.draft_faults(
        CLEAN_POSITIVE_MANIFEST["scenes"],
        target_wpm=160,
        thesis=CLEAN_POSITIVE_MANIFEST["thesis"],
    )
    assert faults == []

    card = script_rsi.scorecard_from_manifest(CLEAN_POSITIVE_MANIFEST, target_wpm=160)
    assert card["passed_rsi_rules"] is True
    assert card["rsi_rule_fault_count"] == 0
    assert card["consecutive_sfx_repeat_count"] == 0
    assert card["self_summary_count"] == 0
    assert card["generic_template_share"] <= script_rsi.GENERIC_MAX_SHARE


def test_scorecard_counts_whoosh_generic_share_and_baseline_bars():
    manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    card = script_rsi.scorecard_from_manifest(manifest, target_wpm=160)
    assert card["rule_version"] == "script_rsi@2"
    assert card["whoosh_at_start_count"] >= 2
    assert card["consecutive_sfx_repeat_count"] >= 1
    assert card["self_summary_count"] >= 1
    assert card["rsi_rule_fault_count"] > 0
    assert card["passed_rsi_rules"] is False
    assert card["baseline_bars"]["uniqueness"]["score"] == 35
    assert card["baseline_bars"]["script"]["score"] == 75.85
    assert card["baseline_bars"]["hook_alignment"]["score"] == 60
    assert card["baseline_bars"]["naturalness"]["score"] == 72


def test_silence_and_none_sfx_allowed_back_to_back():
    scenes = [
        {"scene_no": 1, "composition_id": "ColdOpen", "duration_s": 5.0, "narration": "A clean opening line.", "sfx": [{"name": "none", "at_s": 0}]},
        {"scene_no": 2, "composition_id": "ChapterCard", "duration_s": 4.0, "narration": "Next chapter.", "sfx": [{"name": "none", "at_s": 0}]},
    ]
    assert script_rsi.draft_faults(scenes, target_wpm=160) == []
