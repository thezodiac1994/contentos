# Windows production runbook

Lessons from the first long-form upload. Goal: **one correct master**, **real ElevenLabs audio**, **preflight → uploading** without hunting stale files.

## Before you start

```powershell
cd C:\Users\gauta\su_dreams\contentos
$env:Path = "$PWD\.venv\Scripts;" + $env:Path
# load .env → DATABASE_URL, CONTENTOS_DB_SCHEMA=contentos, ELEVENLABS_API_KEY, etc.
$env:CONTENTOS_TTS = "elevenlabs"
$env:CONTENTOS_ALIGNER = "whisperx"
$py = ".\.venv\Scripts\python.exe"
```

### PR6 live quality wiring (optional)

Set before `python -m contentos.pipeline.run` when you want deletion critic, SFX policy, `script_rsi@2`, and `judges_v2` on the real voicing/render/preflight path:

```powershell
$env:CONTENTOS_PIPELINE_WIRING = "1"
```

Export manifests for `eval_episode_delta.py` (includes estimated `max_static_hold_s` from props):

```powershell
$env:PYTHONPATH = "workers;."
python scripts/export_eval_manifest.py <video-id> --revision 17 -o out/eval/pilot_877_rev17.json
python scripts/export_eval_manifest.py <video-id> --latest -o out/eval/candidate.json
python scripts/eval_episode_delta.py --baseline out/eval/pilot_877_rev17.json --candidate out/eval/candidate.json
```

For a **script-only** candidate (no new ElevenLabs): run the worker through **scripting → script_critique** on a **new** queued video (or until `scenes` gains a higher `revision`), export `--latest`, run eval, then continue to voicing only if the delta passes.

## Watch progress

```powershell
.\scripts\watch-video.ps1 <video-id> -Watch 30
# or
python -m contentos.pipeline.status <video-id>
```

## Play the right files

| File | Meaning |
|------|---------|
| `data/objects/media/<id>/voice/*.wav` | Per-scene narration (spot-check ElevenLabs). |
| `data/objects/media/<id>/audio.m4a` | Full mix — should match what you want on YouTube. |
| `data/objects/masters/<sha>.mp4` | **Canonical master** (DB `master_object_key`). |
| `render/*.mp4` largest | Often **stale** — do not use for QC. |

```powershell
python diagnose_master.py <video-id>
# Then open the path under "PLAY THIS MASTER"
```

## Common recovery flows

### Stale ice-cream audio on MP4 but WAVs / audio.m4a are good

```powershell
python scripts/remaster_audio.py <video-id>
python -m contentos.pipeline.run --force-restart <video-id>
```

### Good audio.m4a, wrong mux on master

```powershell
python scripts/rerun_rendering.py <video-id>   # ok from uploading or preflight (bypasses guard)
python refresh_ledger.py <video-id>            # if hold:provenance lists missing Picture rows after Remotion pull
python -m contentos.pipeline.run --force-restart <video-id>
```

### Gazetteer preflight (Windows CRLF)

```powershell
python fix_gaz.py
```

### Hold after preflight (e.g. static shot)

- **Proper fix**: Remotion motion + re-render (`rerun_rendering.py`).  
- **Local E2E only**: `$env:CONTENTOS_MAX_STATIC_S = "40"` then `python clear_hold.py <id>` and run worker once.

```powershell
python clear_hold.py <video-id>
python -m contentos.pipeline.run --force-restart <video-id> --once
```

## Render fails with `FileNotFoundError` (WinError 2)

The worker shells out to **pnpm**, **node**, and **ffmpeg**. In the same PowerShell you use for the worker:

```powershell
Get-Command node, pnpm, ffmpeg
cd packages\remotion; pnpm exec remotion browser ensure
```

Install anything missing (`winget install OpenJS.NodeJS.LTS`, `ffmpeg`, `npm i -g pnpm`), reopen the terminal, `pnpm install` at repo root.

## YouTube upload

Set `CONTENTOS_YT_CLIENT_SECRETS`, then see `docs/youtube-setup.md`. With secrets unset, videos correctly stop in **`uploading`**.

## Reducing friction (roadmap)

| Pain on first upload | Mitigation now | Later in product |
|----------------------|----------------|------------------|
| Opened wrong MP4 | `diagnose_master.py` + this doc | `status` prints `masters/` open path |
| PowerShell ate `python -c` | Use `*.py` helpers in repo root/scripts | Single `scripts/windows.ps1` menu |
| CRLF gazetteer | `fix_gaz.py`, `.gitattributes` | CI check on SHA |
| Static scene hold | Remotion `ComparisonTable` fix on branch | Word-timed motion by default |
| Gemini only for 2 steps | `docs/gemini-video-review.md` | Optional beat-sheet + validators |

## Helper scripts (branch `cursor/windows-gazetteer-scripts-5b1b`)

`fix_gaz.py`, `clear_hold.py`, `diagnose_master.py`, `audit_master.py`, `scene_at_time.py`,  
`scripts/remaster_audio.py`, `scripts/rerun_rendering.py`, `scripts/watch-video.ps1`