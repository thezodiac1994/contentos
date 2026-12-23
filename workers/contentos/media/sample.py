"""Build the demo clip and one Short from the placeholder show.

PYTHONPATH=workers flock /tmp/contentos-heavy.lock python3 -m contentos.media.sample --out /tmp/sample
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .produce import produce, voice_scene
from .shorts import select_shorts, slice_short
from .models import Scene, SceneManifest, timed

ROOT = Path(__file__).resolve().parents[3]


def build_manifests(out: Path) -> tuple[dict, SceneManifest, SceneManifest]:
    bible = json.loads((ROOT / "shows/placeholder-show/show_bible.json").read_text(encoding="utf-8"))
    script = json.loads(Path(__file__).with_name("sample_script.json").read_text(encoding="utf-8"))
    public = out / "public"

    def voiced(no: int, data: dict) -> Scene:
        return voice_scene(Scene(scene_no=no, **data), bible, public)

    episode = timed(SceneManifest(
        video_id=script["video_id"],
        show_id=bible["show"]["id"],
        scenes=[voiced(i, s) for i, s in enumerate(script["scenes"], 1)],
    ))
    hook, payoff = voiced(101, script["short"]["hook"]), voiced(102, script["short"]["payoff"])
    reserve = sum(s.voice.duration_s + 0.6 for s in (hook, payoff))
    (best,) = select_shorts(episode, 1, reserve_s=reserve)
    return bible, episode, slice_short(episode, best, hook, payoff)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--concurrency", type=int, default=2)
    args = parser.parse_args()
    out = args.out.resolve()
    bible, episode, short = build_manifests(out)
    for name, manifest in (("demo", episode), ("short", short)):
        report = produce(bible, manifest, out / "public", out / f"{name}.mp4", concurrency=args.concurrency)
        print(json.dumps(report))


if __name__ == "__main__":
    main()
