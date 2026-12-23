-- PostgreSQL 15+ (Supabase-compatible). Error codes: CO001 spend, CO002 provenance,
-- CO003 unlisted-first, CO004 quota, CO005 illegal transition, CO006 phone slots,
-- CO007 policy incident freeze.
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;

-- ENUMS -----------------------------------------------------------------------
CREATE TYPE channel_track    AS ENUM ('niche','trends');
CREATE TYPE slot_status      AS ENUM ('unverified_shorts_lab','phone_verified_incubator','graduated_flagship','archived');
CREATE TYPE feature_access   AS ENUM ('standard','intermediate','advanced');
CREATE TYPE autopilot_mode   AS ENUM ('full_autopilot','safe_launch_mode','paused');
CREATE TYPE video_kind       AS ENUM ('long_form','derivative_short','trending_short');
CREATE TYPE video_state      AS ENUM ('queued','packaging','packaging_critique','scripting','script_critique',
  'voicing','mastering','provenance_check','rendering','preflight','uploading','processing','soaking',
  'ready','published','measured','killed');
CREATE TYPE privacy_state    AS ENUM ('not_uploaded','unlisted','public','private');
CREATE TYPE breaker_code     AS ENUM ('provenance','brand_safety_or_claim','spend_cap','quality_floor','structural_approval');
CREATE TYPE asset_source     AS ENUM ('code_rendered','youtube_audio_library','cc0_verified','commercial_licensed','original_ai_generated');
CREATE TYPE asset_status     AS ENUM ('pending','verified','rejected','revoked');
CREATE TYPE critique_kind    AS ENUM ('packaging','script','hook_alignment','originality',
  'uniqueness','naturalness','grip');
CREATE TYPE provider_tier    AS ENUM ('tier0','gemini_async_bridge','tier1','tier2','tts','image');
CREATE TYPE ledger_status    AS ENUM ('reserved','settled','released');
CREATE TYPE spend_period     AS ENUM ('video','day','month');
CREATE TYPE quota_bucket     AS ENUM ('videos_insert','search_list','general','videos_batch_get_stats');
CREATE TYPE work_status      AS ENUM ('pending','running','succeeded','failed');
CREATE TYPE render_kind      AS ENUM ('scene','full','short_slice','thumbnail','audio_master');
CREATE TYPE audit_gate       AS ENUM ('brand_safety','preflight','soak_gate');
CREATE TYPE audit_verdict    AS ENUM ('pass','fail');
CREATE TYPE evidence_level   AS ENUM ('api_only','api_and_mailbox','human_attested');
CREATE TYPE soak_signal      AS ENUM ('api_status','region_block','age_restriction','claim_email','studio_attestation','acr_fingerprint','revenue_sentinel');
CREATE TYPE signal_result    AS ENUM ('clear','adverse','unavailable');
CREATE TYPE upload_status    AS ENUM ('intent','session_open','uploaded','abandoned');
CREATE TYPE alert_status     AS ENUM ('open','actioned','expired');
CREATE TYPE series_status    AS ENUM ('testing','scaling','steady','retired');
CREATE TYPE outcome_label    AS ENUM ('takeoff','normal','flat');
CREATE TYPE critic_role      AS ENUM ('advisory','gating','retired');
CREATE TYPE incident_kind    AS ENUM ('scheduled_takedown','warning','community_strike','copyright_strike','monetization_suspended','termination');
CREATE TYPE mutation_scope   AS ENUM ('micro','structural');
CREATE TYPE mutation_status  AS ENUM ('proposed','applied','rolled_back','rejected');

-- CHANNELS, SHOW BIBLES, NICHES -------------------------------------------------
CREATE TABLE phone_slot_groups (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  label text NOT NULL UNIQUE,
  phone_last4 char(4) NOT NULL CHECK (phone_last4 ~ '^[0-9]{4}$')
);

CREATE TABLE niche_audits (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  niche text NOT NULL,
  audit_date date NOT NULL DEFAULT current_date,
  breakout_score numeric(5,2) NOT NULL CHECK (breakout_score BETWEEN 0 AND 100),
  midroll_fit_score numeric(5,2) NOT NULL CHECK (midroll_fit_score BETWEEN 0 AND 100),
  code_visual_fit_score numeric(5,2) NOT NULL CHECK (code_visual_fit_score BETWEEN 0 AND 100),
  runway_topics int NOT NULL CHECK (runway_topics >= 0),
  policy_risk_score numeric(5,2) NOT NULL CHECK (policy_risk_score BETWEEN 0 AND 100),
  total_score numeric(5,2) NOT NULL,
  is_sensitive_topic boolean NOT NULL DEFAULT false,   -- health, legal, finance, politics
  verdict text NOT NULL CHECK (verdict IN ('launch','watch','reject')),
  evidence jsonb NOT NULL DEFAULT '{}',
  api_data_expires_at timestamptz NOT NULL DEFAULT now() + interval '30 days',  -- YouTube policy III.E.4.d
  UNIQUE (niche, audit_date),
  CHECK (verdict <> 'launch' OR (runway_topics >= 50 AND NOT is_sensitive_topic))
);

CREATE TABLE channels (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  brand_name text NOT NULL UNIQUE,
  youtube_channel_id text UNIQUE CHECK (youtube_channel_id LIKE 'UC%'),
  track channel_track NOT NULL,
  niche_audit_id uuid REFERENCES niche_audits(id),
  slot slot_status NOT NULL DEFAULT 'unverified_shorts_lab',
  phone_slot_group_id uuid REFERENCES phone_slot_groups(id),
  phone_verified_at timestamptz,
  features feature_access NOT NULL DEFAULT 'standard',
  is_ypp_member boolean NOT NULL DEFAULT false,
  autopilot autopilot_mode NOT NULL DEFAULT 'safe_launch_mode',
  autopilot_consent_at timestamptz,                    -- express consent to automated uploads (policy III.E.3)
  warmup_total int NOT NULL DEFAULT 5 CHECK (warmup_total >= 0),
  max_uploads_per_day int NOT NULL DEFAULT 1 CHECK (max_uploads_per_day BETWEEN 1 AND 6),
  soak_hours numeric(4,1) NOT NULL DEFAULT 24 CHECK (soak_hours BETWEEN 2 AND 72),
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (slot = 'unverified_shorts_lab' OR slot = 'archived' OR (phone_slot_group_id IS NOT NULL AND phone_verified_at IS NOT NULL)),
  CHECK (autopilot = 'paused' OR youtube_channel_id IS NULL OR autopilot_consent_at IS NOT NULL)
);

