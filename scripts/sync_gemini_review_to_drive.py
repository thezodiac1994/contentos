"""Build a review-only tree from the repo and sync it to Google Drive (CI or manual).

Requires GDRIVE_SA_JSON and GDRIVE_FOLDER_ID.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gemini_review_staging import stage_review_tree
from gdrive_review import CODE_SUBDIR, code_folder_id, drive_service, folder_id, sync_tree


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = stage_review_tree(Path(tmp) / CODE_SUBDIR)
        service = drive_service()
        remote = code_folder_id(service, folder_id())
        n = sync_tree(service, root, remote)
        print(f"synced {n} files to Drive folder …/{CODE_SUBDIR}")


if __name__ == "__main__":
    main()