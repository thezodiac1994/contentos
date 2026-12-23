"""Python mirror of packages/contracts/schemas/scene_manifest.schema.json.

The generated types are TypeScript only, so these dataclasses follow the schema by hand and
tests/media-golden validates their output against it.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace
from typing import Any

SCENE_PAD_S = 0.4
LEAD_IN_S = 0.15


@dataclass(frozen=True)
class WordTiming:
    word: str
    start_s: float  # relative to the scene's voice file
    end_s: float


@dataclass(frozen=True)
class Voice:
    audio_path: str
    duration_s: float
    words: list[WordTiming] = field(default_factory=list)


@dataclass(frozen=True)
class SfxCue:
    name: str  # "chime" or "whoosh"
    at_s: float  # from the start of the scene


@dataclass
class Scene:
    scene_no: int
    composition_id: str
    narration: str
    props: dict[str, Any] = field(default_factory=dict)
    start_s: float = 0.0
    end_s: float = 0.0
    voice: Voice | None = None
    citations: list[dict[str, str]] | None = None
    is_midroll_marker: bool | None = None
    is_sponsor_slot: bool | None = None
    sfx: list[SfxCue] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Scene:
        voice = data.get("voice")
        if voice:
            voice = Voice(voice["audio_path"], voice["duration_s"], [WordTiming(**w) for w in voice["words"]])
        sfx = data.get("sfx")
        if sfx is not None:
            sfx = [SfxCue(**cue) for cue in sfx]
        return cls(**{**data, "voice": voice, "sfx": sfx})

    def to_dict(self) -> dict[str, Any]:
        optional = ("citations", "is_midroll_marker", "is_sponsor_slot", "sfx")
        return {k: v for k, v in asdict(self).items() if not (k in optional and v is None)}


@dataclass
class SceneManifest:
    video_id: str
    show_id: str
    scenes: list[Scene]
    kind: str = "long_form"
    revision: int = 0
    show_bible_version: int = 1
    fps: int = 30
    width: int = 1920
    height: int = 1080
    schema_version: int = 1

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SceneManifest:
        return cls(**{**data, "scenes": [Scene.from_dict(s) for s in data["scenes"]]})

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "scenes": [s.to_dict() for s in self.scenes]}


def scene_frames(voice_duration_s: float, fps: int) -> int:
    """Must match sceneFrames() in packages/remotion/src/timing.ts."""
    return math.ceil((LEAD_IN_S + voice_duration_s + SCENE_PAD_S) * fps - 1e-6)


def timed(manifest: SceneManifest) -> SceneManifest:
    """Set every scene's start_s and end_s from its voice audio, on the frame grid."""
    frame, scenes = 0, []
    for scene in manifest.scenes:
        if scene.voice is None:
            raise ValueError(f"scene {scene.scene_no} has no voice audio")
        end = frame + scene_frames(scene.voice.duration_s, manifest.fps)
        scenes.append(replace(scene, start_s=frame / manifest.fps, end_s=end / manifest.fps))
        frame = end
    return replace(manifest, scenes=scenes)
