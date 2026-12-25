"""Stage review-only repo paths for Drive sync (no Google deps)."""
from __future__ import annotations

import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CODE_SUBDIR = "contentos-code"

INCLUDE_PATHS: tuple[str, ...] = (
    "packages/remotion/src",
    "packages/contracts/schemas",
    "workers/contentos/router/tasks.py",
    "workers/contentos/router/router.py",
    "workers/contentos/pipeline/handlers.py",
    "workers/contentos/pipeline/gemini.py",
    "workers/contentos/pipeline/manifest.py",
    "workers/contentos/pipeline/diagrams.py",
    "workers/contentos/pipeline/critique.py",
    "workers/contentos/intake/service.py",
    "workers/contentos/quality/lint.py",
    "workers/contentos/quality/checks.py",
    "workers/contentos/quality/visual.py",
    "docs/gemini-video-review.md",
    "docs/gemini-sync-setup.md",
    "docs/gemini-rsi-loop.md",
    "docs/gemini-periodic-review.md",
    "STUDIO_STATE.md",
    "workers/contentos/quality/script_rsi.py",
)

DENY_NAMES = {".env", ".env.local", ".env.production"}


def stage_review_tree(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for rel in INCLUDE_PATHS:
        src = REPO / rel
        if not src.exists():
            continue
        if src.is_file():
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        else:
            for f in src.rglob("*"):
                if not f.is_file():
                    continue
                if any(p in f.parts for p in (".venv", "node_modules", "__pycache__", ".git")):
                    continue
                if f.name in DENY_NAMES:
                    continue
                out = dest / rel / f.relative_to(src)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, out)
    studio = REPO / "STUDIO_STATE.md"
    if studio.is_file():
        shutil.copy2(studio, dest / "STUDIO_STATE.md")
    return dest