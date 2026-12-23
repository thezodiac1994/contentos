import json

from jsonschema import Draft202012Validator

from contentos.contracts.show_bible import ShowBible
from contentos.db import ROOT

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
