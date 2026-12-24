import type { AlertActionKind, BreakerCardItem, HomeCommandCenterData } from "./types";

/**
 * Returns the allowed buttons for a breaker per ARCHITECTURE.md section 5.4.
 * Provenance and strike freezes NEVER expose Approve.
 */
export function allowedButtonsForBreaker(
  breaker: BreakerCardItem["breaker"],
  isStrikeFreeze = false,
): AlertActionKind[] {
  if (!breaker) return [];
  switch (breaker) {
    case "provenance":
      return ["retry", "kill"];
    case "brand_safety_or_claim":
      return isStrikeFreeze
        ? ["retry", "kill", "pause_channel"]
        : ["approve", "retry", "kill", "pause_channel"];
    case "spend_cap":
      return ["approve", "kill"];
    case "quality_floor":
      return ["approve", "retry", "kill"];
    case "structural_approval":
      return ["approve", "kill"];
  }
}

/**
 * Fictional demo dataset for offline/no-backend preview.
 * Held breaker videos are strictly distinct from clean soaking videos so there is
 * never a contradiction between a claim hold and "No adverse signal detected".
 */
export function createInitialDemoData(): HomeCommandCenterData {
  return {
    mode: "demo",
    generated_at: "2026-12-23T06:45:00Z",
    heartbeat: {
      status: "running",
      updated_at: "2026-12-23T06:44:52Z",
      active_workers: 2,
      mail_path_alive: true,
      last_mail_check_at: "2026-12-23T06:30:00Z",
      jobs_by_stage: {
        "Unlisted Soak": 2,
        Rendered: 1,
        "Provenance Verified": 1,
      },
    },
    breakers: [
      {
        id: "7f4b1a02-4444-4c21-9b0a-000000000004",
        dedupe_key: "hold:quality_floor:canal-lock-04",
        breaker: "quality_floor",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "KestrelAtlas",
        video_id: "v1000000-0000-4000-8000-000000000004",
        title: "How Canal Locks Lift a Loaded Barge",
        body: "three drafts failed: script, hook_alignment",
        failed_bars: [
          { kind: "script", label: "script", score: 76, threshold: 78 },
          { kind: "hook_alignment", label: "hook alignment", score: 78, threshold: 80 },
        ],
        critique_feedback: [
          {
            kind: "script",
            label: "script",
            score: 76,
            threshold: 78,
            lines: [
              "hook opens with a passive clause",
              "citations missing on scene 4",
            ],
          },
          {
            kind: "hook_alignment",
            label: "hook alignment",
            score: 78,
            threshold: 80,
            lines: ["the promise is first addressed at 22s; it must be by 15s"],
          },
        ],
        status: "open",
        actions: [
          { action: "approve", token: "tok_demo_approve_canal_00009" },
          { action: "retry", token: "tok_demo_retry_canal_000010" },
          { action: "kill", token: "tok_demo_kill_canal_00000011" },
        ],
        created_at: "2026-12-23T06:28:00Z",
        delivered_at: "2026-12-23T06:28:03Z",
        is_strike_freeze: false,
      },
      {
        id: "7f4b1a02-1111-4c21-9b0a-000000000001",
        dedupe_key: "hold:brand_safety_or_claim:compass-01",
        breaker: "brand_safety_or_claim",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "KestrelAtlas",
        video_id: "v1000000-0000-4000-8000-000000000001",
        title: "The Brass Compass That Never Points North",
        body: "Claim notice email received during soak on background synth stem. Everything else is still running.",
        status: "open",
        actions: [
          { action: "approve", token: "tok_demo_approve_compass_001" },
          { action: "retry", token: "tok_demo_retry_compass_00002" },
          { action: "kill", token: "tok_demo_kill_compass_000003" },
          { action: "pause_channel", token: "tok_demo_pause_compass_00004" },
        ],
        created_at: "2026-12-23T06:12:00Z",
        delivered_at: "2026-12-23T06:12:04Z",
        is_strike_freeze: false,
      },
      {
        id: "7f4b1a02-2222-4c21-9b0a-000000000002",
        dedupe_key: "hold:provenance:paper-bridge-02",
        breaker: "provenance",
        channel_id: "c1000000-0000-4000-8000-000000000002",
        channel_name: "CinderWorkshop",
        video_id: "v1000000-0000-4000-8000-000000000002",
        title: "Inside a Paper-Bridge Truss Test",
        body: "Scene 4 audio stem licence expired after automatic replacement failed. Missing licence cannot be approved.",
        status: "open",
        actions: [
          { action: "retry", token: "tok_demo_retry_bridge_000005" },
          { action: "kill", token: "tok_demo_kill_bridge_0000006" },
        ],
        created_at: "2026-12-23T05:48:00Z",
        delivered_at: "2026-12-23T05:48:02Z",
        is_strike_freeze: false,
      },
      {
        id: "7f4b1a02-3333-4c21-9b0a-000000000003",
        dedupe_key: "hold:spend_cap:wind-tower-03",
        breaker: "spend_cap",
        channel_id: "c1000000-0000-4000-8000-000000000002",
        channel_name: "CinderWorkshop",
        video_id: "v1000000-0000-4000-8000-000000000003",
        title: "Why Desert Wind Towers Need No Fans",
        body: "Next Tier 2 revision would exceed the $2.00 per-video cap ($1.94 spent so far).",
        status: "open",
        actions: [
          { action: "approve", token: "tok_demo_approve_wind_000007" },
          { action: "kill", token: "tok_demo_kill_wind_000000008" },
        ],
        created_at: "2026-12-23T05:15:00Z",
        delivered_at: "2026-12-23T05:15:03Z",
        is_strike_freeze: false,
      },
    ],
    todays_videos: [
      {
        video_id: "v1000000-0000-4000-8000-000000000004",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "KestrelAtlas",
        kind: "long_form",
        title: "How Canal Locks Lift a Loaded Barge",
        state: "script_critique",
        stage: "Self-Critiqued",
        hold: "quality_floor",
        hold_reason: "three drafts failed: script, hook_alignment",
        failed_bars: [
          { kind: "script", label: "script", score: 76, threshold: 78 },
          { kind: "hook_alignment", label: "hook alignment", score: 78, threshold: 80 },
        ],
        critique_feedback: [
          {
            kind: "script",
            label: "script",
            score: 76,
            threshold: 78,
            lines: [
              "hook opens with a passive clause",
              "citations missing on scene 4",
            ],
          },
          {
            kind: "hook_alignment",
            label: "hook alignment",
            score: 78,
            threshold: 80,
            lines: ["the promise is first addressed at 22s; it must be by 15s"],
          },
        ],
        privacy: "not_uploaded",
        publish_slot_at: "2026-12-24T17:00:00Z",
        updated_at: "2026-12-23T06:28:00Z",
        cost_usd: 0.86,
        duration_sec: null,
        preview_url: null,
        poster_url: null,
        soak_evidence_level: null,
        soak_signal_label: null,
        soak_ends_at: null,
      },
      {
        video_id: "v1000000-0000-4000-8000-000000000010",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "KestrelAtlas",
        kind: "long_form",
        title: "How Clockwork Lighthouses Kept Time in Fog",
        state: "soaking",
        stage: "Unlisted Soak",
        hold: null,
        hold_reason: null,
        privacy: "unlisted",
        publish_slot_at: "2026-12-23T17:00:00Z",
        updated_at: "2026-12-23T06:20:00Z",
        cost_usd: 2.18,
        duration_sec: 614,
        preview_url: "/demo/lighthouse-episode.mp4",
        poster_url: "/demo/lighthouse-poster.png",
        soak_evidence_level: "api_and_mailbox",
        soak_signal_label: "No adverse signal detected",
        soak_ends_at: "2026-12-23T16:45:00Z",
      },
      {
        video_id: "v1000000-0000-4000-8000-000000000011",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "KestrelAtlas",
        kind: "derivative_short",
        title: "Folding a 40-Foot Solar Sail (Short #1)",
        state: "soaking",
        stage: "Unlisted Soak",
        hold: null,
        hold_reason: null,
        privacy: "unlisted",
        publish_slot_at: "2026-12-23T19:00:00Z",
        updated_at: "2026-12-23T06:25:00Z",
        cost_usd: 0.24,
        duration_sec: 52,
        preview_url: "/demo/solar-sail-short.mp4",
        poster_url: "/demo/solar-sail-poster.png",
        soak_evidence_level: "api_only",
        soak_signal_label: "No adverse signal detected",
        soak_ends_at: "2026-12-23T18:30:00Z",
      },
      {
        video_id: "v1000000-0000-4000-8000-000000000012",
        channel_id: "c1000000-0000-4000-8000-000000000002",
        channel_name: "CinderWorkshop",
        kind: "long_form",
        title: "Testing Acoustic Baffles Made of Cork",
        state: "rendering",
        stage: "Rendered",
        hold: null,
        hold_reason: null,
        privacy: "not_uploaded",
        publish_slot_at: "2026-12-24T17:00:00Z",
        updated_at: "2026-12-23T06:41:00Z",
        cost_usd: 1.0,
        duration_sec: 548,
        preview_url: "/demo/lighthouse-episode.mp4",
        poster_url: "/demo/lighthouse-poster.png",
        soak_evidence_level: null,
        soak_signal_label: null,
        soak_ends_at: null,
      },
    ],
    spend: {
      day_spent_usd: 3.42,
      day_cap_usd: 15.0,
      month_spent_usd: 48.75,
      month_cap_usd: 250.0,
      costliest_videos: [
        {
          video_id: "v1000000-0000-4000-8000-000000000010",
          title: "How Clockwork Lighthouses Kept Time in Fog",
          channel_name: "KestrelAtlas",
          cost_usd: 2.18,
        },
        {
          video_id: "v1000000-0000-4000-8000-000000000003",
          title: "Why Desert Wind Towers Need No Fans",
          channel_name: "CinderWorkshop",
          cost_usd: 1.94,
        },
        {
          video_id: "v1000000-0000-4000-8000-000000000002",
          title: "Inside a Paper-Bridge Truss Test",
          channel_name: "CinderWorkshop",
          cost_usd: 1.62,
        },
      ],
    },
    rsi_mutations: [
      {
        id: "mut-001",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "KestrelAtlas",
        param_path: "pacing.target_wpm",
        old_value: "158 WPM",
        new_value: "166 WPM",
        reason: "Faster opening cadence correlated with +4.2% 30s retention across last 6 episodes.",
        status: "applied",
        applied_at: "2026-12-23T04:10:00Z",
        rolled_back_at: null,
      },
      {
        id: "mut-002",
        channel_id: "c1000000-0000-4000-8000-000000000002",
        channel_name: "CinderWorkshop",
        param_path: "visuals.max_cut_interval_s",
        old_value: "5.5s",
        new_value: "4.8s",
        reason: "Tighter visual cut cadence stayed within 6s bound and reduced mid-episode drop.",
        status: "applied",
        applied_at: "2026-12-22T22:05:00Z",
        rolled_back_at: null,
      },
    ],
  };
}
