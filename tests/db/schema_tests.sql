-- Behavioural tests for the ContentOS Phase 0 schema. Run after the DDL: psql -v ON_ERROR_STOP=1 -f schema-tests.sql
\set QUIET on
CREATE FUNCTION pg_temp.expect_err(q text, code text, label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  BEGIN EXECUTE q;
  EXCEPTION WHEN OTHERS THEN
    IF SQLSTATE = code THEN RAISE NOTICE 'PASS  %  [% %]', label, SQLSTATE, SQLERRM; RETURN; END IF;
    RAISE EXCEPTION 'FAIL % : wanted %, got % %', label, code, SQLSTATE, SQLERRM;
  END;
  RAISE EXCEPTION 'FAIL % : statement was accepted', label;
END $$;
CREATE FUNCTION pg_temp.ok(b boolean, label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN IF b IS TRUE THEN RAISE NOTICE 'PASS  %', label; ELSE RAISE EXCEPTION 'FAIL %', label; END IF; END $$;

BEGIN;
SELECT pg_temp.expect_err($q$INSERT INTO channels (brand_name, track, autopilot) VALUES ('TooSoon','niche','full_autopilot')$q$,'CO005','full autopilot needs calibrated quality critics');
SELECT pg_temp.expect_err($q$INSERT INTO critic_versions (kind,version,role,config,gold_n,gold_agreement,gold_false_pass) VALUES ('naturalness',1,'gating','{}',60,0.85,0.20)$q$,'23514','a critic that passes 20 percent of bad examples cannot gate');
SELECT pg_temp.expect_err($q$INSERT INTO critic_versions (kind,version,role,config) VALUES ('naturalness',1,'gating','{}')$q$,'23514','an untested critic cannot gate');
INSERT INTO critic_versions (kind,version,role,config,gold_n,gold_agreement,gold_false_pass) VALUES ('naturalness',1,'gating','{}',60,0.85,0.08),('uniqueness',1,'gating','{}',60,0.85,0.08),('grip',1,'advisory','{}',10,0.6,0.3);
INSERT INTO phone_slot_groups VALUES ('00000000-0000-0000-0000-0000000000a1','phone A','1234');
INSERT INTO channels (id, brand_name, youtube_channel_id, track, slot, phone_slot_group_id, phone_verified_at, features, autopilot, autopilot_consent_at)
VALUES ('00000000-0000-0000-0000-0000000000c1','BrandNameHistory','UCx1','niche','phone_verified_incubator','00000000-0000-0000-0000-0000000000a1',now(),'intermediate','safe_launch_mode',now()),
       ('00000000-0000-0000-0000-0000000000c2','BrandNameTravel','UCx2','niche','phone_verified_incubator','00000000-0000-0000-0000-0000000000a1',now(),'intermediate','full_autopilot',now());
SELECT pg_temp.expect_err($q$INSERT INTO channels (brand_name, track, slot, phone_slot_group_id, phone_verified_at) VALUES ('Third','niche','phone_verified_incubator','00000000-0000-0000-0000-0000000000a1',now())$q$,'CO006','third channel on one phone is refused');
SELECT pg_temp.expect_err($q$INSERT INTO channels (brand_name, youtube_channel_id, track) VALUES ('NoConsent','UCx9','niche')$q$,'23514','autopilot without recorded consent is refused');
SELECT pg_temp.expect_err($q$INSERT INTO niche_audits (niche,breakout_score,midroll_fit_score,code_visual_fit_score,runway_topics,policy_risk_score,total_score,is_sensitive_topic,verdict) VALUES ('health',90,90,90,80,10,90,true,'launch')$q$,'23514','sensitive niche cannot be launched');

INSERT INTO show_bibles VALUES ('00000000-0000-0000-0000-0000000000b1','00000000-0000-0000-0000-0000000000c1',NULL);
INSERT INTO show_bible_versions (id, show_bible_id, version, bible, created_by) VALUES
 ('00000000-0000-0000-0000-0000000000b2','00000000-0000-0000-0000-0000000000b1',1,'{"voice_id":1,"target_wpm":150,"palette":1,"typography":1,"motifs":1,"persona":1,"music_stems":1,"visual_template":1}','test');
UPDATE show_bibles SET active_version_id='00000000-0000-0000-0000-0000000000b2';
SELECT pg_temp.expect_err($q$UPDATE show_bible_versions SET version=2$q$,'CO005','show bible versions are immutable');
INSERT INTO series (id,channel_id,name,premise) VALUES ('00000000-0000-0000-0000-000000000051','00000000-0000-0000-0000-0000000000c1','Lost engineering','p'),('00000000-0000-0000-0000-000000000052','00000000-0000-0000-0000-0000000000c2','Other','p');
SELECT pg_temp.expect_err($q$INSERT INTO videos (idempotency_key,channel_id,show_bible_version_id,kind) VALUES ('ns','00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-0000000000b2','long_form')$q$,'23514','every episode belongs to a series');
SELECT pg_temp.expect_err($q$INSERT INTO videos (idempotency_key,channel_id,series_id,show_bible_version_id,kind) VALUES ('ns','00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-000000000052','00000000-0000-0000-0000-0000000000b2','long_form')$q$,'23503','a series cannot be borrowed from another channel');
INSERT INTO videos (id,idempotency_key,series_id,channel_id,show_bible_version_id,kind,title,is_warmup) VALUES
 ('00000000-0000-0000-0000-0000000000d1','c1:t1:long:1','00000000-0000-0000-0000-000000000051','00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-0000000000b2','long_form','Test',true);
SELECT pg_temp.expect_err($q$INSERT INTO videos (idempotency_key,series_id,channel_id,show_bible_version_id,kind) VALUES ('c1:t1:long:1','00000000-0000-0000-0000-000000000051','00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-0000000000b2','long_form')$q$,'23505','duplicate job is refused');
SELECT pg_temp.expect_err($q$INSERT INTO videos (idempotency_key,series_id,channel_id,show_bible_version_id,kind,state) VALUES ('x','00000000-0000-0000-0000-000000000051','00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-0000000000b2','long_form','ready')$q$,'CO005','cannot be born past queued');
SELECT pg_temp.expect_err($q$UPDATE videos SET state='uploading'$q$,'CO005','state skipping is refused');

-- packaging
UPDATE videos SET state='packaging'; UPDATE videos SET state='packaging_critique';
SELECT pg_temp.expect_err($q$UPDATE videos SET state='scripting'$q$,'CO005','no script before packaging passes');
SELECT pg_temp.expect_err($q$INSERT INTO asset_provenance (source_type,title,object_key,sha256,attribution_text,status,verified_by,verified_at) VALUES ('commercial_licensed','song','k',repeat('f',64),'x','verified','t',now())$q$,'23514','licensed asset without receipt cannot be verified');
INSERT INTO asset_provenance (id,source_type,title,object_key,sha256,attribution_text,generator_ref,status,verified_by,verified_at) VALUES
 ('00000000-0000-0000-0000-0000000000e1','code_rendered','thumb','k1',repeat('a',64),'ContentOS render','abc@Thumb','verified','t',now()),
 ('00000000-0000-0000-0000-0000000000e2','code_rendered','scene art','k2',repeat('b',64),'ContentOS render','abc@Map','pending',NULL,NULL);
INSERT INTO packaging_variants (video_id,revision,variant_no,concept,title,thumbnail_text,thumbnail_asset_id,width,height,weighted_score,is_selected)
 SELECT '00000000-0000-0000-0000-0000000000d1',0,n,'c','t'||n,'x','00000000-0000-0000-0000-0000000000e1',1920,1080,80,n=1 FROM generate_series(1,3) n;
SELECT pg_temp.expect_err($q$INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,passed) VALUES ('00000000-0000-0000-0000-0000000000d1','packaging',3,'{}',90,75,true)$q$,'23514','third revision loop is refused');
SELECT pg_temp.expect_err($q$INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,passed) VALUES ('00000000-0000-0000-0000-0000000000d1','packaging',0,'{}',60,75,true)$q$,'23514','cannot pass below threshold');
INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,passed) VALUES ('00000000-0000-0000-0000-0000000000d1','packaging',0,'{}',80,75,true);
INSERT INTO packaging_variants (video_id,revision,variant_no,concept,title,thumbnail_text,thumbnail_asset_id,width,height) SELECT '00000000-0000-0000-0000-0000000000d1',3,n,'c','r'||n,'x','00000000-0000-0000-0000-0000000000e1',1920,1080 FROM generate_series(1,3) n;
SELECT pg_temp.expect_err($q$UPDATE videos SET state='scripting'$q$,'CO005','selected packaging must be from the latest revision');
UPDATE packaging_variants SET is_selected=false WHERE is_selected; UPDATE packaging_variants SET is_selected=true WHERE revision=3 AND variant_no=1;
SELECT pg_temp.expect_err($q$UPDATE videos SET state='scripting'$q$,'CO005','a me-too angle cannot reach scripting');
INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,passed) VALUES ('00000000-0000-0000-0000-0000000000d1','uniqueness',0,'{}',80,70,true);
UPDATE videos SET state='scripting';
INSERT INTO scenes (id,video_id,scene_no,start_s,end_s,narration,composition_id,props) VALUES ('00000000-0000-0000-0000-0000000000f1','00000000-0000-0000-0000-0000000000d1',1,0,6,'n','Map','{}');
UPDATE videos SET state='script_critique';
INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,passed) VALUES
 ('00000000-0000-0000-0000-0000000000d1','script',0,'{}',80,78,true),('00000000-0000-0000-0000-0000000000d1','hook_alignment',0,'{}',85,80,true);
