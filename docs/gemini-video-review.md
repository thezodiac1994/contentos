# Gemini video review (Drive + GitHub)

Use Gemini with **Google Drive** (master MP4) and optionally the **GitHub** connector (`gautam-shende/contentos`) for creative review and code-grounded fixes. This is **outside** the production worker: nothing runs automatically until you act on notes.

**Automated code mirror:** pushes to `main` sync review-relevant sources into your Drive folder (`contentos-code/`). One-time setup: `docs/gemini-sync-setup.md`. Per-video context: `python scripts/export_review_bundle.py <video-id>`.

## What to upload

1. Resolve the canonical master (not the largest file under `render/`):

   ```powershell
   python diagnose_master.py <video-id>
   ```

2. Upload to Drive, e.g. `ContentOS Reviews/<video-id>/master.mp4`  
   Path on disk: `data/objects/masters/<hash>.mp4` (printed by `diagnose_master.py`).

3. Optional: export a one-page scene list for Gemini:

   ```powershell
   python scene_at_time.py <video-id> 1   # then use list_scenes if you added it
   ```

## Review prompt (attach video in Gemini)

```text
Review this long-form draft for DesignMargins (engineering documentary).

Return:
1. Hook (0:00–0:30): score 1–10; does the opening deliver the title promise?
2. Repetition: timestamps + quoted phrases where ideas or wording repeat.
3. Visuals: timestamps where the frame is static/slide-like (>5s); describe what is on screen.
4. Pacing: rushed or dead sections; awkward scene changes.
5. On-screen vs voiceover: where text only repeats narration (should be labels/figures only).
6. Top 5 fixes (ordered): script vs Remotion composition vs re-master/re-mux.
7. Would you keep watching at 2:00 and at 10:00?

We only use Remotion compositions defined in ContentOS (no stock B-roll).
```

Follow-up with GitHub connected:

```text
Map visual issues to composition_id values in contentos (ComparisonTable, AnimatedChart, etc.)
and name files under packages/remotion/src/scenes.tsx or workers/contentos/router/tasks.py to change.
```

## Feeding results back

| Finding | Action |
|---------|--------|
| Script / repetition | Next video: pause channel → `/gemini` → paste `scene_script` (or `packaging_ideas`). |
| Long static scenes | Remotion change + `python scripts/rerun_rendering.py <id>` + worker. |
| Hook / packaging | Gemini packet or calibrate judges (`README` § Labelling). |
| Wrong audio on master | `python scripts/remaster_audio.py <id>` then worker (see windows runbook). |

## Compare with factory checks

- **Gemini**: watchability, repetition, creative quality.  
- **Preflight**: loudness, static-shot audit (`CONTENTOS_MAX_STATIC_S`), provenance, maps, brand linter.

Both can disagree; treat Gemini as advisory unless you add automated gates later.