"""Build a review-only tree from the repo and sync it to Google Drive (CI or manual).

Requires GDRIVE_SA_JSON and GDRIVE_FOLDER_ID.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gdrive_review import CODE_SUBDIR, code_folder_id, drive_service, folder_id, sync_tree

REPO = Path(__file__).resolve().parents[1]

# Review-relevant paths only (no data/, secrets, deps).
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
)

DENY_NAMES = {".env", ".env.local", ".env.production"}


def _should_skip(path: Path) -> bool:
    parts = set(path.parts)
    if parts & {".venv", "node_modules", "__pycache__", ".git", "data"}:
        return True
    if path.name in DENY_NAMES or path.suffix == ".pem":
        return True
    return False


def stage_review_tree(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for rel in INCLUDE_PATHS:
        src = REPO / rel
        if not src.exists():
            continue
        target = dest / rel
        if src.is_file():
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


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = stage_review_tree(Path(tmp) / CODE_SUBDIR)
        service = drive_service()
        remote = code_folder_id(service, folder_id())
        n = sync_tree(service, root, remote)
        print(f"synced {n} files to Drive folder …/{CODE_SUBDIR}")


if __name__ == "__main__":
    main()