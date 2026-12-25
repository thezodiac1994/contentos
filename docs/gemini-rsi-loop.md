# RSI loop (video quality compounds)

Gemini (or human) review → **scorecard** → **deterministic rules** → **regression tests** → next episode must beat the last.

## 1. Post-render audit (every finished master)

```powershell
python scripts/export_review_bundle.py <video-id> --local-only
python scripts/rsi_scorecard.py review_manifest.json --update-studio-state
```

`STUDIO_STATE.md` keeps a one-line scoreboard per episode (fault count, generic-template share, whoosh-at-start count, longest static hold).

## 2. Rules in code (before TTS / on Gemini paste)

`workers/contentos/quality/script_rsi.py` (`script_rsi@1`):

- Short compositions (**ColdOpen**, **ChapterCard**, **Outro**): estimated scene ≤ 8s.
- Other scenes: estimated ≤ 15s (word-count / `target_wpm`).
- **ComparisonTable**: ≥ 3 rows.
- No back-to-back identical `composition_id`.
- Generic templates (**DiagramBuild**, **ProcessSteps**, **ComparisonTable**): ≤ 50% of estimated runtime.
- No consecutive **whoosh** at scene start (`at_s` ≤ 0.5s).
- Banned meta-framing phrases (e.g. “title is the claim this video tests”).

Enforced in:

- `script_critique` via `_rules` (blocks judge pass-through).
- Gemini `/gemini` `scene_script` intake (`gemini.py`).

## 3. Golden negative fixture

`tests/quality/fixtures/pilot877_negative_snippet.json` — distilled mistakes from video `877c549c-00ea-4eae-9abe-45ba483ae357`.  
`tests/quality/test_script_rsi.py` — CI must keep rejecting this shape.

## 4. Drive + GitHub review

See `docs/gemini-video-review.md` and `docs/gemini-sync-setup.md`. Code mirror lands in Drive `contentos-code/` on push to `main`.

## 5. What still needs LLM passes (future)

- **Deletion-only critic** before TTS (strip non-factual / self-summary sentences).
- **Quantitative anchor** checker (numbers in narration ↔ citations ↔ props).
- Dedicated Remotion SVG primitives (bypass cutaway, blade path, etc.).

Track those as separate PRs; wire failures into `script_rsi` when they can be made deterministic.