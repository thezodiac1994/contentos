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

export function createInitialDemoData(): HomeCommandCenterData {
  return {
    mode: "demo",
    generatedAt: "2026-12-23T06:45:00Z",
    heartbeat: {
      status: "running",
      updatedAt: "2026-12-23T06:44:52Z",
      activeWorkers: 2,
      mailPathAlive: true,
      lastMailCheckAt: "2026-12-23T06:30:00Z",
      jobsByStage: {
        "Unlisted Soak": 2,
        Rendered: 1,
        Scripting: 1,
      },
    },
    breakers: [
      {
        id: "7f4b1a02-1111-4c21-9b0a-000000000001",
        dedupe_key: "hold:brand_safety_or_claim:venice-01",
        breaker: "brand_safety_or_claim",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "BrandNameHistory",
        video_id: "v1000000-0000-4000-8000-000000000001",
        title: "Why Venice Is Built on Trees",
        body: "Copyright claim email received during soak on ambient track stem. Everything else is still running.",
        status: "open",
        actions: [
          { action: "approve", token: "tok_demo_approve_venice_0001" },
          { action: "retry", token: "tok_demo_retry_venice_000002" },
          { action: "kill", token: "tok_demo_kill_venice_0000003" },
          { action: "pause_channel", token: "tok_demo_pause_venice_000004" },
        ],
        created_at: "2026-12-23T06:12:00Z",
        delivered_at: "2026-12-23T06:12:04Z",
      },
      {
        id: "7f4b1a02-2222-4c21-9b0a-000000000002",
        dedupe_key: "hold:provenance:roman-concrete-02",
        breaker: "provenance",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "BrandNameHistory",
        video_id: "v1000000-0000-4000-8000-000000000002",
        title: "How Roman Concrete Heals Itself",
        body: "Scene 4 audio stem licence expired after automatic replacement failed. Missing licence cannot be approved.",
        status: "open",
        actions: [
          { action: "retry", token: "tok_demo_retry_roman_0000005" },
          { action: "kill", token: "tok_demo_kill_roman_00000006" },
        ],
        created_at: "2026-12-23T05:48:00Z",
        delivered_at: "2026-12-23T05:48:02Z",
      },
      {
        id: "7f4b1a02-3333-4c21-9b0a-000000000003",
        dedupe_key: "hold:spend_cap:badminton-03",
        breaker: "spend_cap",
        channel_id: "c1000000-0000-4000-8000-000000000002",
        channel_name: "BrandNameBadminton",
        video_id: "v1000000-0000-4000-8000-000000000003",
        title: "The 1972 Badminton Scoring Shift",
        body: "Next Tier 2 revision would exceed the $2.00 per-video cap ($1.94 spent so far).",
        status: "open",
        actions: [
          { action: "approve", token: "tok_demo_approve_badmin_0007" },
          { action: "kill", token: "tok_demo_kill_badmin_0000008" },
        ],
        created_at: "2026-12-23T05:15:00Z",
        delivered_at: "2026-12-23T05:15:03Z",
      },
    ],
    todaysVideos: [
      {
        video_id: "v1000000-0000-4000-8000-000000000010",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "BrandNameHistory",
        kind: "long_form",
        title: "Why Venice Is Built on Trees",
        state: "soaking",
        stage: "Unlisted Soak",
        hold: null,
        hold_reason: null,
        privacy: "unlisted",
        publish_slot_at: "2026-12-23T17:00:00Z",
        updated_at: "2026-12-23T06:20:00Z",
        cost_usd: 2.18,
        durationSec: 614,
        previewUrl: "/demo/venice-episode.mp4",
        posterUrl: "/demo/venice-poster.png",
        soakEvidenceLevel: "api_and_mailbox",
        soakSignalLabel: "No adverse signal detected",
        soakEndsAt: "2026-12-23T16:45:00Z",
      },
      {
        video_id: "v1000000-0000-4000-8000-000000000011",
        channel_id: "c1000000-0000-4000-8000-000000000001",
        channel_name: "BrandNameHistory",
        kind: "derivative_short",
        title: "10 Million Alder Piles Under Venice (Short #1)",
        state: "soaking",
        stage: "Unlisted Soak",
        hold: null,
        hold_reason: null,
        privacy: "unlisted",
        publish_slot_at: "2026-12-23T19:00:00Z",
        updated_at: "2026-12-23T06:25:00Z",
        cost_usd: 0.24,
        durationSec: 52,
        previewUrl: "/demo/venice-short.mp4",
        posterUrl: "/demo/short-poster.png",
        soakEvidenceLevel: "api_only",
        soakSignalLabel: "No adverse signal detected",
        soakEndsAt: "2026-12-23T18:30:00Z",
      },
      {
        video_id: "v1000000-0000-4000-8000-000000000012",
        channel_id: "c1000000-0000-4000-8000-000000000002",
        channel_name: "BrandNameBadminton",
        kind: "long_form",
        title: "Why Shuttlecocks Always Fly Cork-First",
        state: "rendering",
        stage: "Rendered",
        hold: null,
        hold_reason: null,
        privacy: "not_uploaded",
        publish_slot_at: "2026-12-24T17:00:00Z",
        updated_at: "2026-12-23T06:41:00Z",
        cost_usd: 1.0,
        durationSec: 548,
        previewUrl: "/demo/venice-episode.mp4",
        posterUrl: "/demo/venice-poster.png",
        soakEvidenceLevel: null,
        soakSignalLabel: null,
        soakEndsAt: null,
      },
    ],
    spend: {
      daySpentUsd: 3.42,
      dayCapUsd: 15.0,
      monthSpentUsd: 48.75,
      monthCapUsd: 250.0,
      costliestVideos: [
        {
          videoId: "v1000000-0000-4000-8000-000000000010",
          title: "Why Venice Is Built on Trees",
          channelName: "BrandNameHistory",
          costUsd: 2.18,
        },
        {
          videoId: "v1000000-0000-4000-8000-000000000003",
          title: "The 1972 Badminton Scoring Shift",
          channelName: "BrandNameBadminton",
          costUsd: 1.94,
        },
        {
          videoId: "v1000000-0000-4000-8000-000000000002",
          title: "How Roman Concrete Heals Itself",
          channelName: "BrandNameHistory",
          costUsd: 1.62,
        },
      ],
    },
    rsiMutations: [
      {
        id: "mut-001",
        channelId: "c1000000-0000-4000-8000-000000000001",
        channelName: "BrandNameHistory",
        paramPath: "pacing.target_wpm",
        oldValue: "158 WPM",
        newValue: "166 WPM",
        reason: "Faster opening cadence correlated with +4.2% 30s retention across last 6 episodes.",
        status: "applied",
        appliedAt: "2026-12-23T04:10:00Z",
        rolledBackAt: null,
      },
      {
        id: "mut-002",
        channelId: "c1000000-0000-4000-8000-000000000001",
        channelName: "BrandNameHistory",
        paramPath: "visuals.max_cut_interval_s",
        oldValue: "5.5s",
        newValue: "4.8s",
        reason: "Tighter visual cut cadence stayed within 6s bound and reduced mid-episode drop.",
        status: "applied",
        appliedAt: "2026-12-22T22:05:00Z",
        rolledBackAt: null,
      },
    ],
  };
}
