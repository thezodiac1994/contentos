"use client";

import * as React from "react";
import Link from "next/link";
import { ArrowLeft, CheckCircle2, ClipboardPaste, Copy, KeyRound } from "lucide-react";
import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle } from "@contentos/ui";

interface PacketRequest {
  video_id: string;
  title: string | null;
  channel_name: string;
  state: string;
  step: "packaging_ideas" | "scene_script";
  channel_paused: boolean;
  hold_reason: string | null;
  input_id: string | null;
  prompt: string | null;
  packet_waiting: boolean;
  problem: string | null;
}

const STEP_LABEL = { packaging_ideas: "Packaging", scene_script: "Script" } as const;

const AREA =
  "w-full rounded-lg border border-zinc-800 bg-zinc-950 p-2.5 font-mono text-xs text-zinc-200 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none";

function RequestCard({ item, onStored }: { item: PacketRequest; onStored: () => Promise<void> }) {
  const [packet, setPacket] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [message, setMessage] = React.useState<string | null>(null);
  const [copied, setCopied] = React.useState(false);
  const promptRef = React.useRef<HTMLTextAreaElement>(null);
  const label = STEP_LABEL[item.step];

  async function copyPrompt() {
    try {
      await navigator.clipboard.writeText(item.prompt ?? "");
      setCopied(true);
    } catch {
      // Clipboard access needs HTTPS or localhost; select the text so it can be copied by hand.
      promptRef.current?.closest("details")?.setAttribute("open", "");
      promptRef.current?.select();
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const resp = await fetch("/api/v1/gemini/packets", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ video_id: item.video_id, step: item.step, packet }),
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(typeof body.detail === "string" ? body.detail : `Could not save the packet (${resp.status})`);
      }
      setPacket("");
      setMessage(
        body.hold_reason
          ? `Packet saved. The video is still held: ${body.hold_reason}`
          : "Packet saved. The pipeline will use it for this step.",
      );
      await onStored();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the packet");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <Badge variant="info">{label}</Badge>
          {item.packet_waiting && <Badge variant="success">Packet waiting</Badge>}
        </div>
        <CardTitle className="text-base">{item.title ?? "Untitled video"}</CardTitle>
        <CardDescription>
          {item.channel_name} · {item.state.replace(/_/g, " ")}
          {item.channel_paused ? " · channel paused, so the step has not run yet" : ""}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {item.hold_reason && <p className="text-xs text-amber-200">Held: {item.hold_reason}</p>}
        {item.problem && <p className="text-xs text-amber-200">{item.problem}</p>}
        {item.prompt && (
          <form onSubmit={submit} className="space-y-3">
            <Button type="button" variant="secondary" size="md" className="w-full" onClick={copyPrompt}>
              <Copy className="h-4 w-4" />
              {copied ? "Copied" : "Copy for Gemini"}
            </Button>
            <details className="text-xs text-zinc-400">
              <summary className="min-h-9 cursor-pointer py-2">Show the prompt (input {item.input_id})</summary>
              <textarea ref={promptRef} readOnly rows={8} value={item.prompt} aria-label="Prompt" className={AREA} />
            </details>
            <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
              <span>Gemini&apos;s answer for {label.toLowerCase()}</span>
              <textarea
                required
                rows={6}
                value={packet}
                onChange={(e) => setPacket(e.target.value)}
                placeholder='{"step": "…", "input_id": "…", "output": {…}}'
                className={AREA}
              />
            </label>
            {error && (
              <p role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 px-3 py-2 text-xs text-red-200">
                {error}
              </p>
            )}
            <Button type="submit" variant="primary" size="md" className="w-full" disabled={busy || !packet.trim()}>
              <ClipboardPaste className="h-4 w-4" />
              {busy ? "Checking..." : "Save packet"}
            </Button>
          </form>
        )}
        {message && (
          <p role="status" className="flex items-center gap-2 text-xs text-emerald-200">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            {message}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

export default function GeminiPage() {
  const [requests, setRequests] = React.useState<PacketRequest[] | null>(null);
  const [unauth, setUnauth] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    try {
      const resp = await fetch("/api/v1/gemini/requests", { credentials: "include", cache: "no-store" });
      if (resp.status === 401) {
        setUnauth(true);
        setRequests(null);
        return;
      }
      if (!resp.ok) throw new Error(`Failed to load (${resp.status})`);
      setRequests(((await resp.json()) as { requests: PacketRequest[] }).requests);
      setUnauth(false);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load");
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <div className="mx-auto flex w-full max-w-[440px] flex-col gap-4 px-3 pb-16 pt-4">
        <header className="flex items-center justify-between gap-2">
          <Link href="/intake" className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-zinc-300 hover:bg-zinc-900">
            <ArrowLeft className="h-4 w-4" />
            Intake
          </Link>
          <Button type="button" variant="secondary" size="sm" onClick={() => void load()}>
            Refresh
          </Button>
        </header>
        <div className="space-y-1 px-1">
          <h1 className="text-xl font-semibold tracking-tight text-zinc-50">Gemini packets</h1>
          <p className="text-sm text-zinc-400">
            Copy a prompt into the Gemini app, then paste the answer back. A saved packet replaces the paid model
            call for that step.
          </p>
        </div>
        {unauth && (
          <Card className="border-amber-500/40 bg-amber-950/20">
            <CardHeader>
              <CardTitle className="text-base text-amber-200">Passkey sign-in required</CardTitle>
              <CardDescription>Sign in with your passkey to see videos and paste packets.</CardDescription>
            </CardHeader>
            <CardContent>
              <Link href="/signin" className="w-full">
                <Button variant="primary" size="md" className="w-full">
                  <KeyRound className="h-4 w-4" />
                  Sign in with passkey
                </Button>
              </Link>
            </CardContent>
          </Card>
        )}
        {error && (
          <div role="alert" className="rounded-xl border border-red-500/40 bg-red-950/40 px-3.5 py-2.5 text-sm text-red-200">
            {error}
          </div>
        )}
        {requests?.length === 0 && (
          <p className="px-1 text-sm text-zinc-400">No video is waiting on packaging or a script.</p>
        )}
        {requests?.map((item) => (
          <RequestCard key={`${item.video_id}:${item.step}`} item={item} onStored={load} />
        ))}
      </div>
    </div>
  );
}