SELECT pg_temp.expect_err($q$INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,max_cosine,passed) VALUES ('00000000-0000-0000-0000-0000000000d1','originality',0,'{}',90,0,0.75,true)$q$,'23514','cosine 0.75 is not original');
SELECT pg_temp.expect_err($q$INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,max_cosine,passed) VALUES ('00000000-0000-0000-0000-0000000000d1','originality',0,'{}',90,0,NULL,true)$q$,'23514','originality needs a measured cosine');
SELECT pg_temp.expect_err($q$UPDATE videos SET state='voicing'$q$,'CO005','script gate needs all three critics');
INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,max_cosine,passed) VALUES ('00000000-0000-0000-0000-0000000000d1','originality',0,'{}',90,0,0.41,true);
SELECT pg_temp.expect_err($q$UPDATE videos SET state='voicing'$q$,'CO005','a robotic script cannot be voiced');
INSERT INTO critique_runs (video_id,kind,loop_no,scores,total_score,threshold,passed) VALUES ('00000000-0000-0000-0000-0000000000d1','naturalness',0,'{}',80,75,true),('00000000-0000-0000-0000-0000000000d1','grip',0,'{}',40,70,false);
UPDATE videos SET state='voicing'; UPDATE videos SET state='mastering'; UPDATE videos SET state='provenance_check';