CREATE TABLE oauth_credentials (
  channel_id uuid PRIMARY KEY REFERENCES channels(id) ON DELETE CASCADE,
  google_account text NOT NULL,
  refresh_token_enc bytea NOT NULL,                    -- AES-256-GCM, key outside the database
  key_id text NOT NULL,
  scopes text[] NOT NULL,
  is_healthy boolean NOT NULL DEFAULT true,
  authorization_verified_at timestamptz NOT NULL DEFAULT now(),  -- must be under 30 days old
  last_error text
);

CREATE TABLE show_bibles (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  channel_id uuid NOT NULL UNIQUE REFERENCES channels(id) ON DELETE CASCADE,
  active_version_id uuid
);
CREATE TABLE show_bible_versions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  show_bible_id uuid NOT NULL REFERENCES show_bibles(id) ON DELETE CASCADE,
  version int NOT NULL CHECK (version > 0),
  bible jsonb NOT NULL CHECK (bible ?& ARRAY['voice_id','target_wpm','palette','typography','motifs','persona','music_stems','visual_template']),
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (show_bible_id, version),
  UNIQUE (show_bible_id, id)
);
ALTER TABLE show_bibles ADD FOREIGN KEY (id, active_version_id)
  REFERENCES show_bible_versions (show_bible_id, id) DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE series (                                  -- a repeatable show idea; the unit that wins or loses
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  channel_id uuid NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  name text NOT NULL,
  premise text NOT NULL,
  status series_status NOT NULL DEFAULT 'testing',
  test_episodes int NOT NULL DEFAULT 6 CHECK (test_episodes >= 4),
  retired_reason text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (channel_id, name),
  UNIQUE (channel_id, id),
  CHECK (status <> 'retired' OR retired_reason IS NOT NULL)
);

CREATE TABLE topics (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  channel_id uuid NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  headline text NOT NULL,
  dedupe_hash text NOT NULL,
  embedding vector(384),
  velocity_score numeric(8,2),
  sources jsonb NOT NULL DEFAULT '[]',
  status text NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate','selected','used','discarded')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (channel_id, dedupe_hash)
);
CREATE INDEX topics_pick_idx ON topics (channel_id, status, velocity_score DESC);

-- PROVENANCE ----------------------------------------------------------------------
CREATE TABLE asset_provenance (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_type asset_source NOT NULL,
  title text NOT NULL,
  object_key text NOT NULL,
  sha256 char(64) NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  license_url text,
  receipt_object_key text,
  attribution_text text NOT NULL CHECK (length(attribution_text) > 0),
  license_expires_at timestamptz,
  generator_ref text,                                  -- git commit + composition id
  ai_provider text,
  ai_model text,
  is_photorealistic boolean NOT NULL DEFAULT false,
  status asset_status NOT NULL DEFAULT 'pending',
  verified_by text,
  verified_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT verified_needs_evidence CHECK (status <> 'verified' OR (
    verified_by IS NOT NULL AND verified_at IS NOT NULL AND CASE source_type
      WHEN 'code_rendered'         THEN generator_ref IS NOT NULL
      WHEN 'youtube_audio_library' THEN license_url IS NOT NULL
      WHEN 'cc0_verified'          THEN license_url IS NOT NULL AND receipt_object_key IS NOT NULL
      WHEN 'commercial_licensed'   THEN license_url IS NOT NULL AND receipt_object_key IS NOT NULL
      WHEN 'original_ai_generated' THEN ai_provider IS NOT NULL AND ai_model IS NOT NULL AND license_url IS NOT NULL
    END))
);

-- VIDEOS ----------------------------------------------------------------------------
CREATE TABLE videos (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  idempotency_key text NOT NULL UNIQUE,                -- channel:topic:kind:sequence
  channel_id uuid NOT NULL REFERENCES channels(id),
  topic_id uuid REFERENCES topics(id),
  series_id uuid,
  parent_video_id uuid REFERENCES videos(id),
  replaces_video_id uuid REFERENCES videos(id),        -- YouTube cannot swap a file; a fix is a new row
  show_bible_version_id uuid NOT NULL REFERENCES show_bible_versions(id),
  kind video_kind NOT NULL,
  state video_state NOT NULL DEFAULT 'queued',
  state_version int NOT NULL DEFAULT 0,
  hold breaker_code,                                   -- overlay: resume returns to the same state
  hold_reason text,
  lease_owner text,
  lease_expires_at timestamptz,
  title text CHECK (length(title) <= 100 AND title !~ '[<>]'),
  description text,
  has_paid_placement boolean NOT NULL DEFAULT false,
  brand_partner_channel_id text,
  contains_synthetic_media boolean NOT NULL DEFAULT true,
  is_warmup boolean NOT NULL DEFAULT false,
  human_approved_at timestamptz,
  script_embedding vector(384),                        -- originality: compared with the channel's last 50
  master_object_key text,
  master_sha256 char(64),
  duration_s numeric(7,2) CHECK (duration_s > 0),
  youtube_video_id text UNIQUE,
  privacy privacy_state NOT NULL DEFAULT 'not_uploaded',
  soak_until timestamptz,
  publish_slot_at timestamptz,
  published_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (channel_id, series_id) REFERENCES series (channel_id, id),
  CHECK (kind <> 'long_form' OR series_id IS NOT NULL),
  CHECK ((kind = 'derivative_short') = (parent_video_id IS NOT NULL)),
  CHECK ((privacy = 'not_uploaded') = (youtube_video_id IS NULL)),
  CHECK (brand_partner_channel_id IS NULL OR has_paid_placement),
  CHECK (kind = 'long_form' OR duration_s IS NULL OR duration_s <= 180),
  CHECK (privacy <> 'public' OR published_at IS NOT NULL)
);
CREATE INDEX videos_claim_idx   ON videos (state, lease_expires_at) WHERE hold IS NULL;
CREATE INDEX videos_channel_idx ON videos (channel_id, created_at DESC);
CREATE INDEX videos_soak_idx    ON videos (soak_until) WHERE state = 'soaking';
CREATE INDEX videos_held_idx    ON videos (hold) WHERE hold IS NOT NULL;

