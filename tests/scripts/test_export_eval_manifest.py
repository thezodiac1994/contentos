"""Unit tests for eval manifest export helpers (no database)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "export_eval_manifest",
    _ROOT / "scripts" / "export_eval_manifest.py",
)
assert _spec and _spec.loader
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

visual_cue_count = _mod.visual_cue_count
estimate_max_static_hold_s = _mod.estimate_max_static_hold_s
enrich_scene_for_eval = _mod.enrich_scene_for_eval


def test_visual_cue_count_process_steps() -> None:
    assert visual_cue_count("ProcessSteps", {"steps": ["a", "b", "c"]}) == 3


def test_estimate_max_static_hold_even_split() -> None:
    assert estimate_max_static_hold_s(12.0, 4) == 3.0


def test_enrich_scene_sets_hold_and_props() -> None:
    scene = {"duration_s": 10.0, "scene_no": 1, "composition": "ProcessSteps"}
    enrich_scene_for_eval(scene, composition_id="ProcessSteps", props={"steps": ["x", "y"]})
    assert scene["max_static_hold_s"] == 5.0
    assert scene["remotion_props"] == {"steps": ["x", "y"]}
    assert scene["state_changes"] == 1