# Periodic Gemini pipeline review

Use Gemini for **creative + architecture critique**; use **CI + `script_rsi`** to lock wins into code.

## What must exist

| Channel | What Gemini sees |
|---------|------------------|
| **Google Drive** `10YIWq6e3Y0OdP2TIGKWRA4dqQxAZb-pU` | `contentos-code/` (auto), `review_manifest.json`, master MP4 (you upload) |
| **GitHub** `gautam-shende/contentos` | Full repo (enable Gemini GitHub extension) |

Drive code sync: GitHub Actions **Sync Gemini review to Drive** (on every qualifying push to `main`, weekly cron, or **Run workflow**).

Setup once: `docs/gemini-sync-setup.md` (service account + `GDRIVE_SA_JSON`, `GDRIVE_FOLDER_ID` secrets).

## Publish from your machine (mirror Origin → GitHub)

Origin (`origin.cursor.com`) is already on **`main`** with the latest RSI work. Mirror to GitHub:

```powershell
cd C:\Users\gauta\su_dreams\contentos
git pull origin main
git remote add github https://github.com/gautam-shende/contentos.git   # once
git push -u github main
```

If push says **repository not found**, create an empty repo `contentos` on GitHub first, then push again.

After secrets are set on **GitHub** (not Origin): **Actions → Sync Gemini review to Drive → Run workflow** once. Confirm `contentos-code/` appears in the Drive folder.

## Cadence (suggested)

| When | You | Gemini |
|------|-----|--------|
| After each **finished master** | `export_review_bundle.py --local-only`, upload manifest + MP4 | Video + manifest review (`docs/gemini-video-review.md`) |
| After each **`main` push** you care about | `git push github main`; optional workflow run | Skim `contentos-code/` or GitHub diff; focus on pipeline/RSI |
| **Weekly** (cron sync) | — | Re-read `workers/contentos/quality/script_rsi.py`, `docs/gemini-rsi-loop.md`; suggest next deterministic rules |

## Prompt for pipeline-only review (no new video)

```text
Read contentos-code/ in Drive (or gautam-shende/contentos on GitHub).
Focus: workers/contentos/pipeline/, workers/contentos/quality/script_rsi.py,
docs/gemini-rsi-loop.md.

What RSI rules are still missing? What should become code vs an LLM critic pass?
Propose at most 3 concrete PRs (files + behavior), no vapor.
```

Log outcomes in `STUDIO_STATE.md` or a GitHub issue; implement in Cursor, extend `pilot877_negative_snippet` when a bug repeats.