CREATE TABLE state_transitions (                       -- data, not code: the only legal moves
  from_state video_state NOT NULL,
  to_state video_state NOT NULL,
  kinds video_kind[] NOT NULL DEFAULT '{long_form,derivative_short,trending_short}',
  PRIMARY KEY (from_state, to_state)
);
INSERT INTO state_transitions (from_state, to_state) VALUES
 ('queued','packaging'),('packaging','packaging_critique'),('packaging_critique','packaging'),
 ('scripting','script_critique'),('script_critique','scripting'),('script_critique','voicing'),
 ('voicing','mastering'),('mastering','voicing'),('mastering','provenance_check'),
 ('provenance_check','rendering'),('rendering','preflight'),('preflight','rendering'),
 ('preflight','uploading'),('uploading','processing'),('processing','soaking'),
 ('soaking','ready'),('ready','published'),('published','measured');
INSERT INTO state_transitions VALUES
 ('packaging_critique','scripting','{long_form,trending_short}'),
 ('packaging_critique','mastering','{derivative_short}');

CREATE TABLE video_events (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  from_state video_state, to_state video_state NOT NULL,
  hold breaker_code, privacy privacy_state NOT NULL, actor text,
  at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX video_events_idx ON video_events (video_id, at);

CREATE TABLE scenes (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  revision int NOT NULL DEFAULT 0 CHECK (revision >= 0),  -- 3 * retry_round + loop_no
  scene_no int NOT NULL CHECK (scene_no > 0),
  start_s numeric(7,2) NOT NULL CHECK (start_s >= 0),
  end_s numeric(7,2) NOT NULL,
  narration text NOT NULL,
  composition_id text NOT NULL,
  props jsonb NOT NULL,
  citations jsonb NOT NULL DEFAULT '[]',
  is_midroll_marker boolean NOT NULL DEFAULT false,
  is_sponsor_slot boolean NOT NULL DEFAULT false,
  UNIQUE (video_id, revision, scene_no),
  CHECK (end_s > start_s)
);

CREATE TABLE video_assets (                            -- every pixel and sample in a video
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  asset_id uuid NOT NULL REFERENCES asset_provenance(id),
  scene_id uuid REFERENCES scenes(id) ON DELETE CASCADE,
  role text NOT NULL CHECK (role IN ('visual','voice','music','sfx','font','thumbnail')),
  UNIQUE NULLS NOT DISTINCT (video_id, asset_id, scene_id, role)
);
CREATE INDEX video_assets_asset_idx ON video_assets (asset_id);

CREATE TABLE packaging_variants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  revision int NOT NULL CHECK (revision >= 0),             -- 3 * retry_round + loop_no
  variant_no int NOT NULL CHECK (variant_no BETWEEN 1 AND 3),
  concept text NOT NULL,
  title text NOT NULL CHECK (length(title) <= 100 AND title !~ '[<>]'),
  thumbnail_text text NOT NULL,
  thumbnail_asset_id uuid NOT NULL REFERENCES asset_provenance(id),
  width int NOT NULL, height int NOT NULL,
  scores jsonb NOT NULL DEFAULT '{}',
  weighted_score numeric(5,2) CHECK (weighted_score BETWEEN 0 AND 100),
  is_selected boolean NOT NULL DEFAULT false,
  UNIQUE (video_id, revision, variant_no),
  CHECK ((width >= 1280 AND height >= 720) OR (width >= 1080 AND height >= 1920))
);
CREATE UNIQUE INDEX one_selected_variant ON packaging_variants (video_id) WHERE is_selected;

CREATE TABLE critique_runs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  kind critique_kind NOT NULL,
  retry_round int NOT NULL DEFAULT 0 CHECK (retry_round >= 0),    -- +1 per human "Retry"
  loop_no int NOT NULL CHECK (loop_no BETWEEN 0 AND 2),           -- draft + max 2 revisions
  scores jsonb NOT NULL,
  total_score numeric(5,2) NOT NULL,
  threshold numeric(5,2) NOT NULL,
  max_cosine numeric(5,4),
  passed boolean NOT NULL,
  notes jsonb NOT NULL DEFAULT '[]',
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (video_id, kind, retry_round, loop_no),
  CHECK (NOT passed OR total_score >= threshold),
  CHECK (kind <> 'originality' OR NOT passed OR COALESCE(max_cosine < 0.75, false))
);

CREATE TABLE gold_examples (                           -- human-labelled examples every critic is tested on
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind critique_kind NOT NULL,
  object_key text NOT NULL,
  is_good boolean NOT NULL,
  is_holdout boolean NOT NULL DEFAULT false,           -- never shown in critic prompts
  labelled_by text NOT NULL,
  reason text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (kind, object_key)
);
CREATE TABLE critic_versions (                         -- a critic earns the right to block
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind critique_kind NOT NULL,
  version int NOT NULL,
  role critic_role NOT NULL DEFAULT 'advisory',
  config jsonb NOT NULL,
  gold_n int NOT NULL DEFAULT 0,
  gold_agreement numeric(4,3), gold_false_pass numeric(4,3),
  live_n int NOT NULL DEFAULT 0,
  live_rank_corr numeric(4,3),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (kind, version),
  CONSTRAINT gating_is_earned CHECK (role <> 'gating' OR
    COALESCE(gold_n >= 40 AND gold_agreement >= 0.80 AND gold_false_pass <= 0.10, false))
);
CREATE UNIQUE INDEX one_gating_critic ON critic_versions (kind) WHERE role = 'gating';

CREATE TABLE compliance_audits (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  gate audit_gate NOT NULL,
  verdict audit_verdict NOT NULL,
  evidence_level evidence_level,
  rule_version text NOT NULL,
  findings jsonb NOT NULL DEFAULT '[]',
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK (gate <> 'soak_gate' OR evidence_level IS NOT NULL)
);
CREATE INDEX compliance_latest_idx ON compliance_audits (video_id, gate, created_at DESC);

