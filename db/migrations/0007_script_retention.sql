BEGIN;
-- Last Gemini (or pipeline) script accepted for this video, independent of the packet input hash.
ALTER TABLE videos ADD COLUMN last_accepted_script jsonb;
-- Set when a person taps Approve on a quality-floor hold. Critique still records; the gate does not block.
ALTER TABLE videos ADD COLUMN quality_floor_approved_at timestamptz;

CREATE OR REPLACE FUNCTION guard_video() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ch channels; rev int;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.state <> 'queued' OR NEW.privacy <> 'not_uploaded' THEN
      RAISE EXCEPTION 'videos start queued and not uploaded' USING ERRCODE = 'CO005';
    END IF;
    RETURN NEW;
  END IF;

  IF NEW.state IS DISTINCT FROM OLD.state THEN
    IF NEW.state = 'killed' THEN
      IF OLD.state IN ('published','measured','killed') THEN
        RAISE EXCEPTION 'cannot kill a % video', OLD.state USING ERRCODE = 'CO005';
      END IF;
    ELSE
      IF OLD.hold IS NOT NULL OR NEW.hold IS NOT NULL THEN
        RAISE EXCEPTION 'video is held by breaker %', COALESCE(OLD.hold, NEW.hold) USING ERRCODE = 'CO005';
      END IF;
      IF NOT EXISTS (SELECT 1 FROM state_transitions t WHERE t.from_state = OLD.state
                     AND t.to_state = NEW.state AND NEW.kind = ANY (t.kinds)) THEN
        RAISE EXCEPTION 'illegal transition % -> % for %', OLD.state, NEW.state, NEW.kind USING ERRCODE = 'CO005';
      END IF;
    END IF;
    IF OLD.state = 'packaging_critique' AND NEW.state IN ('scripting','mastering') THEN
      SELECT max(revision) INTO rev FROM packaging_variants WHERE video_id = NEW.id;
      IF (SELECT count(*) FROM packaging_variants WHERE video_id = NEW.id AND revision = rev) <> 3
         OR NOT EXISTS (SELECT 1 FROM packaging_variants WHERE video_id = NEW.id AND revision = rev AND is_selected) THEN
        RAISE EXCEPTION 'packaging gate not met' USING ERRCODE = 'CO005';
      END IF;
      IF NEW.quality_floor_approved_at IS NULL THEN
        IF NOT critique_passed(NEW.id,'packaging') THEN
          RAISE EXCEPTION 'packaging gate not met' USING ERRCODE = 'CO005';
        END IF;
        IF NEW.state = 'scripting' AND NOT critic_ok(NEW.id,'uniqueness') THEN
          RAISE EXCEPTION 'uniqueness gate not met' USING ERRCODE = 'CO005';
        END IF;
      END IF;
    END IF;
    IF NEW.state = 'voicing' AND OLD.state = 'script_critique'
       AND NEW.quality_floor_approved_at IS NULL
       AND NOT (critique_passed(NEW.id,'script')
         AND critique_passed(NEW.id,'hook_alignment') AND critique_passed(NEW.id,'originality')
         AND critic_ok(NEW.id,'naturalness') AND critic_ok(NEW.id,'grip')) THEN
      RAISE EXCEPTION 'script gate not met' USING ERRCODE = 'CO005';
    END IF;
    IF NEW.state IN ('rendering','uploading') THEN
      PERFORM assert_provenance(NEW.id);
    END IF;
    IF NEW.state = 'uploading' AND NOT (gate_passed(NEW.id,'brand_safety') AND gate_passed(NEW.id,'preflight')
         AND NEW.master_sha256 IS NOT NULL) THEN
      RAISE EXCEPTION 'pre-flight or brand-safety gate not met' USING ERRCODE = 'CO005';
    END IF;
    IF NEW.state IN ('processing','soaking','ready') AND NEW.privacy <> 'unlisted' THEN
      RAISE EXCEPTION 'state % requires an unlisted upload', NEW.state USING ERRCODE = 'CO003';
    END IF;
    IF NEW.state = 'published' AND NEW.privacy <> 'public' THEN
      RAISE EXCEPTION 'published requires public privacy' USING ERRCODE = 'CO003';
    END IF;
    NEW.state_version := OLD.state_version + 1;
  END IF;

  IF NEW.privacy IS DISTINCT FROM OLD.privacy THEN
    IF OLD.privacy = 'not_uploaded' AND NEW.privacy <> 'unlisted' THEN
      RAISE EXCEPTION 'first privacy must be unlisted, not %', NEW.privacy USING ERRCODE = 'CO003';
    END IF;
    IF NEW.privacy = 'public' THEN
      SELECT * INTO ch FROM channels WHERE id = NEW.channel_id;
      IF OLD.privacy <> 'unlisted' OR OLD.state <> 'ready' OR NEW.state <> 'published' OR OLD.hold IS NOT NULL
         OR NEW.soak_until IS NULL OR NEW.soak_until > now()
         OR NEW.publish_slot_at IS NULL OR NEW.publish_slot_at > now()
         OR NOT gate_passed(NEW.id,'soak_gate')
         OR EXISTS (SELECT 1 FROM soak_checks WHERE video_id = NEW.id AND result = 'adverse' AND resolved_at IS NULL)
         OR ch.autopilot = 'paused'
         OR (NEW.is_warmup AND ch.autopilot = 'safe_launch_mode' AND NEW.human_approved_at IS NULL) THEN
        RAISE EXCEPTION 'publish preconditions not met' USING ERRCODE = 'CO003';
      END IF;
      PERFORM assert_provenance(NEW.id);
      PERFORM assert_no_incident();
    END IF;
    IF NEW.privacy = 'not_uploaded' THEN
      RAISE EXCEPTION 'an upload cannot be un-recorded' USING ERRCODE = 'CO003';
    END IF;
  END IF;
  NEW.updated_at := now();
  RETURN NEW;
END $$;

DO $$ BEGIN
  EXECUTE format('ALTER FUNCTION guard_video() SET search_path = %s', current_setting('search_path'));
END $$;
COMMIT;
