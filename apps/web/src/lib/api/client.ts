import { defaultPasskeyAuthSeam, type PasskeyAuthClient } from "@/lib/auth/passkey-seam";
import { allowedButtonsForBreaker, createInitialDemoData } from "./demo-data";
import type {
  ActionResponse,
  AlertActionKind,
  DataMode,
  HomeCommandCenterData,
} from "./types";

export interface ContentOSApiClientOptions {
  baseUrl?: string;
  mode?: DataMode;
  auth?: PasskeyAuthClient;
}

/**
 * Typed API client for the ContentOS Mobile Command Center.
 *
 * Set NEXT_PUBLIC_DATA_MODE=live to query FastAPI `/api/v1/*` (proxied via next.config.ts
 * or targeted directly via NEXT_PUBLIC_API_BASE_URL). Defaults to clearly labelled demo mode.
 */
export class ContentOSApiClient {
  readonly mode: DataMode;
  private readonly baseUrl: string;
  private readonly auth: PasskeyAuthClient;
  private demoState: HomeCommandCenterData;

  constructor(options: ContentOSApiClientOptions = {}) {
    const envBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL?.trim() ?? "";
    const envMode = process.env.NEXT_PUBLIC_DATA_MODE?.trim();
    this.baseUrl = (options.baseUrl ?? envBaseUrl).replace(/\/+$/, "");
    this.mode = options.mode ?? (envMode === "live" ? "live" : "demo");
    this.auth = options.auth ?? defaultPasskeyAuthSeam;
    this.demoState = createInitialDemoData();
  }

  private apiUrl(path: string): string {
    return this.baseUrl ? `${this.baseUrl}${path}` : path;
  }

  private buildHeaders(extra: Record<string, string> = {}): Record<string, string> {
    return {
      Accept: "application/json",
      ...this.auth.getAuthHeaders(),
      ...extra,
    };
  }

  private cloneDemo(): HomeCommandCenterData {
    return structuredClone(this.demoState);
  }

  resetDemo(): HomeCommandCenterData {
    this.demoState = createInitialDemoData();
    return this.cloneDemo();
  }

  async getHome(): Promise<HomeCommandCenterData> {
    if (this.mode === "demo") {
      return this.cloneDemo();
    }
    const resp = await fetch(this.apiUrl("/api/v1/home"), {
      headers: this.buildHeaders(),
      credentials: "include",
      cache: "no-store",
    });
    if (resp.status === 401) {
      throw new Error("AUTH_REQUIRED");
    }
    if (!resp.ok) {
      throw new Error(`Failed to fetch home screen (${resp.status})`);
    }
    return (await resp.json()) as HomeCommandCenterData;
  }

  async applyBreakerAction(
    alertId: string,
    action: AlertActionKind,
    token: string,
  ): Promise<ActionResponse> {
    if (this.mode === "demo") {
      const target = this.demoState.breakers.find((b) => b.id === alertId);
      if (!target) {
        throw new Error("Alert not found");
      }
      if (target.status !== "open") {
        return {
          status: "already_handled",
          message: "Already handled.",
          data: this.cloneDemo(),
        };
      }
      const allowed = allowedButtonsForBreaker(target.breaker, Boolean(target.is_strike_freeze));
      if (!allowed.includes(action)) {
        throw new Error(`Action "${action}" is not allowed for breaker "${target.breaker}"`);
      }

      const labelMap: Record<AlertActionKind, string> = {
        approve:
          target.breaker === "brand_safety_or_claim"
            ? "Approved (Studio checked)"
            : target.breaker === "spend_cap"
              ? "Approved (one-time raise)"
              : "Approved",
        retry: "Retry queued",
        kill: "Job killed",
        pause_channel: `Paused ${target.channel_name ?? "channel"}`,
        undo: "Undone",
      };

      target.status = "actioned";
      target.actioned_result = labelMap[action];
      target.actioned_at = new Date().toISOString();
      target.actioned_by = "you (demo)";
      target.actions = [];
      this.demoState.generated_at = new Date().toISOString();

      return {
        status: "handled",
        message: labelMap[action],
        data: this.cloneDemo(),
      };
    }

    const resp = await fetch(
      this.apiUrl(`/api/v1/alerts/${encodeURIComponent(alertId)}/actions`),
      {
        method: "POST",
        credentials: "include",
        headers: this.buildHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ action, token }),
      },
    );
    if (!resp.ok) {
      throw new Error(`Alert action failed (${resp.status})`);
    }
    return (await resp.json()) as ActionResponse;
  }

  async undoRsiMutation(mutationId: string): Promise<ActionResponse> {
    if (this.mode === "demo") {
      const mut = this.demoState.rsi_mutations.find((m) => m.id === mutationId);
      if (!mut) {
        throw new Error("Mutation not found");
      }
      if (mut.status === "rolled_back") {
        return {
          status: "already_handled",
          message: "Already rolled back.",
          data: this.cloneDemo(),
        };
      }
      mut.status = "rolled_back";
      mut.rolled_back_at = new Date().toISOString();
      this.demoState.generated_at = new Date().toISOString();
      return {
        status: "handled",
        message: `Rolled back ${mut.param_path} to ${mut.old_value}`,
        data: this.cloneDemo(),
      };
    }

    const resp = await fetch(
      this.apiUrl(`/api/v1/mutations/${encodeURIComponent(mutationId)}/undo`),
      {
        method: "POST",
        credentials: "include",
        headers: this.buildHeaders(),
      },
    );
    if (!resp.ok) {
      throw new Error(`Undo mutation failed (${resp.status})`);
    }
    return (await resp.json()) as ActionResponse;
  }

  async toggleFactoryPause(): Promise<HomeCommandCenterData> {
    if (this.mode === "demo") {
      const current = this.demoState.heartbeat.status;
      this.demoState.heartbeat.status = current === "running" ? "paused" : "running";
      this.demoState.heartbeat.updated_at = new Date().toISOString();
      this.demoState.generated_at = new Date().toISOString();
      return this.cloneDemo();
    }

    const resp = await fetch(this.apiUrl("/api/v1/factory/toggle"), {
      method: "POST",
      credentials: "include",
      headers: this.buildHeaders(),
    });
    if (!resp.ok) {
      throw new Error(`Factory toggle failed (${resp.status})`);
    }
    return (await resp.json()) as HomeCommandCenterData;
  }

  async setChannelAutopilot(
    channelId: string,
    action: "pause" | "resume",
  ): Promise<ActionResponse> {
    if (this.mode === "demo") {
      return {
        status: "handled",
        message: action === "pause" ? "Paused channel (demo)" : "Resumed channel (demo)",
        data: this.cloneDemo(),
      };
    }
    const resp = await fetch(
      this.apiUrl(`/api/v1/channels/${encodeURIComponent(channelId)}/autopilot`),
      {
        method: "POST",
        credentials: "include",
        headers: this.buildHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ action }),
      },
    );
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(body.detail ?? `Channel update failed (${resp.status})`);
    }
    return body as ActionResponse;
  }
}

export const contentosApi = new ContentOSApiClient();
