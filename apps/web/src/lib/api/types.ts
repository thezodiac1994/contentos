import type { Alert, VideoStatus } from "@contentos/contracts";

export type DataMode = "demo" | "live";

export type AlertActionKind = Alert["actions"][number]["action"];

export type EvidenceLevel = "api_only" | "api_and_mailbox" | "human_attested";

export interface FactoryHeartbeat {
  status: "running" | "paused" | "frozen";
  updatedAt: string;
  activeWorkers: number;
  mailPathAlive: boolean;
  lastMailCheckAt: string;
  jobsByStage: Record<string, number>;
}

/**
 * Extends the shared VideoStatus contract with playback and soak-display fields
 * needed by the Mobile Command Center home screen.
 */
export interface HomeVideoItem extends VideoStatus {
  durationSec: number;
  previewUrl: string | null;
  posterUrl: string | null;
  soakEvidenceLevel: EvidenceLevel | null;
  /** Must NEVER say "passed" for copyright checks; use "No adverse signal detected". */
  soakSignalLabel: string | null;
  soakEndsAt: string | null;
}

export interface BreakerCardItem extends Alert {
  isStrikeFreeze?: boolean;
  actionedResult?: string | null;
  actionedAt?: string | null;
  actionedBy?: string | null;
}

export interface CostliestVideo {
  videoId: string;
  title: string;
  channelName: string;
  costUsd: number;
}

export interface SpendSummary {
  daySpentUsd: number;
  dayCapUsd: number;
  monthSpentUsd: number;
  monthCapUsd: number;
  costliestVideos: CostliestVideo[];
}

export interface RsiMutationItem {
  id: string;
  channelId: string;
  channelName: string;
  paramPath: string;
  oldValue: string;
  newValue: string;
  reason: string;
  status: "applied" | "rolled_back";
  appliedAt: string;
  rolledBackAt: string | null;
}

export interface HomeCommandCenterData {
  mode: DataMode;
  generatedAt: string;
  heartbeat: FactoryHeartbeat;
  breakers: BreakerCardItem[];
  todaysVideos: HomeVideoItem[];
  spend: SpendSummary;
  rsiMutations: RsiMutationItem[];
}

export interface ActionResponse {
  status: "handled" | "already_handled";
  message: string;
  data: HomeCommandCenterData;
}