-- provenance
SELECT pg_temp.expect_err($q$UPDATE videos SET state='rendering'$q$,'CO002','no asset rows blocks render');
INSERT INTO video_assets VALUES ('00000000-0000-0000-0000-0000000000d1','00000000-0000-0000-0000-0000000000e2',NULL,'visual');
SELECT pg_temp.expect_err($q$UPDATE videos SET state='rendering'$q$,'CO002','unverified asset blocks render');
SELECT pg_temp.expect_err($q$INSERT INTO render_jobs (video_id,kind,composition_id,props_hash) VALUES ('00000000-0000-0000-0000-0000000000d1','full','Ep',repeat('1',64))$q$,'CO002','render job blocked too');
UPDATE asset_provenance SET status='verified',verified_by='t',verified_at=now() WHERE title='scene art';
SELECT pg_temp.expect_err($q$UPDATE videos SET state='rendering'$q$,'CO002','scene with no asset row blocks render');
INSERT INTO video_assets VALUES ('00000000-0000-0000-0000-0000000000d1','00000000-0000-0000-0000-0000000000e2','00000000-0000-0000-0000-0000000000f1','visual');
SELECT pg_temp.expect_err($q$UPDATE asset_provenance SET sha256=repeat('c',64) WHERE title='scene art'$q$,'CO002','verified file cannot be swapped');
UPDATE videos SET state='rendering'; UPDATE videos SET state='preflight', master_sha256=repeat('9',64);
SELECT pg_temp.expect_err($q$UPDATE videos SET state='uploading'$q$,'CO005','upload needs lint and pre-flight');
INSERT INTO compliance_audits (video_id,gate,verdict,rule_version) VALUES ('00000000-0000-0000-0000-0000000000d1','brand_safety','pass','v1'),('00000000-0000-0000-0000-0000000000d1','preflight','pass','v1');
UPDATE videos SET state='uploading';

