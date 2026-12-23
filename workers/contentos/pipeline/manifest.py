"""The cited scene manifest: validation against the shared contracts, and reading it back from the database."""
from __future__ import annotations

import json
from functools import lru_cache

from jsonschema import Draft202012Validator

from contentos.db import ROOT
from contentos.media.models import SceneManifest, timed

SCHEMAS = ROOT / "packages" / "contracts" / "schemas"


@lru_cache(maxsize=None)
def _schema(name: str) -> dict:
    return json.loads((SCHEMAS / f"{name}.schema.json").read_text())


def props_schemas() -> dict[str, dict]:
    """The compositions the script model may pick from, each with the shape of its props."""
    return _schema("scene_props")["properties"]


def props_errors(composition_id: str, props: dict) -> list[str]:
    schema = props_schemas().get(composition_id)
    if schema is None:
        return [f"{composition_id} has no typed props"]
    return [f"{composition_id} props: {e.message}" for e in Draft202012Validator(schema).iter_errors(props)]


def visible_text(composition_id: str, props) -> list[str]:
    """The words a viewer reads, as packages/remotion/src/validate.ts counts them: geometry is not text."""
    if composition_id == "RouteTrace":
        stat = props.get("stat") or {}
        props = [props.get("title"), [p.get("name") for p in props.get("places", [])],
                 [stat.get("value"), stat.get("unit")]]
    elif composition_id == "AnnotatedIllustration":
        props = [props.get("title"), [c.get("text") for c in props.get("callouts", [])],
                 [[r.get("label"), r.get("to"), r.get("unit")] for r in props.get("readouts", [])]]
    def strings(value):
        if isinstance(value, dict):
            value = list(value.values())
        if isinstance(value, list):
            return [s for item in value for s in strings(item)]
        return [] if value is None else [str(value)]

    return strings(props)


def words_on_screen(composition_id: str, props) -> int:
    return len(" ".join(visible_text(composition_id, props)).split())


def validate(manifest: dict) -> None:
    Draft202012Validator(_schema("scene_manifest")).validate(manifest)
    for scene in manifest["scenes"]:
        if errors := props_errors(scene["composition_id"], scene["props"]):
            raise ValueError(f"scene {scene['scene_no']}: {errors[0]}")


def load(conn, video_id, revision: int | None = None, check: bool = True) -> dict:
    """The manifest of one script revision (the latest by default). Voice is added by a later step."""
    video = conn.execute(
        "SELECT v.kind::text AS kind, c.bible, c.version FROM videos v "
        "JOIN show_bible_versions c ON c.id = v.show_bible_version_id WHERE v.id = %s", (video_id,)).fetchone()
    if revision is None:
        revision = conn.execute("SELECT max(revision) AS r FROM scenes WHERE video_id = %s",
                                (video_id,)).fetchone()["r"]
    rows = conn.execute("SELECT * FROM scenes WHERE video_id = %s AND revision = %s ORDER BY scene_no",
                        (video_id, revision)).fetchall()
    portrait = video["kind"] != "long_form"
    manifest = {
        "schema_version": 1, "video_id": str(video_id), "revision": revision, "kind": video["kind"],
        "show_id": video["bible"]["show"]["id"], "show_bible_version": video["version"], "fps": 30,
        "width": 1080 if portrait else 1920, "height": 1920 if portrait else 1080,
        "scenes": [{"scene_no": r["scene_no"], "composition_id": r["composition_id"], "start_s": float(r["start_s"]),
                    "end_s": float(r["end_s"]), "narration": r["narration"], "props": r["props"],
                    "citations": r["citations"], **({"voice": r["voice"]} if r["voice"] else {}),
                    **({} if r["sfx"] is None else {"sfx": r["sfx"]})} for r in rows],
    }
    if all(r["voice"] for r in rows):
        # Picture and sound share one clock: the measured voice, on the frame grid.
        manifest = timed(SceneManifest.from_dict(manifest)).to_dict()
        for scene in manifest["scenes"]:
            if scene["voice"] is None:
                del scene["voice"]
    if check:
        validate(manifest)
    return manifest
