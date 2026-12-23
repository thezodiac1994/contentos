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
 * Defaults to clearly labelled demo-data mode while apps/api is built in parallel.
 * Set NEXT_PUBLIC_API_BASE_URL (and NEXT_PUBLIC_DATA_MODE=live) to talk to FastAPI.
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
    this.mode =
      options.mode ??
      (envMode === "live" && this.baseUrl.length > 0 ? "live" : "demo");
    this.auth = options.auth ?? defaultPasskeyAuthSeam;
    this.demoState = createInitialDemoData();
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
    const resp = await fetch(`${this.baseUrl}/api/v1/home`, {
      headers: {
        Accept: "application/json",
        ...this.auth.getAuthHeaders(),
      },
      cache: "no-store",
    });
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
      const allowed = allowedButtonsForBreaker(target.breaker, target.isStrikeFreeze);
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
      target.actionedResult = labelMap[action];
      target.actionedAt = new Date().toISOString();
      target.actionedBy = "you (demo)";
      target.actions = [];
      this.demoState.generatedAt = new Date().toISOString();

      return {
        status: "handled",
        message: labelMap[action],
        data: this.cloneDemo(),
      };
    }

    const resp = await fetch(`${this.baseUrl}/api/v1/alerts/${encodeURIComponent(alertId)}/actions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        ...this.auth.getAuthHeaders(),
      },
      body: JSON.stringify({ action, token }),
    });
    if (!resp.ok) {
      throw new Error(`Alert action failed (${resp.status})`);
    }
    return (await resp.json()) as ActionResponse;
  }

  async undoRsiMutation(mutationId: string): Promise<ActionResponse> {
    if (this.mode === "demo") {
      const mut = this.demoState.rsiMutations.find((m) => m.id === mutationId);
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
      mut.rolledBackAt = new Date().toISOString();
      this.demoState.generatedAt = new Date().toISOString();
      return {
        status: "handled",
        message: `Rolled back ${mut.paramPath} to ${mut.oldValue}`,
        data: this.cloneDemo(),
      };
    }

    const resp = await fetch(
      `${this.baseUrl}/api/v1/mutations/${encodeURIComponent(mutationId)}/undo`,
      {
        method: "POST",
        headers: {
          Accept: "application/json",
          ...this.auth.getAuthHeaders(),
        },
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
      this.demoState.heartbeat.updatedAt = new Date().toISOString();
      this.demoState.generatedAt = new Date().toISOString();
      return this.cloneDemo();
    }

    const resp = await fetch(`${this.baseUrl}/api/v1/factory/toggle`, {
      method: "POST",
      headers: {
        Accept: "application/json",
        ...this.auth.getAuthHeaders(),
      },
    });
    if (!resp.ok) {
      throw new Error(`Factory toggle failed (${resp.status})`);
    }
    return (await resp.json()) as HomeCommandCenterData;
  }
}

export const contentosApi = new ContentOSApiClient();
