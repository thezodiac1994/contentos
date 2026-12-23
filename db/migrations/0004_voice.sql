BEGIN;
-- What was voiced for a scene: {audio_path, duration_s, words}, as in the scene manifest contract.
-- (0003 is the YouTube uploader's.)
ALTER TABLE scenes ADD COLUMN voice jsonb;
ALTER TABLE scenes ADD COLUMN sfx jsonb;   -- [{name, at_s}]; NULL lets the mixer place its default cues
-- Set when a person raises a cap, so a restarting worker does not lower it to the profile's again.
ALTER TABLE spend_caps ADD COLUMN raised_at timestamptz;
COMMIT;
