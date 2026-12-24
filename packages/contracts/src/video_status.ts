/* Generated from schemas/video_status.schema.json. Run pnpm contracts:generate. */

export interface VideoStatus {
  video_id: string;
  channel_id: string;
  channel_name: string;
  kind: "long_form" | "derivative_short" | "trending_short";
  title: string | null;
  state:
    | "queued"
    | "packaging"
    | "packaging_critique"
    | "scripting"
    | "script_critique"
    | "voicing"
    | "mastering"
    | "provenance_check"
    | "rendering"
    | "preflight"
    | "uploading"
    | "processing"
    | "soaking"
    | "ready"
    | "published"
    | "measured"
    | "killed";
  stage:
    | "Packaging"
    | "Scripted"
    | "Self-Critiqued"
    | "Audio/Mastered"
    | "Provenance Verified"
    | "Rendered"
    | "Pre-Flight"
    | "Unlisted Soak"
    | "Auto-Published"
    | "Killed";
  hold: ("provenance" | "brand_safety_or_claim" | "spend_cap" | "quality_floor" | "structural_approval") | null;
  hold_reason: string | null;
  failed_bars?: {
    kind: string;
    label: string;
    score: number;
    threshold: number;
  }[];
  critique_feedback?: {
    kind: string;
    label: string;
    score: number;
    threshold: number;
    lines: string[];
  }[];
  privacy: "not_uploaded" | "unlisted" | "public" | "private";
  publish_slot_at: string | null;
  updated_at: string;
  cost_usd: number;
  duration_sec?: number | null;
  preview_url?: string | null;
  poster_url?: string | null;
  soak_evidence_level?: ("api_only" | "api_and_mailbox" | "human_attested") | null;
  soak_signal_label?: string | null;
  soak_ends_at?: string | null;
}