-- upload
CREATE FUNCTION pg_temp.up(body jsonb, n int) RETURNS text LANGUAGE sql AS $$ SELECT format('INSERT INTO upload_attempts (video_id,attempt_no,marker_tag,request_body,file_sha256,file_bytes) VALUES (%L,%s,%L,%L,repeat(''9'',64),10)','00000000-0000-0000-0000-0000000000d1',n,'cx'||n,body) $$;
\set good '{"status":{"privacyStatus":"unlisted","containsSyntheticMedia":true,"selfDeclaredMadeForKids":false},"paidProductPlacementDetails":{"hasPaidProductPlacement":false}}'
SELECT pg_temp.expect_err(pg_temp.up(jsonb_set(:'good','{status,privacyStatus}','"public"'),1),'23514','public insert body is refused');
SELECT pg_temp.expect_err(pg_temp.up(:'good'::jsonb #- '{status,privacyStatus}',1),'23514','omitted privacyStatus is refused');
SELECT pg_temp.expect_err(pg_temp.up(:'good'::jsonb - 'paidProductPlacementDetails',1),'23514','omitted paid placement is refused');
SELECT pg_temp.expect_err(pg_temp.up(jsonb_set(:'good','{status,publishAt}','"2027-01-01T00:00:00Z"'),1),'23514','publishAt is refused');
SELECT pg_temp.expect_err(pg_temp.up(jsonb_set(:'good','{status,containsSyntheticMedia}','false'),1),'CO003','AI disclosure must match the approved video');
INSERT INTO channel_incidents (channel_id,kind,policy,issued_at,frozen_until) VALUES ('00000000-0000-0000-0000-0000000000c2','community_strike','spam',now(),now()+interval '7 days');
SELECT pg_temp.expect_err(pg_temp.up(:'good',1),'CO007','a strike on one channel stops uploads on every channel');
SELECT pg_temp.expect_err($q$UPDATE channel_incidents SET reviewed_at=now()$q$,'23514','an incident review needs a root cause');
UPDATE channel_incidents SET reviewed_at=now(), root_cause='x';
SELECT pg_temp.expect_err(pg_temp.up(:'good',1),'CO007','review alone does not end a YouTube freeze');
UPDATE channel_incidents SET frozen_until=now()-interval '1 s';
SELECT pg_temp.expect_err($q$INSERT INTO channels (brand_name,youtube_channel_id,track,autopilot_consent_at) VALUES ('Escape','UCx8','niche',now())$q$,'CO007','no new channel while a strike is active');
SELECT pg_temp.ok((SELECT count(*)=1 FROM alert_events WHERE dedupe_key LIKE 'incident:%'),'a strike raises an alert');
SELECT pg_temp.up(:'good',1) \gexec
UPDATE channel_incidents SET resolved_at=now();
SELECT pg_temp.expect_err(pg_temp.up(:'good',2),'23505','second live upload is refused');
SELECT pg_temp.expect_err($q$UPDATE upload_attempts SET status='abandoned'$q$,'23514','abandon needs reconcile evidence');
SELECT pg_temp.expect_err($q$UPDATE videos SET youtube_video_id='yt1',privacy='public',published_at=now()$q$,'CO003','cannot go straight to public');
UPDATE upload_attempts SET status='uploaded', youtube_video_id='yt1';
UPDATE videos SET youtube_video_id='yt1',privacy='unlisted',state='processing';
UPDATE videos SET state='soaking', soak_until=now()+interval '1 hour', publish_slot_at=now();

-- soak and publish
UPDATE videos SET state='ready';
SELECT pg_temp.expect_err($q$UPDATE videos SET state='published',privacy='public',published_at=now()$q$,'CO003','publish before soak ends is refused');
UPDATE videos SET soak_until=now()-interval '1 second';
SELECT pg_temp.expect_err($q$UPDATE videos SET state='published',privacy='public',published_at=now()$q$,'CO003','publish without a soak verdict is refused');
SELECT pg_temp.expect_err($q$INSERT INTO compliance_audits (video_id,gate,verdict,rule_version) VALUES ('00000000-0000-0000-0000-0000000000d1','soak_gate','pass','v1')$q$,'23514','soak verdict must state its evidence level');
INSERT INTO compliance_audits (video_id,gate,verdict,evidence_level,rule_version) VALUES ('00000000-0000-0000-0000-0000000000d1','soak_gate','pass','api_and_mailbox','v1');
SELECT pg_temp.expect_err($q$UPDATE videos SET state='published',privacy='public',published_at=now()$q$,'CO003','warm-up video needs a tap');
UPDATE videos SET human_approved_at=now();
INSERT INTO soak_checks (video_id,signal,result,dedupe_key) VALUES ('00000000-0000-0000-0000-0000000000d1','claim_email','adverse','m1');
SELECT pg_temp.ok((SELECT hold='brand_safety_or_claim' FROM videos),'claim email trips the breaker');
SELECT pg_temp.ok((SELECT count(*)=1 FROM alert_events WHERE dedupe_key LIKE 'hold:%' AND breaker='brand_safety_or_claim' AND delivered_at IS NULL),'alert row commits with the hold');
SELECT pg_temp.expect_err($q$UPDATE videos SET state='published',privacy='public',published_at=now()$q$,'CO005','held video cannot move');
UPDATE videos SET hold=NULL;
SELECT pg_temp.expect_err($q$UPDATE videos SET state='published',privacy='public',published_at=now()$q$,'CO003','clearing the hold alone does not publish an unresolved claim');
UPDATE soak_checks SET resolved_at=now(), resolved_by='gautam';
UPDATE asset_provenance SET status='revoked' WHERE title='scene art';
SELECT pg_temp.ok((SELECT hold='provenance' FROM videos),'revoked licence holds dependent videos');
UPDATE asset_provenance SET status='verified' WHERE title='scene art'; UPDATE videos SET hold=NULL;
UPDATE channels SET autopilot='paused' WHERE brand_name='BrandNameHistory';
SELECT pg_temp.expect_err($q$UPDATE videos SET state='published',privacy='public',published_at=now()$q$,'CO003','paused channel cannot publish');
UPDATE channels SET autopilot='safe_launch_mode' WHERE brand_name='BrandNameHistory';
INSERT INTO channel_incidents (channel_id,kind,policy,issued_at) VALUES ('00000000-0000-0000-0000-0000000000c2','warning','spam',now());
SELECT pg_temp.expect_err($q$UPDATE videos SET state='published',privacy='public',published_at=now()$q$,'CO007','an unreviewed warning blocks publishing');
UPDATE channel_incidents SET reviewed_at=now(), root_cause='x', resolved_at=now();
UPDATE videos SET state='published',privacy='public',published_at=now();
SELECT pg_temp.ok((SELECT state='published' AND privacy='public' FROM videos),'clean path publishes');
SELECT pg_temp.expect_err($q$UPDATE videos SET state='killed'$q$,'CO005','published video cannot be killed');

-- derivative short path
INSERT INTO videos (id,idempotency_key,channel_id,show_bible_version_id,kind,parent_video_id) VALUES ('00000000-0000-0000-0000-0000000000d2','c1:t1:short:1','00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-0000000000b2','derivative_short','00000000-0000-0000-0000-0000000000d1');
SELECT pg_temp.expect_err($q$INSERT INTO videos (idempotency_key,channel_id,show_bible_version_id,kind) VALUES ('y','00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-0000000000b2','derivative_short')$q$,'23514','derivative needs a parent');
SELECT pg_temp.ok((SELECT count(*)=1 FROM claim_video('w1','{queued}','10 min')),'worker claims one video');
SELECT pg_temp.ok((SELECT count(*)=0 FROM claim_video('w2','{queued}','10 min')),'second worker cannot claim it');
UPDATE videos SET lease_expires_at=now()-interval '1 s' WHERE kind='derivative_short';
SELECT pg_temp.ok((SELECT count(*)=1 FROM claim_video('w2','{queued}','10 min')),'expired lease is reclaimed after a crash');

-- money
CREATE FUNCTION pg_temp.sp(k text, usd numeric, v text) RETURNS text LANGUAGE sql AS $$ SELECT format('INSERT INTO token_ledger (idempotency_key,video_id,tier,provider,model,step,reserved_usd,price_version) VALUES (%L,%L,''tier2'',''anthropic'',''m'',''s'',%s,''2026-12-22'')',k,v,usd) $$;
SELECT pg_temp.sp('a',3.5,'00000000-0000-0000-0000-0000000000d1') \gexec
SELECT pg_temp.expect_err(pg_temp.sp('a',0.1,'00000000-0000-0000-0000-0000000000d1'),'23505','same call cannot be charged twice');
SELECT pg_temp.expect_err(pg_temp.sp('b',0.6,'00000000-0000-0000-0000-0000000000d1'),'CO001','video cap');
UPDATE token_ledger SET status='settled', actual_usd=1.0 WHERE idempotency_key='a';
SELECT pg_temp.sp('b',0.6,'00000000-0000-0000-0000-0000000000d1') \gexec
SELECT pg_temp.expect_err($q$UPDATE token_ledger SET actual_usd=0 WHERE idempotency_key='a'$q$,'CO001','settled rows are immutable');
UPDATE spend_caps SET cap_usd=2 WHERE period='day';
SELECT pg_temp.expect_err(pg_temp.sp('c',0.45,'00000000-0000-0000-0000-0000000000d2'),'CO001','day cap');
UPDATE spend_caps SET cap_usd=15 WHERE period='day'; UPDATE spend_caps SET cap_usd=1.7 WHERE period='month';
SELECT pg_temp.expect_err(pg_temp.sp('c',0.45,'00000000-0000-0000-0000-0000000000d2'),'CO001','month cap');
INSERT INTO token_ledger (idempotency_key,tier,provider,model,step,reserved_usd,price_version) VALUES ('g','gemini_async_bridge','gemini_async_bridge','app','research',0,'x');
SELECT pg_temp.expect_err($q$INSERT INTO token_ledger (idempotency_key,tier,provider,model,step,reserved_usd,actual_usd,status,price_version) VALUES ('h','tier1','a','m','s',0.1,0.1,'settled','x')$q$,'CO001','unreserved spend is refused');
DELETE FROM spend_caps WHERE period='month';
SELECT pg_temp.expect_err(pg_temp.sp('d',0.01,'00000000-0000-0000-0000-0000000000d2'),'CO001','missing cap fails closed');

SELECT pg_temp.expect_err($q$INSERT INTO reference_videos (youtube_video_id,niche,lesson,added_by,api_snapshot,api_expires_at) VALUES ('a','n','l','g','{}',now()+interval '90 days')$q$,'23514','public API data cannot be kept past 30 days');
SELECT pg_temp.expect_err($q$INSERT INTO series (channel_id,name,premise,status) VALUES ('00000000-0000-0000-0000-0000000000c1','z','p','retired')$q$,'23514','retiring a series needs a reason');
-- quota and RSI
INSERT INTO youtube_quota_ledger (gcp_project,bucket,method,units,idempotency_key) SELECT 'contentos-prod','videos_insert','videos.insert',1,'q'||n FROM generate_series(1,100) n;
SELECT pg_temp.expect_err($q$INSERT INTO youtube_quota_ledger (gcp_project,bucket,method,units,idempotency_key) VALUES ('contentos-prod','videos_insert','videos.insert',1,'q101')$q$,'CO004','101st upload of the day is refused');
SELECT pg_temp.expect_err($q$INSERT INTO rsi_mutations (channel_id,scope,param_path,old_value,new_value,numeric_new,min_bound,max_bound) VALUES ('00000000-0000-0000-0000-0000000000c1','micro','voice.wpm','150','170',170,135,165)$q$,'23514','WPM beyond 10 percent is refused');
SELECT pg_temp.expect_err($q$INSERT INTO rsi_mutations (channel_id,scope,param_path,old_value,new_value,status) VALUES ('00000000-0000-0000-0000-0000000000c1','structural','channel.archive','0','1','applied')$q$,'23514','structural change needs approval');
SELECT pg_temp.ok((SELECT bool_and(rowsecurity) FROM pg_tables WHERE schemaname='public'),'row-level security on every table');
SELECT pg_temp.ok((SELECT count(*)=20 FROM pg_tables WHERE schemaname='public' AND tablename IN ('niche_audits','channels','show_bibles','show_bible_versions','topics','packaging_variants','videos','scenes','critique_runs','asset_provenance','compliance_audits','render_jobs','youtube_quota_ledger','token_ledger','analytics_snapshots','reach_reports','rsi_experiments','rsi_mutations','channel_pnl','alert_events')),'all 20 named tables exist');
ROLLBACK;