-- WORK, UPLOAD, SOAK --------------------------------------------------------------
CREATE TABLE job_steps (                               -- checkpoint per expensive step
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  step text NOT NULL,
  input_hash char(64) NOT NULL,
  status work_status NOT NULL DEFAULT 'pending',
  attempt int NOT NULL DEFAULT 0 CHECK (attempt BETWEEN 0 AND 5),
  output jsonb,
  finished_at timestamptz,
  UNIQUE (video_id, step, input_hash),
  CHECK (status <> 'succeeded' OR output IS NOT NULL)
);

CREATE TABLE render_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  scene_id uuid REFERENCES scenes(id) ON DELETE CASCADE,
  kind render_kind NOT NULL,
  composition_id text NOT NULL,
  props_hash char(64) NOT NULL,
  status work_status NOT NULL DEFAULT 'pending',
  attempt int NOT NULL DEFAULT 0 CHECK (attempt BETWEEN 0 AND 3),
  output_object_key text,
  output_sha256 char(64),
  integrated_lufs numeric(5,2),
  true_peak_dbtp numeric(5,2),
  max_static_s numeric(5,2),
  render_seconds numeric(8,1),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (video_id, kind, composition_id, props_hash),
  CHECK (status <> 'succeeded' OR (output_object_key IS NOT NULL AND output_sha256 IS NOT NULL))
);
CREATE INDEX render_queue_idx ON render_jobs (status, created_at) WHERE status IN ('pending','running');

