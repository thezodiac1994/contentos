import json

import pytest
from jsonschema import Draft202012Validator, ValidationError

from contentos.contracts.show_bible import ShowBible
from contentos.db import ROOT
from contentos.pipeline import manifest

SCHEMAS = ROOT / "packages/contracts/schemas"


def test_every_schema_is_valid():
    for path in SCHEMAS.glob("*.schema.json"):
        Draft202012Validator.check_schema(json.loads(path.read_text()))


def test_placeholder_show_bible_matches_the_contract_and_the_database_keys():
    bible = json.loads((ROOT / "shows/placeholder-show/show_bible.json").read_text())
    Draft202012Validator(json.loads((SCHEMAS / "show_bible.schema.json").read_text())).validate(bible)
    assert ShowBible.model_validate(bible).show.is_placeholder
    assert {"voice_id", "target_wpm", "palette", "typography", "motifs", "persona", "music_stems",
            "visual_template"} <= bible.keys()


def _scene(**extra):
    return {"schema_version": 1, "video_id": "5f0d6c1e-3b0a-4f5e-9a57-0c2f6d1b7e01", "revision": 0,
            "kind": "long_form", "show_id": "placeholder-show", "show_bible_version": 1, "fps": 30, "width": 1920,
            "height": 1080, "scenes": [{"scene_no": 1, "composition_id": "Timeline", "start_s": 0, "end_s": 6,
                                        "narration": "x", "props": {"title": "Three dates", "events": [
                                            {"when": "1871", "label": "Tower built"}]}, **extra}]}


def test_sfx_cues_are_optional_and_typed():
    manifest.validate(_scene())
    manifest.validate(_scene(sfx=[{"name": "whoosh", "at_s": 0}]))
    with pytest.raises(ValidationError):
        manifest.validate(_scene(sfx=[{"name": "airhorn", "at_s": 0}]))


def test_props_are_typed_per_composition():
    assert manifest.props_errors("NumberCounter", {"value": 42, "unit": "coins", "label": "Saved"}) == []
    assert manifest.props_errors("NumberCounter", {"value": "42", "unit": "coins", "label": "Saved"})
    assert manifest.props_errors("MapJourney", {"title": "A walk", "stops": []})
    assert manifest.props_errors("RouteTrace", {})
    with pytest.raises(ValueError, match="Timeline props"):
        manifest.validate({**_scene(), "scenes": [{**_scene()["scenes"][0], "props": {}}]})
