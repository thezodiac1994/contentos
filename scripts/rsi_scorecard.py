"""Print RSI scorecard JSON from review_manifest.json (post-render audit).

    python scripts/rsi_scorecard.py review_manifest.json
    python scripts/rsi_scorecard.py review_manifest.json --update-studio-state
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "workers"))

from contentos.quality import script_rsi  # noqa: E402


def _git_head() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, text=True).strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _format_static_cell(card: dict[str, Any]) -> str:
    if err := card.get("static_duration_error"):
        return f"ERROR ({err})"
    val = card.get("longest_static_s")
    return f"{val}s" if val is not None else "—"


def format_studio_row(card: dict[str, Any]) -> str:
    """Format one STUDIO_STATE.md scoreboard row from a scorecard dict."""
    return (
        f"| {str(card.get('video_id') or '?')[:8]}… | {str(card.get('scored_at') or '')[:10]} | "
        f"{card.get('git_commit', 'unknown')} | faults {card['rsi_rule_fault_count']} | "
        f"generic {card['generic_template_share']:.0%} | "
        f"whoosh@{card['whoosh_at_start_count']} | "
        f"sfx_rep {card.get('consecutive_sfx_repeat_count', 0)} | "
        f"static {_format_static_cell(card)} |"
    )


def main() -> None:
    argv = sys.argv[1:]
    update = False
    if "--update-studio-state" in argv:
        update = True
        argv = [a for a in argv if a != "--update-studio-state"]
    path = Path(argv[0] if argv else "review_manifest.json").resolve()
    manifest = json.loads(path.read_text(encoding="utf-8"))
    scenes = manifest.get("scene_script", {}).get("scenes") or manifest.get("scenes") or []
    wrapper = {
        "video_id": manifest.get("video_id"),
        "revision": manifest.get("scene_script", {}).get("revision"),
        "scenes": scenes,
        "thesis": manifest.get("scene_script", {}).get("thesis", ""),
        "baseline_bars": manifest.get("baseline_bars") or {},
    }
    static_s = None
    static_error: str | None = None
    master = (manifest.get("master") or {}).get("canonical_master_path")
    if master and Path(master).is_file():
        try:
            static_s = round(script_rsi.longest_static_s_from_file(Path(master)), 2)
        except RuntimeError as exc:
            static_error = str(exc)
            print(f"longest_static_s_from_file failed: {static_error}", file=sys.stderr)
    card = script_rsi.scorecard_from_manifest(wrapper, target_wpm=160, master_static_s=static_s)
    if static_error is not None:
        card["static_duration_error"] = static_error
    card["git_commit"] = _git_head()
    card["scored_at"] = datetime.now(UTC).isoformat()
    print(json.dumps(card, indent=2))
    if update:
        studio = REPO / "STUDIO_STATE.md"
        line = format_studio_row(card)
        if not studio.is_file():
            studio.write_text(
                "# STUDIO_STATE\n\nEpisode RSI scoreboard (append after each render audit).\n\n"
                "| video | date | commit | rsi faults | generic % | whoosh@0 | sfx repeats | static s |\n"
                "|---|---|---|---:|---:|---:|---:|---:|\n",
                encoding="utf-8",
            )
        with studio.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        print("appended row to", studio, file=sys.stderr)


if __name__ == "__main__":
    main()
