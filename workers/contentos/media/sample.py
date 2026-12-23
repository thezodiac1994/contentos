"""Build sample videos from the fictional shows: a demo clip and Short, or one of the channel styles.

PYTHONPATH=workers flock /tmp/contentos-heavy.lock python3 -m contentos.media.sample --out /tmp/sample [--show route|blueprint]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .produce import produce, voice_scene
from .shorts import select_shorts, slice_short
from .models import Scene, SceneManifest, timed

ROOT = Path(__file__).resolve().parents[3]
SAMPLES = Path(__file__).with_name("samples")


def _bible(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def build_episode(bible: dict, script: dict, out: Path) -> SceneManifest:
    return timed(SceneManifest(
        video_id=script["video_id"],
        show_id=bible["show"]["id"],
        scenes=[
            voice_scene(Scene(scene_no=i, **s), bible, out / "public") for i, s in enumerate(script["scenes"], 1)
        ],
    ))


def build_manifests(out: Path) -> tuple[dict, SceneManifest, SceneManifest]:
    bible = _bible(ROOT / "shows/placeholder-show/show_bible.json")
    script = _bible(SAMPLES / "placeholder.json")
    episode = build_episode(bible, script, out)

    def voiced(no: int, data: dict) -> Scene:
        return voice_scene(Scene(scene_no=no, **data), bible, out / "public")

    hook, payoff = voiced(101, script["short"]["hook"]), voiced(102, script["short"]["payoff"])
    reserve = sum(s.voice.duration_s + 0.6 for s in (hook, payoff))
    (best,) = select_shorts(episode, 1, reserve_s=reserve)
    return bible, episode, slice_short(episode, best, hook, payoff)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--show", choices=("placeholder", "route", "blueprint"), default="placeholder")
    args = parser.parse_args()
    out = args.out.resolve()
    if args.show == "placeholder":
        bible, episode, short = build_manifests(out)
        outputs = [("demo", episode), ("short", short)]
    else:
        bible = _bible(SAMPLES / args.show / "show_bible.json")
        script = _bible(SAMPLES / args.show / "script.json")
        outputs = [(args.show, build_episode(bible, script, out))]
    for name, manifest in outputs:
        report = produce(bible, manifest, out / "public", out / f"{name}.mp4", concurrency=args.concurrency)
        print(json.dumps(report))


if __name__ == "__main__":
    main()
