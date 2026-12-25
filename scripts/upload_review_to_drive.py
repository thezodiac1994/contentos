"""Upload review_manifest.json and canonical master MP4 to the Gemini Drive folder.

Requires pip install google-api-python-client google-auth and:
  GDRIVE_SA_JSON, GDRIVE_FOLDER_ID

  python scripts/upload_review_to_drive.py
  python scripts/upload_review_to_drive.py path\to\review_manifest.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gdrive_review import drive_service, folder_id, upload_bytes, upload_file  # noqa: E402


def main() -> None:
    manifest_path = (
        Path(sys.argv[1]) if len(sys.argv) > 1 else Path("review_manifest.json")
    ).resolve()
    if not manifest_path.is_file():
        raise SystemExit(f"missing {manifest_path}; run export_review_bundle.py --local-only first")
    payload = manifest_path.read_bytes()
    service = drive_service()
    fid = folder_id()
    upload_bytes(service, fid, "review_manifest.json", payload)
    print("uploaded review_manifest.json")
    data = json.loads(payload)
    master = data.get("master") or {}
    path_s = master.get("canonical_master_path")
    if not path_s:
        raise SystemExit("manifest has no master.canonical_master_path")
    mp4 = Path(path_s)
    if not mp4.is_file():
        raise SystemExit(
            f"master MP4 not on disk: {mp4}\n"
            "Wait for render to finish, then: python diagnose_master.py <video-id> "
            "and re-run export_review_bundle.py --local-only"
        )
    name = f"{data.get('video_id', 'video')}_master.mp4"
    upload_file(service, fid, mp4, drive_name=name)
    print("uploaded", name, f"({mp4.stat().st_size // (1024*1024)} MiB)")


if __name__ == "__main__":
    main()