BEGIN;
-- What was voiced for a scene: {audio_path, duration_s, words}, as in the scene manifest contract.
-- (0003 is the YouTube uploader's.)
ALTER TABLE scenes ADD COLUMN voice jsonb;
ALTER TABLE scenes ADD COLUMN sfx jsonb;   -- [{name, at_s}]; NULL lets the mixer place its default cues
COMMIT;
