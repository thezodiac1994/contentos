BEGIN;
-- Voice clips are labelled and calibrated like the other judged checks (spec 8.2).
ALTER TYPE critique_kind ADD VALUE IF NOT EXISTS 'voice';

-- Synthetic fixtures must never count towards a critic's right to block.
ALTER TABLE gold_examples
  ADD COLUMN is_synthetic boolean NOT NULL DEFAULT false,
  ADD COLUMN content_sha256 char(64);

-- Model calls made outside a video (calibration) are checkpointed like any other.
ALTER TABLE job_steps ALTER COLUMN video_id DROP NOT NULL;
ALTER TABLE job_steps DROP CONSTRAINT job_steps_video_id_step_input_hash_key;
ALTER TABLE job_steps ADD CONSTRAINT job_steps_video_step_input_key
  UNIQUE NULLS NOT DISTINCT (video_id, step, input_hash);
COMMIT;