CREATE TABLE upload_attempts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id uuid NOT NULL REFERENCES videos(id),
  attempt_no int NOT NULL CHECK (attempt_no > 0),
  marker_tag text NOT NULL UNIQUE,                     -- sent in snippet.tags, used to find a lost upload
  request_body jsonb NOT NULL,
  file_sha256 char(64) NOT NULL,
  file_bytes bigint NOT NULL CHECK (file_bytes > 0),
  session_uri_enc bytea,
  status upload_status NOT NULL DEFAULT 'intent',
  youtube_video_id text UNIQUE,
  response_echo jsonb,                                 -- containsSyntheticMedia is only readable here
  reconcile_evidence jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (video_id, attempt_no),
  CONSTRAINT insert_is_unlisted CHECK (request_body #>> '{status,privacyStatus}' IS NOT DISTINCT FROM 'unlisted'),
  CONSTRAINT no_publish_at CHECK (request_body #> '{status,publishAt}' IS NULL),
  CONSTRAINT paid_placement_explicit CHECK
    (jsonb_typeof(request_body #> '{paidProductPlacementDetails,hasPaidProductPlacement}') IS NOT DISTINCT FROM 'boolean'),
  CONSTRAINT synthetic_explicit CHECK
    (jsonb_typeof(request_body #> '{status,containsSyntheticMedia}') IS NOT DISTINCT FROM 'boolean'),
  CONSTRAINT kids_explicit CHECK
    (jsonb_typeof(request_body #> '{status,selfDeclaredMadeForKids}') IS NOT DISTINCT FROM 'boolean'),
  CHECK (status <> 'uploaded' OR youtube_video_id IS NOT NULL),
  CHECK (status <> 'abandoned' OR reconcile_evidence IS NOT NULL)
);
CREATE UNIQUE INDEX one_live_upload_per_video ON upload_attempts (video_id) WHERE status <> 'abandoned';

CREATE TABLE owner_mail_events (                       -- YouTube emails the owner on every claim
  message_id text PRIMARY KEY,
  channel_id uuid REFERENCES channels(id),
  video_id uuid REFERENCES videos(id),
  category text NOT NULL CHECK (category IN ('claim','takedown','strike','policy','heartbeat','other')),
  dkim_pass boolean NOT NULL,
  subject text NOT NULL,
  received_at timestamptz NOT NULL
);
CREATE INDEX owner_mail_idx ON owner_mail_events (channel_id, category, received_at DESC);

CREATE TABLE channel_incidents (                       -- strikes and account-level notices
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  channel_id uuid NOT NULL REFERENCES channels(id),
  kind incident_kind NOT NULL,
  policy text NOT NULL,
  issued_at timestamptz NOT NULL,
  frozen_until timestamptz,                            -- YouTube's own upload block
  act_by timestamptz,                                  -- appeal or deletion deadline
  root_cause text,
  reviewed_at timestamptz,                             -- queue audited against the cited policy
  resolved_at timestamptz,
  UNIQUE (channel_id, kind, issued_at),
  CHECK (reviewed_at IS NULL OR root_cause IS NOT NULL)
);
CREATE INDEX incidents_open_idx ON channel_incidents (channel_id) WHERE resolved_at IS NULL;

CREATE TABLE soak_checks (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  signal soak_signal NOT NULL,
  result signal_result NOT NULL,
  dedupe_key text NOT NULL UNIQUE,
  raw jsonb NOT NULL DEFAULT '{}',
  observed_at timestamptz NOT NULL DEFAULT now(),
  resolved_at timestamptz,
  resolved_by text
);
CREATE INDEX soak_adverse_idx ON soak_checks (video_id) WHERE result = 'adverse' AND resolved_at IS NULL;

CREATE TABLE studio_handoffs (
  video_id uuid PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
  bundle jsonb NOT NULL,
  completed_items text[] NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);

-- MONEY AND QUOTA -------------------------------------------------------------------
CREATE TABLE spend_caps (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  period spend_period NOT NULL,
  kind video_kind,                                     -- set only for period = 'video'
  channel_id uuid REFERENCES channels(id) ON DELETE CASCADE,  -- NULL = whole factory
  cap_usd numeric(10,4) NOT NULL CHECK (cap_usd >= 0),
  UNIQUE NULLS NOT DISTINCT (period, kind, channel_id),
  CHECK ((period = 'video') = (kind IS NOT NULL))
);

CREATE TABLE token_ledger (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  idempotency_key text NOT NULL UNIQUE,                -- video:step:input_hash:attempt
  video_id uuid REFERENCES videos(id),
  channel_id uuid REFERENCES channels(id),
  tier provider_tier NOT NULL,
  provider text NOT NULL,
  model text NOT NULL,
  step text NOT NULL,
  input_tokens int NOT NULL DEFAULT 0, cached_tokens int NOT NULL DEFAULT 0,
  cache_write_tokens int NOT NULL DEFAULT 0, output_tokens int NOT NULL DEFAULT 0,
  billed_units numeric(12,2) NOT NULL DEFAULT 0,       -- characters or images
  reserved_usd numeric(10,6) NOT NULL CHECK (reserved_usd >= 0),
  actual_usd numeric(10,6) CHECK (actual_usd >= 0),
  status ledger_status NOT NULL DEFAULT 'reserved',
  price_version text NOT NULL,
  spend_day date NOT NULL DEFAULT (now() AT TIME ZONE 'America/Los_Angeles')::date,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (tier NOT IN ('tier0','gemini_async_bridge') OR reserved_usd = 0),
  CHECK (status <> 'settled' OR actual_usd IS NOT NULL)
);
CREATE INDEX token_day_idx   ON token_ledger (spend_day) WHERE status <> 'released';
CREATE INDEX token_video_idx ON token_ledger (video_id) WHERE status <> 'released';

CREATE TABLE quota_limits (
  gcp_project text NOT NULL, bucket quota_bucket NOT NULL,
  daily_limit int NOT NULL CHECK (daily_limit > 0),
  PRIMARY KEY (gcp_project, bucket)
);
CREATE TABLE youtube_quota_ledger (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  gcp_project text NOT NULL,
  bucket quota_bucket NOT NULL,
  quota_day date NOT NULL DEFAULT (now() AT TIME ZONE 'America/Los_Angeles')::date,  -- resets midnight PT
  method text NOT NULL,
  units int NOT NULL CHECK (units > 0),
  video_id uuid REFERENCES videos(id),
  idempotency_key text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (gcp_project, bucket) REFERENCES quota_limits
);
CREATE INDEX quota_day_idx ON youtube_quota_ledger (gcp_project, bucket, quota_day);

-- ANALYTICS, RSI, P&L ------------------------------------------------------------------
CREATE TABLE analytics_snapshots (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  metric_day date NOT NULL,
  engaged_views bigint, public_views bigint,
  minutes_watched numeric(14,2), avg_view_duration_s numeric(8,2),
  retention_30s numeric(5,4), retention_curve jsonb,
  shorts_link_views bigint,                            -- insightTrafficSourceType = SHORTS_CONTENT_LINKS
  estimated_revenue_usd numeric(12,4),                 -- NULL until YPP (API returns 403)
  fetched_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (video_id, metric_day)
);
CREATE TABLE reach_reports (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  channel_id uuid NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  youtube_video_id text NOT NULL,
  report_type text NOT NULL CHECK (report_type IN ('channel_reach_basic_a1','channel_reach_combined_a1')),
  report_day date NOT NULL,
  traffic_source_type text NOT NULL DEFAULT '', traffic_source_detail text NOT NULL DEFAULT '',
  device_type text NOT NULL DEFAULT '', operating_system text NOT NULL DEFAULT '',
  video_thumbnail_impressions bigint NOT NULL,
  video_thumbnail_impressions_ctr numeric(9,6),
  report_created_at timestamptz NOT NULL,              -- newer backfill replaces older rows
  UNIQUE (channel_id, report_type, report_day, youtube_video_id, traffic_source_type, traffic_source_detail, device_type, operating_system)
);
CREATE TABLE video_features (                          -- what we made, measured before publishing
  video_id uuid PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
  feature_version text NOT NULL,
  features jsonb NOT NULL
);
CREATE TABLE video_outcomes (                          -- what happened, against the channel's own norm
  video_id uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  horizon_days int NOT NULL CHECK (horizon_days IN (3, 7, 28)),
  engaged_views bigint, watch_hours numeric(12,2),
  ratio_to_norm numeric(10,3),
  impressions bigint, ctr numeric(9,6), retention_30s numeric(5,4),
  label outcome_label NOT NULL,
  weakest_link text CHECK (weakest_link IN ('topic','packaging','hook','story','none')),
  computed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (video_id, horizon_days)
);
CREATE TABLE portfolio_decisions (                     -- the weekly bet: who gets the next episodes and why
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  week_start date NOT NULL CHECK (extract(isodow FROM week_start) = 1),
  series_id uuid NOT NULL REFERENCES series(id) ON DELETE CASCADE,
  episodes int NOT NULL CHECK (episodes >= 0),
  prob_best numeric(4,3) CHECK (prob_best BETWEEN 0 AND 1),
  action text NOT NULL CHECK (action IN ('test','scale','keep','retire','explore')),
  reason text NOT NULL,
  undone_at timestamptz,
  UNIQUE (week_start, series_id)
);
CREATE TABLE reference_videos (                        -- published videos you or the radar chose to learn from
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  youtube_video_id text NOT NULL UNIQUE,
  niche text NOT NULL,
  lesson text NOT NULL,                                -- a human or approved-tool observation, not copied content
  studio_outlier_score numeric(6,1),                   -- typed in from Studio's Research tab
  api_snapshot jsonb, api_expires_at timestamptz,
  added_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (api_snapshot IS NULL OR COALESCE(api_expires_at <= created_at + interval '30 days', false))
);
CREATE TABLE rsi_experiments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  channel_id uuid NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  param_path text NOT NULL, arm text NOT NULL,
  alpha numeric(12,4) NOT NULL DEFAULT 1 CHECK (alpha > 0),
  beta numeric(12,4) NOT NULL DEFAULT 1 CHECK (beta > 0),
  pulls int NOT NULL DEFAULT 0,
  last_reward numeric(8,4),
  UNIQUE (channel_id, param_path, arm)
);
CREATE TABLE rsi_mutations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  channel_id uuid NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  scope mutation_scope NOT NULL,
  param_path text NOT NULL,
  old_value jsonb NOT NULL, new_value jsonb NOT NULL,
  numeric_new numeric, min_bound numeric, max_bound numeric,
  status mutation_status NOT NULL DEFAULT 'proposed',
  metrics_before jsonb, metrics_after jsonb,
  approved_at timestamptz, applied_at timestamptz, rolled_back_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (numeric_new IS NULL OR (min_bound IS NOT NULL AND max_bound IS NOT NULL AND numeric_new BETWEEN min_bound AND max_bound)),
  CHECK (scope = 'micro' OR status <> 'applied' OR approved_at IS NOT NULL)
);
CREATE INDEX rsi_mutations_idx ON rsi_mutations (channel_id, created_at DESC);
CREATE TABLE channel_pnl (
  channel_id uuid NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  period_month date NOT NULL CHECK (extract(day FROM period_month) = 1),
  ad_revenue_usd numeric(12,2) NOT NULL DEFAULT 0, sponsor_revenue_usd numeric(12,2) NOT NULL DEFAULT 0,
  affiliate_revenue_usd numeric(12,2) NOT NULL DEFAULT 0,
  variable_cost_usd numeric(12,2) NOT NULL DEFAULT 0, allocated_fixed_usd numeric(12,2) NOT NULL DEFAULT 0,
  net_usd numeric(12,2) GENERATED ALWAYS AS
    (ad_revenue_usd + sponsor_revenue_usd + affiliate_revenue_usd - variable_cost_usd - allocated_fixed_usd) STORED,
  PRIMARY KEY (channel_id, period_month)
);

-- OPS -------------------------------------------------------------------------------------
CREATE TABLE alert_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  dedupe_key text NOT NULL UNIQUE,
  breaker breaker_code,                                -- NULL for digests and structural advice
  channel_id uuid REFERENCES channels(id), video_id uuid REFERENCES videos(id),
  title text NOT NULL, body text NOT NULL DEFAULT '',
  status alert_status NOT NULL DEFAULT 'open',
  delivered_at timestamptz, actioned_at timestamptz, action text, actor text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX alerts_undelivered_idx ON alert_events (created_at) WHERE delivered_at IS NULL;
CREATE TABLE ops_actions (                             -- single-use button tokens; fits Telegram's 64-byte limit
  token text PRIMARY KEY CHECK (length(token) BETWEEN 16 AND 48),
  alert_id uuid NOT NULL REFERENCES alert_events(id) ON DELETE CASCADE,
  action text NOT NULL CHECK (action IN ('approve','retry','kill','pause_channel','undo')),
  expires_at timestamptz NOT NULL, used_at timestamptz, used_by text
);
CREATE TABLE gemini_packets (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  topic_id uuid REFERENCES topics(id), video_id uuid REFERENCES videos(id),
  step text NOT NULL, input_hash char(64) NOT NULL, prompt text NOT NULL,
  response jsonb, received_at timestamptz, consumed_at timestamptz,
  grace_until timestamptz NOT NULL DEFAULT now(),      -- default grace 0 min
  UNIQUE NULLS NOT DISTINCT (topic_id, video_id, step, input_hash)
);

-- ENFORCEMENT -------------------------------------------------------------------------------
CREATE FUNCTION assert_provenance(p_video uuid) RETURNS void LANGUAGE plpgsql AS $$
DECLARE bad text;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM video_assets WHERE video_id = p_video) THEN
    RAISE EXCEPTION 'video % has no provenance rows', p_video USING ERRCODE = 'CO002';
  END IF;
  SELECT string_agg(a.title, ', ') INTO bad FROM (
      SELECT asset_id FROM video_assets WHERE video_id = p_video
      UNION SELECT thumbnail_asset_id FROM packaging_variants WHERE video_id = p_video AND is_selected) u
    JOIN asset_provenance a ON a.id = u.asset_id
   WHERE a.status <> 'verified' OR a.license_expires_at <= now();
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'unverified assets: %', bad USING ERRCODE = 'CO002';
  END IF;
  IF EXISTS (SELECT 1 FROM scenes s WHERE s.video_id = p_video
               AND s.revision = (SELECT max(revision) FROM scenes WHERE video_id = p_video)
               AND NOT EXISTS (SELECT 1 FROM video_assets va WHERE va.scene_id = s.id)) THEN
    RAISE EXCEPTION 'a scene of video % has no asset row', p_video USING ERRCODE = 'CO002';
  END IF;
END $$;

CREATE FUNCTION critique_passed(p_video uuid, p_kind critique_kind) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT COALESCE((SELECT passed FROM critique_runs WHERE video_id = p_video AND kind = p_kind
                   ORDER BY retry_round DESC, loop_no DESC LIMIT 1), false) $$;
CREATE FUNCTION gate_passed(p_video uuid, p_gate audit_gate) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT COALESCE((SELECT verdict = 'pass' FROM compliance_audits WHERE video_id = p_video AND gate = p_gate
                   ORDER BY created_at DESC LIMIT 1), false) $$;

CREATE FUNCTION critic_ok(p_video uuid, p_kind critique_kind) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT critique_passed(p_video, p_kind)
      OR NOT EXISTS (SELECT 1 FROM critic_versions WHERE kind = p_kind AND role = 'gating') $$;

-- One owner means one risk pool: an unreviewed notice, a freeze or a termination stops every channel.
CREATE FUNCTION assert_no_incident() RETURNS void LANGUAGE plpgsql AS $$
DECLARE i record;
BEGIN
  SELECT kind, policy INTO i FROM channel_incidents
   WHERE resolved_at IS NULL AND (reviewed_at IS NULL OR frozen_until > now() OR kind = 'termination') LIMIT 1;
  IF FOUND THEN
    RAISE EXCEPTION 'all channels frozen by % (%)', i.kind, i.policy USING ERRCODE = 'CO007';
  END IF;
END $$;

CREATE FUNCTION guard_video() RETURNS trigger LANGUAGE plpgsql AS $$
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
      IF NOT critique_passed(NEW.id,'packaging')
         OR (SELECT count(*) FROM packaging_variants WHERE video_id = NEW.id AND revision = rev) <> 3
         OR NOT EXISTS (SELECT 1 FROM packaging_variants WHERE video_id = NEW.id AND revision = rev AND is_selected) THEN
        RAISE EXCEPTION 'packaging gate not met' USING ERRCODE = 'CO005';
      END IF;
      IF NEW.state = 'scripting' AND NOT critic_ok(NEW.id,'uniqueness') THEN
        RAISE EXCEPTION 'uniqueness gate not met' USING ERRCODE = 'CO005';
      END IF;
    END IF;
    IF NEW.state = 'voicing' AND OLD.state = 'script_critique' AND NOT (critique_passed(NEW.id,'script')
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
CREATE TRIGGER guard_video BEFORE INSERT OR UPDATE ON videos FOR EACH ROW EXECUTE FUNCTION guard_video();

CREATE FUNCTION log_video() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.state, NEW.hold, NEW.privacy) IS DISTINCT FROM (OLD.state, OLD.hold, OLD.privacy) THEN
    INSERT INTO video_events (video_id, from_state, to_state, hold, privacy, actor)
    VALUES (NEW.id, OLD.state, NEW.state, NEW.hold, NEW.privacy, current_setting('contentos.actor', true));
  END IF;
  IF NEW.hold IS NOT NULL AND NEW.hold IS DISTINCT FROM OLD.hold THEN   -- alert commits with the hold
    INSERT INTO alert_events (dedupe_key, breaker, channel_id, video_id, title, body)
    VALUES (format('hold:%s:%s:%s', NEW.id, NEW.hold, NEW.state_version), NEW.hold, NEW.channel_id, NEW.id,
            COALESCE(NEW.title,'Untitled video'), COALESCE(NEW.hold_reason,''))
    ON CONFLICT (dedupe_key) DO UPDATE SET status = 'open', delivered_at = NULL, body = EXCLUDED.body;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER log_video AFTER UPDATE ON videos FOR EACH ROW EXECUTE FUNCTION log_video();

CREATE FUNCTION guard_render() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.kind NOT IN ('thumbnail','audio_master') THEN PERFORM assert_provenance(NEW.video_id); END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_render BEFORE INSERT ON render_jobs FOR EACH ROW EXECUTE FUNCTION guard_render();

CREATE FUNCTION guard_upload() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v videos;
BEGIN
  SELECT * INTO v FROM videos WHERE id = NEW.video_id FOR UPDATE;
  IF v.state <> 'uploading' OR v.hold IS NOT NULL OR v.youtube_video_id IS NOT NULL THEN
    RAISE EXCEPTION 'video % may not start an upload', v.id USING ERRCODE = 'CO003';
  END IF;
  IF v.master_sha256 IS DISTINCT FROM NEW.file_sha256
     OR (NEW.request_body #>> '{paidProductPlacementDetails,hasPaidProductPlacement}')::boolean <> v.has_paid_placement
     OR (NEW.request_body #>> '{status,containsSyntheticMedia}')::boolean <> v.contains_synthetic_media THEN
    RAISE EXCEPTION 'upload body does not match the approved video' USING ERRCODE = 'CO003';
  END IF;
  PERFORM assert_provenance(v.id);
  PERFORM assert_no_incident();
  RETURN NEW;
END $$;
CREATE TRIGGER guard_upload BEFORE INSERT ON upload_attempts FOR EACH ROW EXECUTE FUNCTION guard_upload();

CREATE FUNCTION guard_asset() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status = 'verified' AND (NEW.sha256, NEW.object_key, NEW.source_type) IS DISTINCT FROM (OLD.sha256, OLD.object_key, OLD.source_type) THEN
    RAISE EXCEPTION 'verified asset files are immutable' USING ERRCODE = 'CO002';
  END IF;
  IF OLD.status = 'verified' AND NEW.status <> 'verified' THEN
    UPDATE videos SET hold = 'provenance', hold_reason = 'License withdrawn: ' || NEW.title
     WHERE hold IS NULL AND state NOT IN ('published','measured','killed')
       AND id IN (SELECT video_id FROM video_assets WHERE asset_id = NEW.id);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_asset BEFORE UPDATE ON asset_provenance FOR EACH ROW EXECUTE FUNCTION guard_asset();

CREATE FUNCTION trip_on_adverse() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.result = 'adverse' THEN
    UPDATE videos SET hold = 'brand_safety_or_claim', hold_reason = NEW.signal::text
     WHERE id = NEW.video_id AND state NOT IN ('published','measured','killed');
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER trip_on_adverse AFTER INSERT ON soak_checks FOR EACH ROW EXECUTE FUNCTION trip_on_adverse();

CREATE FUNCTION guard_spend() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE c record; k video_kind; used numeric; seen int := 0;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF OLD.status <> 'reserved' OR NEW.status = 'reserved' OR (NEW.reserved_usd, NEW.video_id, NEW.channel_id, NEW.spend_day)
         IS DISTINCT FROM (OLD.reserved_usd, OLD.video_id, OLD.channel_id, OLD.spend_day) THEN
      RAISE EXCEPTION 'ledger rows settle once and are otherwise immutable' USING ERRCODE = 'CO001';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.status <> 'reserved' THEN
    RAISE EXCEPTION 'spend must be reserved before the call' USING ERRCODE = 'CO001';
  END IF;
  NEW.spend_day := (now() AT TIME ZONE 'America/Los_Angeles')::date;
  IF NEW.video_id IS NOT NULL THEN
    SELECT kind, channel_id INTO k, NEW.channel_id FROM videos WHERE id = NEW.video_id;
  END IF;
  IF NEW.reserved_usd = 0 THEN RETURN NEW; END IF;
  PERFORM pg_advisory_xact_lock(hashtext('contentos.spend'));          -- serialises concurrent reservations
  FOR c IN SELECT * FROM spend_caps WHERE (channel_id IS NULL OR channel_id = NEW.channel_id)
             AND (period <> 'video' OR (NEW.video_id IS NOT NULL AND kind = k)) LOOP
    IF c.channel_id IS NULL THEN seen := seen + 1; END IF;
    SELECT COALESCE(sum(COALESCE(actual_usd, reserved_usd)), 0) INTO used FROM token_ledger t
     WHERE t.status <> 'released' AND (c.channel_id IS NULL OR t.channel_id = c.channel_id)
       AND CASE c.period WHEN 'video' THEN t.video_id = NEW.video_id
                         WHEN 'day'   THEN t.spend_day = NEW.spend_day
                         ELSE t.spend_day >= date_trunc('month', NEW.spend_day)::date END;
    IF used + NEW.reserved_usd > c.cap_usd THEN
      RAISE EXCEPTION '% cap $% would be exceeded (used $%, asking $%)', c.period, c.cap_usd, used, NEW.reserved_usd
        USING ERRCODE = 'CO001';
    END IF;
  END LOOP;
  IF seen < (CASE WHEN NEW.video_id IS NULL THEN 2 ELSE 3 END) THEN    -- fail closed if a cap is missing
    RAISE EXCEPTION 'factory day, month and video caps must be configured' USING ERRCODE = 'CO001';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_spend BEFORE INSERT OR UPDATE ON token_ledger FOR EACH ROW EXECUTE FUNCTION guard_spend();

CREATE FUNCTION guard_quota() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE lim int; used int;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('quota:' || NEW.gcp_project || NEW.bucket));
  NEW.quota_day := (now() AT TIME ZONE 'America/Los_Angeles')::date;
  SELECT daily_limit INTO lim FROM quota_limits WHERE gcp_project = NEW.gcp_project AND bucket = NEW.bucket;
  SELECT COALESCE(sum(units),0) INTO used FROM youtube_quota_ledger
   WHERE gcp_project = NEW.gcp_project AND bucket = NEW.bucket AND quota_day = NEW.quota_day;
  IF used + NEW.units > lim THEN
    RAISE EXCEPTION '% quota exhausted (%/%)', NEW.bucket, used, lim USING ERRCODE = 'CO004';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_quota BEFORE INSERT ON youtube_quota_ledger FOR EACH ROW EXECUTE FUNCTION guard_quota();

CREATE FUNCTION guard_phone_slot() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.phone_verified_at IS NOT NULL AND NEW.phone_slot_group_id IS NOT NULL THEN
    PERFORM pg_advisory_xact_lock(hashtext('phone:' || NEW.phone_slot_group_id));
    IF (SELECT count(*) FROM channels WHERE phone_slot_group_id = NEW.phone_slot_group_id AND id <> NEW.id
          AND phone_verified_at > NEW.phone_verified_at - interval '365 days') >= 2 THEN
      RAISE EXCEPTION 'phone already verified 2 channels in 365 days' USING ERRCODE = 'CO006';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_phone_slot BEFORE INSERT OR UPDATE OF phone_verified_at, phone_slot_group_id ON channels
  FOR EACH ROW EXECUTE FUNCTION guard_phone_slot();

CREATE FUNCTION guard_channel() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.youtube_channel_id IS NOT NULL AND (TG_OP = 'INSERT' OR OLD.youtube_channel_id IS NULL))
     OR (NEW.phone_verified_at IS NOT NULL AND (TG_OP = 'INSERT' OR OLD.phone_verified_at IS NULL)) THEN
    PERFORM assert_no_incident();                      -- a new channel during a freeze is circumvention
    IF EXISTS (SELECT 1 FROM channel_incidents WHERE resolved_at IS NULL AND kind IN ('community_strike','copyright_strike')) THEN
      RAISE EXCEPTION 'no new channel while a strike is active' USING ERRCODE = 'CO007';
    END IF;
  END IF;
  IF NEW.autopilot = 'full_autopilot' AND (TG_OP = 'INSERT' OR OLD.autopilot <> 'full_autopilot')
     AND (SELECT count(*) FROM critic_versions WHERE role = 'gating' AND kind IN ('uniqueness','naturalness')) < 2 THEN
    RAISE EXCEPTION 'full autopilot needs calibrated uniqueness and naturalness critics' USING ERRCODE = 'CO005';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_channel BEFORE INSERT OR UPDATE ON channels FOR EACH ROW EXECUTE FUNCTION guard_channel();

CREATE FUNCTION alert_incident() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO alert_events (dedupe_key, breaker, channel_id, title, body)
  VALUES ('incident:' || NEW.id, 'brand_safety_or_claim', NEW.channel_id, 'All uploads frozen: ' || NEW.kind,
          NEW.policy || COALESCE('. Act by ' || NEW.act_by::text, ''));
  RETURN NULL;
END $$;
CREATE TRIGGER alert_incident AFTER INSERT ON channel_incidents FOR EACH ROW EXECUTE FUNCTION alert_incident();

CREATE FUNCTION freeze_row() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME USING ERRCODE = 'CO005'; END $$;
CREATE TRIGGER freeze_bible BEFORE UPDATE ON show_bible_versions FOR EACH ROW EXECUTE FUNCTION freeze_row();

-- Worker claim: one worker per video, crash-safe through lease expiry.
CREATE FUNCTION claim_video(p_worker text, p_states video_state[], p_ttl interval) RETURNS SETOF videos LANGUAGE sql AS $$
  UPDATE videos SET lease_owner = p_worker, lease_expires_at = now() + p_ttl
   WHERE id = (SELECT v.id FROM videos v JOIN channels c ON c.id = v.channel_id
                WHERE v.state = ANY (p_states) AND v.hold IS NULL AND c.autopilot <> 'paused'
                  AND (v.lease_expires_at IS NULL OR v.lease_expires_at < now())
                ORDER BY v.publish_slot_at NULLS LAST, v.created_at
                FOR UPDATE OF v SKIP LOCKED LIMIT 1)
  RETURNING * $$;

-- Supabase exposes public tables over HTTP: deny by default. Workers use the owner or service role.
DO $$ DECLARE t text; BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = current_schema() LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
  END LOOP; END $$;

INSERT INTO spend_caps (period, kind, cap_usd) VALUES
 ('video','long_form',4.00),('video','derivative_short',0.50),('video','trending_short',1.00),
 ('day',NULL,15.00),('month',NULL,150.00);
INSERT INTO quota_limits VALUES
 ('contentos-prod','videos_insert',100),('contentos-prod','search_list',100),
 ('contentos-prod','general',10000),('contentos-prod','videos_batch_get_stats',10000);
COMMIT;
