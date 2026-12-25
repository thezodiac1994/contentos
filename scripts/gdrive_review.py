"""Google Drive helpers for Gemini review sync (service account; no credentials in repo)."""
from __future__ import annotations

import io
import json
import mimetypes
import os
from pathlib import Path

from gemini_review_staging import CODE_SUBDIR

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseUpload

SCOPES = ("https://www.googleapis.com/auth/drive.file",)
FOLDER_MIME = "application/vnd.google-apps.folder"
MANIFEST_NAME = "review_manifest.json"


def _credentials():
    raw = os.environ.get("GDRIVE_SA_JSON", "").strip()
    if not raw:
        raise SystemExit("GDRIVE_SA_JSON is not set")
    info = json.loads(raw)
    return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)


def drive_service():
    return build("drive", "v3", credentials=_credentials(), cache_discovery=False)


def folder_id() -> str:
    fid = os.environ.get("GDRIVE_FOLDER_ID", "").strip()
    if not fid:
        raise SystemExit("GDRIVE_FOLDER_ID is not set")
    return fid


def _list_children(service, parent_id: str) -> list[dict]:
    items: list[dict] = []
    token = None
    q = f"'{parent_id}' in parents and trashed = false"
    while True:
        resp = (
            service.files()
            .list(
                q=q,
                spaces="drive",
                fields="nextPageToken, files(id, name, mimeType)",
                pageToken=token,
                pageSize=200,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        items.extend(resp.get("files", []))
        token = resp.get("nextPageToken")
        if not token:
            break
    return items


def _child_folder_id(service, parent_id: str, name: str) -> str | None:
    for item in _list_children(service, parent_id):
        if item["name"] == name and item.get("mimeType") == FOLDER_MIME:
            return item["id"]
    return None


def _child_file_id(service, parent_id: str, name: str) -> str | None:
    for item in _list_children(service, parent_id):
        if item["name"] == name and item.get("mimeType") != FOLDER_MIME:
            return item["id"]
    return None


def ensure_folder(service, parent_id: str, name: str, cache: dict[tuple[str, str], str]) -> str:
    key = (parent_id, name)
    if key in cache:
        return cache[key]
    existing = _child_folder_id(service, parent_id, name)
    if existing:
        cache[key] = existing
        return existing
    meta = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]}
    created = service.files().create(body=meta, fields="id", supportsAllDrives=True).execute()
    fid = created["id"]
    cache[key] = fid
    return fid


def upload_file(
    service,
    parent_id: str,
    local_path: Path,
    *,
    drive_name: str | None = None,
) -> str:
    name = drive_name or local_path.name
    mime, _ = mimetypes.guess_type(str(local_path))
    mime = mime or "application/octet-stream"
    file_id = _child_file_id(service, parent_id, name)
    media = MediaFileUpload(str(local_path), mimetype=mime, resumable=True)
    if file_id:
        return (
            service.files()
            .update(fileId=file_id, media_body=media, supportsAllDrives=True)
            .execute()["id"]
        )
    meta = {"name": name, "parents": [parent_id]}
    return (
        service.files()
        .create(body=meta, media_body=media, fields="id", supportsAllDrives=True)
        .execute()["id"]
    )


def upload_bytes(service, parent_id: str, name: str, data: bytes, mime: str = "application/json") -> str:
    file_id = _child_file_id(service, parent_id, name)
    buf = io.BytesIO(data)
    media = MediaIoBaseUpload(buf, mimetype=mime, resumable=True)
    if file_id:
        return (
            service.files()
            .update(fileId=file_id, media_body=media, supportsAllDrives=True)
            .execute()["id"]
        )
    meta = {"name": name, "parents": [parent_id]}
    return (
        service.files()
        .create(body=meta, media_body=media, fields="id", supportsAllDrives=True)
        .execute()["id"]
    )


def sync_tree(service, local_root: Path, remote_folder_id: str) -> int:
    """Mirror local_root under remote_folder_id; update files in place by name within each folder."""
    local_root = local_root.resolve()
    if not local_root.is_dir():
        raise SystemExit(f"sync root missing: {local_root}")
    cache: dict[tuple[str, str], str] = {}
    count = 0
    for path in sorted(local_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(local_root)
        parent = remote_folder_id
        for part in rel.parts[:-1]:
            parent = ensure_folder(service, parent, part, cache)
        upload_file(service, parent, path)
        count += 1
    return count


def code_folder_id(service, root_folder_id: str) -> str:
    cache: dict[tuple[str, str], str] = {}
    return ensure_folder(service, root_folder_id, CODE_SUBDIR, cache)