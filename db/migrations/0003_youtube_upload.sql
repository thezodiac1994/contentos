BEGIN;
-- session_opened_at staggers uploads. final_chunk_sent_at is written before the request carrying the last
-- byte: while it is NULL, YouTube cannot have created a video from the attempt.
ALTER TABLE upload_attempts
  ADD COLUMN session_opened_at timestamptz,
  ADD COLUMN final_chunk_sent_at timestamptz;

-- uploadLimitExceeded is a per-channel limit YouTube does not publish.
CREATE TABLE youtube_upload_blocks (
  channel_id uuid PRIMARY KEY REFERENCES channels(id) ON DELETE CASCADE,
  blocked_until timestamptz NOT NULL,
  reason text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE youtube_upload_blocks ENABLE ROW LEVEL SECURITY;
COMMIT;
