/* Generated from schemas/home_command_center.schema.json. Run pnpm contracts:generate. */

export interface HomeCommandCenter {
  mode: "demo" | "live";
  generated_at: string;
  heartbeat: {
    status: "running" | "paused" | "frozen";
    updated_at: string;
    active_workers: number;
    mail_path_alive: boolean;
    last_mail_check_at: string | null;
    jobs_by_stage: {
      [k: string]: number;
    };
  };
  spend: {
    day_spent_usd: number;
    day_cap_usd: number;
    month_spent_usd: number;
    month_cap_usd: number;
    costliest_videos: {
      video_id: string;
      title: string;
      channel_name: string;
      cost_usd: number;
    }[];
  };
  rsi_mutations: {
    id: string;
    channel_id: string;
    channel_name: string;
    param_path: string;
    old_value: string;
    new_value: string;
    reason: string;
    status: "applied" | "rolled_back";
    applied_at: string;
    rolled_back_at: string | null;
  }[];
}
