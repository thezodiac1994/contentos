import type { Alert, HomeCommandCenter, VideoStatus } from "@contentos/contracts";

export type DataMode = HomeCommandCenter["mode"];
export type AlertActionKind = Alert["actions"][number]["action"];
export type EvidenceLevel = NonNullable<VideoStatus["soak_evidence_level"]>;
export type FactoryHeartbeat = HomeCommandCenter["heartbeat"];
export type SpendSummary = HomeCommandCenter["spend"];
export type RsiMutationItem = HomeCommandCenter["rsi_mutations"][number];
export type BreakerCardItem = Alert;
export type HomeVideoItem = VideoStatus;

export interface HomeCommandCenterData extends HomeCommandCenter {
  breakers: BreakerCardItem[];
  todays_videos: HomeVideoItem[];
}

export interface ActionResponse {
  status: "handled" | "already_handled";
  message: string;
  data: HomeCommandCenterData;
}
