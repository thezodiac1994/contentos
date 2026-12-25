# Gemini review: Google Drive + GitHub sync (one-time ~3 minutes)

This mirrors **review-only** code into a Google Drive folder on every push to `main`, and lets you upload a **`review_manifest.json`** (master path, scene script, timestamps) from your Windows machine after each render.

Drive layout:

| Path in folder | Contents |
|----------------|----------|
| `contentos-code/` | Remotion sources, schemas, prompt modules, review docs (overwritten in place) |
| `review_manifest.json` | Per-video bundle from `export_review_bundle.py` (you upload manually) |
| *(you)* master `.mp4` | Upload the file at `canonical_master_path` from the manifest for Gemini video review |

## 1. Create the Drive folder

1. In Google Drive, create a folder (e.g. `ContentOS Gemini Review`).
2. Open the folder; the URL is `https://drive.google.com/drive/folders/FOLDER_ID` — copy **FOLDER_ID**.

## 2. Service account (Google Cloud)

1. Go to [Google Cloud Console](https://console.cloud.google.com/) → create or pick a project.
2. **APIs & Services → Enable APIs** → enable **Google Drive API**.
3. **IAM & Admin → Service Accounts → Create** (name e.g. `contentos-gemini-sync`).
4. **Keys → Add key → JSON** — download the JSON file. **Do not commit it.**
5. Open the JSON; copy the `client_email` (e.g. `…@….iam.gserviceaccount.com`).

## 3. Share the folder with the service account

1. In Drive, open your review folder → **Share**.
2. Add the service account **email** as **Editor**.
3. Save.

## 4. GitHub secrets (repository)

In `gautam-shende/contentos` → **Settings → Secrets and variables → Actions**:

| Name | Value |
|------|--------|
| `GDRIVE_SA_JSON` | Entire contents of the service-account JSON file (one line is fine) |
| `GDRIVE_FOLDER_ID` | The folder ID from step 1 |

Optional **variable** (instead of secret): `GDRIVE_FOLDER_ID` works as either `secrets` or `vars` in the workflow; we use a **secret** by default.

## 5. Verify

1. Push to `main` (or **Actions → Sync Gemini review to Drive → Run workflow**).
2. In Drive, under `contentos-code/`, you should see `packages/remotion/src/`, `docs/gemini-video-review.md`, etc.
3. On Windows (with `DATABASE_URL` and local `data/`):

   ```powershell
   pip install google-api-python-client google-auth
   # Manifest only (no Google account yet):
   python scripts/export_review_bundle.py 877c549c-00ea-4eae-9abe-45ba483ae357 --local-only
   # After you download the service-account JSON from Google Cloud (e.g. Downloads\contentos-drive-sa.json):
   $env:GDRIVE_SA_JSON = Get-Content "$env:USERPROFILE\Downloads\contentos-drive-sa.json" -Raw
   $env:GDRIVE_FOLDER_ID = "paste-folder-id-from-drive-url"
   python scripts/export_review_bundle.py 877c549c-00ea-4eae-9abe-45ba483ae357
   ```

4. Upload manifest + master into the folder:

   **Manual (no service account):**

   ```powershell
   python scripts/export_review_bundle.py <video-id> --local-only
   .\scripts\open-review-files-for-drive.ps1
   ```

   Drag `review_manifest.json` and the selected MP4 into the browser Drive window.

   **Automatic (service account set):**

   ```powershell
   pip install google-api-python-client google-auth
   $env:GDRIVE_FOLDER_ID = "your-folder-id"
   $env:GDRIVE_SA_JSON = Get-Content path\to\sa.json -Raw
   python scripts/upload_review_to_drive.py
   ```

## 6. Give Gemini access

- **Drive**: attach the master video and mention `review_manifest.json` + `contentos-code/` in the folder.
- **GitHub**: connect `gautam-shende/contentos` (same content as sync; Drive is for reviewers who prefer a single folder).

## What never syncs

`.env`, credentials, `node_modules/`, `.venv/`, and `data/` (except paths **inside** `review_manifest.json` on your machine). The workflow only copies the paths listed in `scripts/sync_gemini_review_to_drive.py`.