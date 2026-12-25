"""RSI script rules reject known-bad patterns from pilot 877c549c."""
from __future__ import annotations

import json
from pathlib import Path

from contentos.quality import script_rsi

FIXTURE = Path(__file__).with_name("fixtures") / "pilot877_negative_snippet.json"


def test_pilot877_negative_fixture_triggers_rsi_faults():
    manifest = json.loads(FIXTURE.read_text())
    faults = script_rsi.draft_faults(manifest["scenes"], target_wpm=160, thesis=manifest["thesis"])
    joined = " ".join(faults).lower()
    assert "comparisontable" in joined and "row" in joined
    assert "whoosh" in joined
    assert "meta-framing" in joined or "title is the claim" in joined
    assert "back-to-back" in joined


def test_scorecard_counts_whoosh_and_generic_share():
    manifest = json.loads(FIXTURE.read_text())
    card = script_rsi.scorecard_from_manifest(manifest, target_wpm=160)
    assert card["whoosh_at_start_count"] >= 2
    assert card["rsi_rule_fault_count"] > 0
    assert not card["passed_rsi_rules"]