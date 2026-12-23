"use client";

import * as React from "react";
import Link from "next/link";
import {
  ArrowLeft,
  CheckCircle2,
  KeyRound,
  LogOut,
  PlusCircle,
  ShieldCheck,
  Smartphone,
  UserPlus,
} from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@contentos/ui";
import { createPasskeyCredential, getPasskeyAssertion } from "@/lib/auth/webauthn-browser";

interface AuthUser {
  user_id: string;
  handle: string;
  display_name: string;
  role: string;
  expires_at: string;
}

interface AuthStatus {
  needs_setup: boolean;
  user_count: number;
  max_users: number;
  authenticated: boolean;
  user: AuthUser | null;
}

interface DeviceItem {
  credential_id: string;
  device_name: string;
  created_at: string;
  last_used_at: string | null;
}

function formatPT(iso: string | null | undefined): string {
  if (!iso) return "Never";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(d)} PT`;
}

export default function SignInPage() {
  const [status, setStatus] = React.useState<AuthStatus | null>(null);
  const [devices, setDevices] = React.useState<DeviceItem[]>([]);
  const [setupCode, setSetupCode] = React.useState("");
  const [deviceName, setDeviceName] = React.useState("");
  const [inviteName, setInviteName] = React.useState("");
  const [issuedCode, setIssuedCode] = React.useState<{
    code: string;
    purpose: string;
    expires_at: string;
  } | null>(null);
  const [busy, setBusy] = React.useState<string | null>(null);
  const [message, setMessage] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const loadStatus = React.useCallback(async () => {
    try {
      const resp = await fetch("/api/v1/auth/status", {
        credentials: "include",
        cache: "no-store",
      });
      if (!resp.ok) throw new Error(`Status check failed (${resp.status})`);
      const data = (await resp.json()) as AuthStatus;
      setStatus(data);
      if (data.authenticated) {
        const meResp = await fetch("/api/v1/auth/me", {
          credentials: "include",
          cache: "no-store",
        });
        if (meResp.ok) {
          const meData = (await meResp.json()) as { devices?: DeviceItem[] };
          setDevices(meData.devices ?? []);
        }
      } else {
        setDevices([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach ContentOS API");
    }
  }, []);

  React.useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  async function handleSignIn() {
    setBusy("signin");
    setError(null);
    setMessage(null);
    try {
      const optResp = await fetch("/api/v1/auth/login/options", {
        method: "POST",
        credentials: "include",
      });
      const optBody = await optResp.json();
      if (!optResp.ok) throw new Error(optBody.detail ?? "Could not start passkey sign-in");

      const assertion = await getPasskeyAssertion(optBody.options);
      const verResp = await fetch("/api/v1/auth/login/verify", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          challenge_id: optBody.challenge_id,
          credential: assertion,
        }),
      });
      const verBody = await verResp.json();
      if (!verResp.ok) throw new Error(verBody.detail ?? "Passkey verification failed");

      setMessage(`Signed in as ${verBody.user.display_name}.`);
      await loadStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Passkey sign-in failed");
    } finally {
      setBusy(null);
    }
  }

  async function handleRegisterWithCode(e: React.FormEvent) {
    e.preventDefault();
    setBusy("register");
    setError(null);
    setMessage(null);
    try {
      const optResp = await fetch("/api/v1/auth/register/options", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ setup_code: setupCode.trim() }),
      });
      const optBody = await optResp.json();
      if (!optResp.ok) throw new Error(optBody.detail ?? "Invalid setup code");

      const credential = await createPasskeyCredential(optBody.options);
      const verResp = await fetch("/api/v1/auth/register/verify", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          challenge_id: optBody.challenge_id,
          credential,
          device_name: deviceName.trim() || "Phone passkey",
        }),
      });
      const verBody = await verResp.json();
      if (!verResp.ok) throw new Error(verBody.detail ?? "Passkey registration failed");

      setSetupCode("");
      setDeviceName("");
      setMessage(`Passkey registered for ${verBody.user.display_name}.`);
      await loadStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Passkey registration failed");
    } finally {
      setBusy(null);
    }
  }

  async function handleGenerateDeviceCode() {
    setBusy("device-code");
    setError(null);
    setMessage(null);
    try {
      const resp = await fetch("/api/v1/auth/devices/code", {
        method: "POST",
        credentials: "include",
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail ?? "Could not issue device code");
      setIssuedCode(body);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not issue device code");
    } finally {
      setBusy(null);
    }
  }

  async function handleInviteSecondPerson(e: React.FormEvent) {
    e.preventDefault();
    if (!inviteName.trim()) return;
    setBusy("invite");
    setError(null);
    setMessage(null);
    try {
      const resp = await fetch("/api/v1/auth/invite", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ display_name: inviteName.trim() }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail ?? "Could not create invite");
      setIssuedCode(body);
      setInviteName("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create invite");
    } finally {
      setBusy(null);
    }
  }

  async function handleSignOut() {
    setBusy("logout");
    setError(null);
    setIssuedCode(null);
    try {
      await fetch("/api/v1/auth/logout", {
        method: "POST",
        credentials: "include",
      });
      setMessage("Signed out. Your session has been revoked.");
      await loadStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign out failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <div className="mx-auto flex w-full max-w-[440px] flex-col gap-4 px-3 pb-12 pt-4">
        <header className="flex items-center justify-between gap-2">
          <Link
            href="/"
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-zinc-300 hover:bg-zinc-900"
          >
            <ArrowLeft className="h-4 w-4" />
            Command Center
          </Link>
          <Badge variant="neutral">
            <ShieldCheck className="mr-1 h-3.5 w-3.5 text-emerald-400" />
            2-person passkeys
          </Badge>
        </header>

        <div className="space-y-1 px-1">
          <h1 className="text-xl font-semibold tracking-tight text-zinc-50">
            ContentOS Sign-In
          </h1>
          <p className="text-sm text-zinc-400">
            Hardware passkeys protect every live factory route. Up to{" "}
            {status?.max_users ?? 2} people can be registered.
          </p>
        </div>

        {error && (
          <div
            role="alert"
            className="rounded-xl border border-red-500/40 bg-red-950/40 px-3.5 py-2.5 text-sm text-red-200"
          >
            {error}
          </div>
        )}

        {message && (
          <div
            role="status"
            className="flex items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-950/40 px-3.5 py-2.5 text-sm text-emerald-200"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{message}</span>
          </div>
        )}

        {status?.authenticated && status.user ? (
          <>
            <Card>
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="text-base">{status.user.display_name}</CardTitle>
                  <Badge variant="success">Signed in</Badge>
                </div>
                <CardDescription>
                  Role: {status.user.role === "owner" ? "Owner" : "Co-owner"} · Session expires{" "}
                  {formatPT(status.user.expires_at)}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2.5">
                <div className="text-xs font-medium uppercase tracking-wider text-zinc-400">
                  Registered passkeys ({devices.length})
                </div>
                {devices.map((d) => (
                  <div
                    key={d.credential_id}
                    className="flex items-center justify-between rounded-lg border border-zinc-800 bg-zinc-900/60 px-3 py-2 text-xs"
                  >
                    <div className="flex items-center gap-2">
                      <Smartphone className="h-4 w-4 text-zinc-400" />
                      <div>
                        <div className="font-medium text-zinc-100">{d.device_name}</div>
                        <div className="text-zinc-400">
                          Added {formatPT(d.created_at)}
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </CardContent>
              <CardFooter className="flex flex-wrap gap-2">
                <Link href="/" className="flex-1">
                  <Button variant="primary" size="md" className="w-full">
                    Open Home
                  </Button>
                </Link>
                <Link href="/intake" className="flex-1">
                  <Button variant="secondary" size="md" className="w-full">
                    Open Intake
                  </Button>
                </Link>
                <Button
                  variant="ghost"
                  size="md"
                  className="w-full text-red-300 hover:bg-red-950/50 hover:text-red-200"
                  disabled={busy === "logout"}
                  onClick={handleSignOut}
                >
                  <LogOut className="h-4 w-4" />
                  Sign out
                </Button>
              </CardFooter>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base">Add a second device</CardTitle>
                <CardDescription>
                  Generate a 15-minute one-time code to register your phone or laptop passkey.
                </CardDescription>
              </CardHeader>
              <CardFooter>
                <Button
                  variant="secondary"
                  size="md"
                  className="w-full"
                  disabled={busy === "device-code"}
                  onClick={handleGenerateDeviceCode}
                >
                  <PlusCircle className="h-4 w-4" />
                  Generate one-time device code
                </Button>
              </CardFooter>
            </Card>

            {status.user_count < status.max_users && (
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Invite second person</CardTitle>
                  <CardDescription>
                    {status.user_count} of {status.max_users} people registered. Issue a one-time
                    setup code for your co-owner.
                  </CardDescription>
                </CardHeader>
                <form onSubmit={handleInviteSecondPerson}>
                  <CardContent>
                    <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                      <span>Co-owner display name</span>
                      <input
                        type="text"
                        required
                        value={inviteName}
                        onChange={(e) => setInviteName(e.target.value)}
                        placeholder="e.g. Alex"
                        className="min-h-11 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none"
                      />
                    </label>
                  </CardContent>
                  <CardFooter>
                    <Button
                      type="submit"
                      variant="secondary"
                      size="md"
                      className="w-full"
                      disabled={busy === "invite"}
                    >
                      <UserPlus className="h-4 w-4" />
                      Create invite code
                    </Button>
                  </CardFooter>
                </form>
              </Card>
            )}

            {issuedCode && (
              <Card className="border-amber-500/40 bg-amber-950/20">
                <CardHeader>
                  <CardTitle className="text-base text-amber-200">
                    One-time setup code ({issuedCode.purpose.replace("_", " ")})
                  </CardTitle>
                  <CardDescription>
                    Enter this code on the new device before {formatPT(issuedCode.expires_at)}.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <div className="rounded-lg border border-amber-500/30 bg-zinc-950 px-3 py-3 text-center font-mono text-lg font-semibold tracking-widest text-amber-300">
                    {issuedCode.code}
                  </div>
                </CardContent>
              </Card>
            )}
          </>
        ) : (
          <>
            <Card>
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="text-base">Sign in with passkey</CardTitle>
                  <Badge variant={status?.needs_setup ? "warning" : "info"}>
                    {status?.needs_setup ? "First-time setup" : "Passkey ready"}
                  </Badge>
                </div>
                <CardDescription>
                  {status?.needs_setup
                    ? "No passkeys registered yet. Run the bootstrap CLI command to get your one-time setup code below."
                    : "Use Face ID, Touch ID, or your device passkey to unlock live controls."}
                </CardDescription>
              </CardHeader>
              <CardFooter>
                <Button
                  variant="primary"
                  size="md"
                  className="w-full"
                  disabled={busy !== null || Boolean(status?.needs_setup)}
                  onClick={handleSignIn}
                >
                  <KeyRound className="h-4 w-4" />
                  {busy === "signin" ? "Waiting for passkey..." : "Sign in with passkey"}
                </Button>
              </CardFooter>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base">
                  First-user setup or add a second device
                </CardTitle>
                <CardDescription>
                  Enter the one-time setup code from{" "}
                  <code className="rounded bg-zinc-900 px-1 py-0.5 text-xs text-zinc-200">
                    python -m contentos.auth bootstrap
                  </code>{" "}
                  or from your other signed-in device.
                </CardDescription>
              </CardHeader>
              <form onSubmit={handleRegisterWithCode}>
                <CardContent className="space-y-3">
                  <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                    <span>One-time setup code</span>
                    <input
                      type="text"
                      required
                      value={setupCode}
                      onChange={(e) => setSetupCode(e.target.value)}
                      placeholder="XXXX-XXXX-XXXX-XXXX"
                      autoCapitalize="characters"
                      autoComplete="one-time-code"
                      className="min-h-11 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 font-mono text-sm uppercase tracking-wider text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none"
                    />
                  </label>
                  <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                    <span>Device label</span>
                    <input
                      type="text"
                      value={deviceName}
                      onChange={(e) => setDeviceName(e.target.value)}
                      placeholder="e.g. Gautam's iPhone"
                      className="min-h-11 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none"
                    />
                  </label>
                </CardContent>
                <CardFooter>
                  <Button
                    type="submit"
                    variant="secondary"
                    size="md"
                    className="w-full"
                    disabled={busy !== null}
                  >
                    <Smartphone className="h-4 w-4" />
                    {busy === "register" ? "Creating passkey..." : "Register passkey"}
                  </Button>
                </CardFooter>
              </form>
            </Card>
          </>
        )}
      </div>
    </div>
  );
}
