/* Generated from schemas/alert.schema.json. Run pnpm contracts:generate. */

export interface Alert {
  id: string;
  dedupe_key: string;
  breaker: ("provenance" | "brand_safety_or_claim" | "spend_cap" | "quality_floor" | "structural_approval") | null;
  channel_id: string | null;
  channel_name: string | null;
  video_id: string | null;
  title: string;
  body: string;
  status: "open" | "actioned" | "expired";
  actions: {
    action: "approve" | "retry" | "kill" | "pause_channel" | "undo";
    token: string;
  }[];
  created_at: string;
  delivered_at: string | null;
  is_strike_freeze?: boolean;
  actioned_result?: string | null;
  actioned_at?: string | null;
  actioned_by?: string | null;
  failed_checks?: {
    kind: string;
    label: string;
    score: number;
    threshold: number;
    notes?: string[];
  }[];
}
