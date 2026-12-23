/**
 * Auth seam for ContentOS passkey login (ARCHITECTURE.md section 3.1 / 10.4).
 *
 * Milestone 1 intentionally ships no sign-in UI or auth library. When apps/api
 * exposes WebAuthn passkey endpoints (/api/v1/auth/passkey/*), replace
 * `defaultPasskeyAuthSeam` with a real implementation of `PasskeyAuthClient`.
 */

export interface AuthSession {
  authenticated: boolean;
  actor: string;
  authMethod: "passkey" | "demo_seam";
  expiresAt: string | null;
}

export interface PasskeyAuthClient {
  getSession(): Promise<AuthSession>;
  getAuthHeaders(): Record<string, string>;
  readonly isConfigured: boolean;
}

export const defaultPasskeyAuthSeam: PasskeyAuthClient = {
  isConfigured: false,
  async getSession(): Promise<AuthSession> {
    return {
      authenticated: false,
      actor: "demo-operator",
      authMethod: "demo_seam",
      expiresAt: null,
    };
  },
  getAuthHeaders(): Record<string, string> {
    return {};
  },
};
