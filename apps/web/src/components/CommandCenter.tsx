"use client";

import * as React from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  Bell,
  CheckCircle2,
  ChevronDown,
  Clock,
  Copy,
  DollarSign,
  Film,
  Home,
  KeyRound,
  Layers,
  MailCheck,
  MailWarning,
  MoreHorizontal,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Tv,
  Undo2,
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
  ConfirmSheet,
  ProgressBar,
} from "@contentos/ui";
import { contentosApi } from "@/lib/api/client";
import { allowedButtonsForBreaker, createInitialDemoData } from "@/lib/api/demo-data";
import type {
  AlertActionKind,
  BreakerCardItem,
  EvidenceLevel,
  HomeCommandCenterData,
  HomeVideoItem,
} from "@/lib/api/types";

const BREAKER_LABELS: Record<NonNullable<BreakerCardItem["breaker"]>, string> = {
  provenance: "Breaker 1 · Provenance",
  brand_safety_or_claim: "Breaker 2 · Brand Safety / Claim",
  spend_cap: "Breaker 3 · Spend Cap",
  quality_floor: "Breaker 4 · Quality Floor",
  structural_approval: "Breaker 5 · Structural",
};

const EVIDENCE_LABELS: Record<EvidenceLevel, string> = {
  api_only: "API only",
  api_and_mailbox: "API + mailbox",
  human_attested: "Studio attested",
};

function formatPacificTime(iso: string | null | undefined): string {
  if (!iso) return "Unscheduled";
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

function formatDuration(seconds: number | null | undefined): string {
  if (!seconds || seconds <= 0) return "--:--";
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function formatBarScore(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(2)));
}

type CritiqueFeedbackSections =
  | BreakerCardItem["critique_feedback"]
  | HomeVideoItem["critique_feedback"];

function formatCritiqueCopyText(sections: NonNullable<CritiqueFeedbackSections>): string {
  return sections
    .map((section) => {
      const header = `${section.label} (${formatBarScore(section.score)} / ${formatBarScore(section.threshold)})`;
      if (!section.lines.length) {
        return header;
      }
      return [header, ...section.lines.map((line) => `  ${line}`)].join("\n");
    })
    .join("\n\n");
}

function ExpandableCritiqueFeedback({ sections }: { sections?: CritiqueFeedbackSections }) {
  const [copied, setCopied] = React.useState(false);
  const preRef = React.useRef<HTMLPreElement>(null);

  if (!sections?.length) return null;

  const copyText = formatCritiqueCopyText(sections);

  async function copyFeedback() {
    try {
      await navigator.clipboard.writeText(copyText);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      preRef.current?.closest("details")?.setAttribute("open", "");
      const range = document.createRange();
      range.selectNodeContents(preRef.current!);
      const sel = window.getSelection();
      sel?.removeAllRanges();
      sel?.addRange(range);
    }
  }

  return (
    <details className="group mt-2">
      <summary className="cursor-pointer list-none text-xs font-medium text-rose-100/90 [&::-webkit-details-marker]:hidden">
        <span className="inline-flex items-center gap-1.5">
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-rose-300 transition-transform group-open:rotate-180" />
          Full critique
          <span className="font-normal text-rose-200/70">({sections.length} checks)</span>
        </span>
      </summary>
      <div className="mt-2 flex flex-col gap-2">
        <div className="flex justify-end">
          <Button type="button" variant="secondary" size="sm" onClick={copyFeedback}>
            <Copy className="h-3.5 w-3.5" />
            {copied ? "Copied" : "Copy feedback"}
          </Button>
        </div>
        <pre
          ref={preRef}
          className="max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-rose-800/40 bg-zinc-950/80 p-2.5 font-mono text-[11px] leading-relaxed text-rose-50/95 select-all"
        >
          {copyText}
        </pre>
      </div>
    </details>
  );
}

function FailedBars({
  bars,
}: {
  bars?: BreakerCardItem["failed_bars"] | HomeVideoItem["failed_bars"];
}) {
  if (!bars?.length) return null;
  return (
    <ul className="mt-2 flex flex-col gap-1" aria-label="Failed quality bars">
      {bars.map((bar) => (
        <li
          key={bar.kind}
          className="flex items-baseline justify-between gap-3 rounded-lg border border-rose-800/40 bg-rose-950/25 px-2.5 py-1.5 text-xs"
        >
          <span className="text-rose-100">{bar.label}</span>
          <span className="shrink-0 font-mono text-rose-50">
            {formatBarScore(bar.score)} / {formatBarScore(bar.threshold)}
          </span>
        </li>
      ))}
    </ul>
  );
}

function HoldCritiqueDetails({
  bars,
  feedback,
}: {
  bars?: BreakerCardItem["failed_bars"] | HomeVideoItem["failed_bars"];
  feedback?: CritiqueFeedbackSections;
}) {
  return (
    <>
      <FailedBars bars={bars} />
      <ExpandableCritiqueFeedback sections={feedback} />
    </>
  );
}

function actionButtonLabel(breaker: BreakerCardItem["breaker"], action: AlertActionKind): string {
  if (action === "approve") {
    if (breaker === "brand_safety_or_claim") return "Approve (Studio)";
    if (breaker === "spend_cap") return "Approve (+cap)";
    if (breaker === "quality_floor") return "Accept score";
    return "Approve";
  }
  if (action === "retry") return "Retry";
  if (action === "kill") return "Kill";
  if (action === "pause_channel") return "Pause channel";
  return "Undo";
}

interface PendingKill {
  alertId: string;
  token: string;
  title: string;
  channelName: string;
}

const NAV_ITEMS = [
  { id: "home", label: "Home", icon: Home, active: true },
  { id: "pipeline", label: "Pipeline", icon: Layers, active: false },
  { id: "alerts", label: "Alerts", icon: Bell, active: false },
  { id: "channels", label: "Channels", icon: Tv, active: false },
  { id: "more", label: "More", icon: MoreHorizontal, active: false },
] as const;

export function CommandCenter({
  initialData,
}: {
  initialData?: HomeCommandCenterData | null;
}) {
  const [data, setData] = React.useState<HomeCommandCenterData | null>(() => {
    if (initialData) return initialData;
    return contentosApi.mode === "demo" ? createInitialDemoData() : null;
  });
  const [error, setError] = React.useState<string | null>(null);
  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [toast, setToast] = React.useState<string | null>(null);
  const [pendingKill, setPendingKill] = React.useState<PendingKill | null>(null);
  const [expandedVideoId, setExpandedVideoId] = React.useState<string | null>(() => {
    const seed = initialData ?? (contentosApi.mode === "demo" ? createInitialDemoData() : null);
    return seed?.todays_videos.find((v) => v.preview_url)?.video_id ?? null;
  });

  React.useEffect(() => {
    if (initialData || contentosApi.mode === "demo") return;
    let mounted = true;
    contentosApi
      .getHome()
      .then((res) => {
        if (!mounted) return;
        setData(res);
        const firstPlayable = res.todays_videos.find((v) => v.preview_url);
        if (firstPlayable) {
          setExpandedVideoId(firstPlayable.video_id);
        }
      })
      .catch((err: unknown) => {
        if (!mounted) return;
        setError(err instanceof Error ? err.message : "Failed to load Command Center");
      });
    return () => {
      mounted = false;
    };
  }, [initialData]);

  const showToast = React.useCallback((message: string) => {
    setToast(message);
    window.setTimeout(() => {
      setToast((prev) => (prev === message ? null : prev));
    }, 3200);
  }, []);

  const handleBreakerAction = async (
    breaker: BreakerCardItem,
    action: AlertActionKind,
    token: string,
  ) => {
    if (action === "kill") {
      setPendingKill({
        alertId: breaker.id,
        token,
        title: breaker.title,
        channelName: breaker.channel_name ?? "Factory",
      });
      return;
    }
    setBusyId(breaker.id);
    try {
      const res = await contentosApi.applyBreakerAction(breaker.id, action, token);
      setData(res.data);
      showToast(res.message);
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusyId(null);
    }
  };

  const confirmKill = async () => {
    if (!pendingKill) return;
    setBusyId(pendingKill.alertId);
    try {
      const res = await contentosApi.applyBreakerAction(
        pendingKill.alertId,
        "kill",
        pendingKill.token,
      );
      setData(res.data);
      showToast(res.message);
      setPendingKill(null);
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : "Kill failed");
    } finally {
      setBusyId(null);
    }
  };

  const handleUndoMutation = async (mutationId: string) => {
    setBusyId(mutationId);
    try {
      const res = await contentosApi.undoRsiMutation(mutationId);
      setData(res.data);
      showToast(res.message);
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : "Undo failed");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleFactory = async () => {
    setBusyId("factory");
    try {
      const next = await contentosApi.toggleFactoryPause();
      setData(next);
      showToast(
        next.heartbeat.status === "running" ? "Factory resumed." : "Factory paused.",
      );
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : "Toggle failed");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleChannel = async (channelId: string, currentAutopilot: string) => {
    const nextAction = currentAutopilot === "paused" ? "resume" : "pause";
    setBusyId(`ch:${channelId}`);
    try {
      const res = await contentosApi.setChannelAutopilot(channelId, nextAction);
      setData(res.data);
      showToast(res.message);
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : "Channel update failed");
    } finally {
      setBusyId(null);
    }
  };

  const handleResetDemo = () => {
    const fresh = contentosApi.resetDemo();
    setData(fresh);
    showToast("Demo data reset.");
  };

  if (error === "AUTH_REQUIRED") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-4">
        <Card className="w-full max-w-[360px]">
          <CardHeader>
            <CardTitle className="text-base">Passkey sign-in required</CardTitle>
            <CardDescription>
              All live ContentOS routes require a registered passkey session.
            </CardDescription>
          </CardHeader>
          <CardFooter>
            <Link href="/signin" className="w-full">
              <Button variant="primary" size="md" className="w-full">
                <KeyRound className="h-4 w-4" />
                Sign in with passkey
              </Button>
            </Link>
          </CardFooter>
        </Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-4 text-sm text-rose-300">
        {error}
      </div>
    );
  }

  if (!data) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 text-sm text-zinc-400">
        Loading Command Center...
      </div>
    );
  }

  const openBreakers = data.breakers.filter((b) => b.status === "open");
  const resolvedBreakers = data.breakers.filter((b) => b.status !== "open");
  const isRunning = data.heartbeat.status === "running";
  const isFrozen = data.heartbeat.status === "frozen";

  return (
    <div className="min-h-screen bg-zinc-950 pb-24 lg:pb-10">
      {/* Top sticky header */}
      <header className="sticky top-0 z-30 border-b border-zinc-800/90 bg-zinc-950/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-emerald-500 text-zinc-950 font-bold text-sm">
              C
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h1 className="truncate text-base font-semibold tracking-tight text-zinc-100">
                  ContentOS
                </h1>
                <Badge variant={isFrozen ? "danger" : isRunning ? "success" : "warning"}>
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      isFrozen ? "bg-rose-400" : isRunning ? "bg-emerald-400" : "bg-amber-400"
                    }`}
                  />
                  {isFrozen ? "Frozen" : isRunning ? "Running" : "Paused"}
                </Badge>
              </div>
              <p className="truncate text-[11px] text-zinc-400">Mobile Command Center</p>
            </div>
          </div>

          {/* Desktop inline nav (only Home active in M1; no placeholder routes) */}
          <nav aria-label="Primary" className="hidden lg:flex items-center gap-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.id}
                  type="button"
                  disabled={!item.active}
                  aria-current={item.active ? "page" : undefined}
                  aria-disabled={!item.active}
                  title={item.active ? "Home" : "Coming in Milestone 2"}
                  className={
                    item.active
                      ? "inline-flex items-center gap-1.5 rounded-lg bg-zinc-800 px-3 py-1.5 text-xs font-medium text-zinc-100"
                      : "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-zinc-500 cursor-not-allowed"
                  }
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{item.label}</span>
                  {item.id === "alerts" && openBreakers.length > 0 && (
                    <span className="ml-0.5 rounded-full bg-rose-500/20 px-1.5 py-0.2 text-[10px] text-rose-300">
                      {openBreakers.length}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Passkey auth seam / Live DB indicator */}
          <div className="flex items-center gap-2 shrink-0">
            {data.mode === "live" && (
              <Badge variant="success" className="uppercase tracking-wider text-[10px]">
                Live DB
              </Badge>
            )}
            <span
              className="hidden sm:inline-flex items-center gap-1 rounded-full border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-400"
              title="WebAuthn passkey login plugs in here via apps/api"
            >
              <KeyRound className="h-3 w-3 text-zinc-500" />
              Passkey seam
            </span>
          </div>
        </div>

        {/* Clearly labelled Demo Data mode bar (hidden in Live DB mode) */}
        {data.mode === "demo" && (
          <div className="border-t border-amber-500/25 bg-amber-950/40">
            <div className="mx-auto flex max-w-6xl items-center justify-between gap-2 px-4 py-1.5 text-xs text-amber-200">
              <div className="flex items-center gap-2 min-w-0">
                <Badge variant="warning" className="shrink-0 uppercase tracking-wider text-[10px]">
                  Demo Data
                </Badge>
                <span className="truncate text-amber-200/90">
                  Simulated local state while backend API is disconnected.
                </span>
              </div>
              <button
                type="button"
                onClick={handleResetDemo}
                className="inline-flex shrink-0 items-center gap-1 rounded-md border border-amber-500/30 bg-amber-950/70 px-2 py-0.5 text-[11px] font-medium text-amber-200 hover:bg-amber-900/70"
              >
                <RotateCcw className="h-3 w-3" />
                Reset
              </button>
            </div>
          </div>
        )}
      </header>

      {/* Live feedback toast */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="fixed bottom-20 left-1/2 z-40 -translate-x-1/2 rounded-full border border-emerald-500/40 bg-zinc-900/95 px-4 py-2 text-xs font-medium text-emerald-200 shadow-lg lg:bottom-6"
        >
          {toast}
        </div>
      )}

      {/* Main content grid: 390px single-column first, 2-column split on desktop */}
      <main className="mx-auto max-w-6xl px-4 pt-4">
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-start">
          {/* Left / primary column on desktop: Breakers + Today's Videos */}
          <div className="flex flex-col gap-4 lg:col-span-7">
            {/* Mobile-only Heartbeat placement at very top of 390px feed */}
            <div className="lg:hidden">
              <HeartbeatCard
                data={data}
                openBreakersCount={openBreakers.length}
                busy={busyId === "factory"}
                onToggle={handleToggleFactory}
              />
            </div>

            {/* Circuit-Breaker Triage */}
            <section aria-labelledby="breakers-heading" className="flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-rose-400" />
                  <h2 id="breakers-heading" className="text-sm font-semibold text-zinc-100">
                    Circuit Breakers
                  </h2>
                </div>
                <Badge variant={openBreakers.length > 0 ? "danger" : "success"}>
                  {openBreakers.length > 0 ? `${openBreakers.length} held` : "All clear"}
                </Badge>
              </div>

              {openBreakers.length === 0 ? (
                <Card>
                  <CardContent className="flex items-center gap-3 py-5">
                    <CheckCircle2 className="h-5 w-5 text-emerald-400 shrink-0" />
                    <div>
                      <p className="text-sm font-medium text-zinc-100">No open holds</p>
                      <p className="text-xs text-zinc-400">
                        All channels are running autonomously without human blocks.
                      </p>
                    </div>
                  </CardContent>
                </Card>
              ) : (
                openBreakers.map((breaker) => {
                  const allowed = allowedButtonsForBreaker(
                    breaker.breaker,
                    Boolean(breaker.is_strike_freeze),
                  );
                  const visibleActions = breaker.actions.filter((a) =>
                    allowed.includes(a.action),
                  );
                  const isBusy = busyId === breaker.id;

                  return (
                    <Card key={breaker.id} className="border-rose-500/30 bg-zinc-900/90">
                      <CardHeader className="pb-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <Badge variant="danger">
                            {breaker.breaker ? BREAKER_LABELS[breaker.breaker] : "Action needed"}
                          </Badge>
                          <span className="text-[11px] text-zinc-400">
                            {breaker.channel_name ?? "Factory"} ·{" "}
                            {formatPacificTime(breaker.created_at)}
                          </span>
                        </div>
                        <CardTitle className="pt-1 text-base text-zinc-50">
                          {breaker.title}
                        </CardTitle>
                        <CardDescription className="text-zinc-300">{breaker.body}</CardDescription>
                        <HoldCritiqueDetails
                          bars={breaker.failed_bars}
                          feedback={breaker.critique_feedback}
                        />
                      </CardHeader>
                      <CardFooter className="grid grid-cols-2 gap-2 pt-2 sm:flex sm:flex-wrap">
                        {visibleActions.map((act) => {
                          const variant =
                            act.action === "approve"
                              ? "primary"
                              : act.action === "kill"
                                ? "destructive"
                                : act.action === "pause_channel"
                                  ? "outline"
                                  : "secondary";
                          return (
                            <Button
                              key={act.token}
                              variant={variant}
                              size="sm"
                              disabled={isBusy}
                              onClick={() =>
                                handleBreakerAction(breaker, act.action, act.token)
                              }
                              className="w-full sm:w-auto"
                            >
                              {actionButtonLabel(breaker.breaker, act.action)}
                            </Button>
                          );
                        })}
                      </CardFooter>
                    </Card>
                  );
                })
              )}

              {resolvedBreakers.length > 0 && (
                <div className="flex flex-col gap-2">
                  {resolvedBreakers.map((breaker) => (
                    <div
                      key={breaker.id}
                      className="flex items-center justify-between gap-2 rounded-xl border border-zinc-800/80 bg-zinc-900/40 px-3.5 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <p className="truncate font-medium text-zinc-300">{breaker.title}</p>
                        <p className="truncate text-zinc-500">
                          {breaker.channel_name} · {breaker.actioned_result ?? "Handled"}
                        </p>
                      </div>
                      <Badge variant="success" className="shrink-0">
                        Handled
                      </Badge>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Today's Videos with Inline Playback */}
            <section aria-labelledby="videos-heading" className="flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Film className="h-4 w-4 text-sky-400" />
                  <h2 id="videos-heading" className="text-sm font-semibold text-zinc-100">
                    Today&apos;s Videos
                  </h2>
                </div>
                <span className="text-xs text-zinc-400">
                  {data.todays_videos.length} in flight
                </span>
              </div>

              <div className="flex flex-col gap-3">
                {data.todays_videos.map((video) => (
                  <VideoCard
                    key={video.video_id}
                    video={video}
                    expanded={expandedVideoId === video.video_id}
                    onTogglePlayer={() =>
                      setExpandedVideoId((prev) =>
                        prev === video.video_id ? null : video.video_id,
                      )
                    }
                  />
                ))}
              </div>
            </section>
          </div>

          {/* Right / secondary column on desktop: Heartbeat, Spend Meter, RSI Auto-Mutations */}
          <div className="flex flex-col gap-4 lg:col-span-5">
            <div className="hidden lg:block">
              <HeartbeatCard
                data={data}
                openBreakersCount={openBreakers.length}
                busy={busyId === "factory"}
                onToggle={handleToggleFactory}
              />
            </div>

            {/* Spend Meter */}
            <Card aria-labelledby="spend-heading">
              <CardHeader>
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <DollarSign className="h-4 w-4 text-emerald-400" />
                    <CardTitle id="spend-heading">Spend Meter</CardTitle>
                  </div>
                  <Badge variant="neutral">Hard caps enforced</Badge>
                </div>
              </CardHeader>
              <CardContent className="flex flex-col gap-4">
                <div className="flex flex-col gap-1.5">
                  <div className="flex items-baseline justify-between text-xs">
                    <span className="text-zinc-400">Today</span>
                    <span className="font-mono font-semibold text-zinc-100">
                      ${data.spend.day_spent_usd.toFixed(2)}{" "}
                      <span className="font-normal text-zinc-500">
                        / ${data.spend.day_cap_usd.toFixed(2)}
                      </span>
                    </span>
                  </div>
                  <ProgressBar
                    value={data.spend.day_spent_usd}
                    max={data.spend.day_cap_usd}
                    label="Daily spend"
                  />
                </div>

                <div className="flex flex-col gap-1.5">
                  <div className="flex items-baseline justify-between text-xs">
                    <span className="text-zinc-400">This month</span>
                    <span className="font-mono font-semibold text-zinc-100">
                      ${data.spend.month_spent_usd.toFixed(2)}{" "}
                      <span className="font-normal text-zinc-500">
                        / ${data.spend.month_cap_usd.toFixed(2)}
                      </span>
                    </span>
                  </div>
                  <ProgressBar
                    value={data.spend.month_spent_usd}
                    max={data.spend.month_cap_usd}
                    label="Monthly spend"
                  />
                </div>

                <div className="border-t border-zinc-800/80 pt-3">
                  <p className="mb-2 text-[11px] font-medium uppercase tracking-wider text-zinc-500">
                    Top 3 costliest videos
                  </p>
                  <ul className="flex flex-col gap-2">
                    {data.spend.costliest_videos.slice(0, 3).map((item) => (
                      <li
                        key={item.video_id}
                        className="flex items-center justify-between gap-2 text-xs"
                      >
                        <span className="truncate text-zinc-300">{item.title}</span>
                        <span className="shrink-0 font-mono text-zinc-200">
                          ${item.cost_usd.toFixed(2)}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              </CardContent>
            </Card>

            {/* Recent Automatic Changes (RSI) with 1-tap Undo */}
            <Card aria-labelledby="rsi-heading">
              <CardHeader>
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Sparkles className="h-4 w-4 text-violet-400" />
                    <CardTitle id="rsi-heading">Recent Automatic Changes</CardTitle>
                  </div>
                  <Badge variant="neutral">Bounded RSI</Badge>
                </div>
                <CardDescription>
                  Safe micro-mutations applied automatically. Tap Undo to roll back immediately.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                {data.rsi_mutations.map((mut) => {
                  const rolledBack = mut.status === "rolled_back";
                  return (
                    <div
                      key={mut.id}
                      className="rounded-xl border border-zinc-800/90 bg-zinc-950/60 p-3"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-[11px] text-zinc-400">
                            {mut.channel_name} · {formatPacificTime(mut.applied_at)}
                          </p>
                          <p className="mt-0.5 font-mono text-xs font-medium text-zinc-100">
                            {mut.param_path}
                          </p>
                        </div>
                        {rolledBack ? (
                          <Badge variant="neutral" className="shrink-0">
                            Rolled back
                          </Badge>
                        ) : (
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={busyId === mut.id}
                            onClick={() => handleUndoMutation(mut.id)}
                            className="shrink-0 min-h-[34px] px-2.5"
                          >
                            <Undo2 className="h-3.5 w-3.5" />
                            Undo
                          </Button>
                        )}
                      </div>
                      <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
                        <span className="rounded bg-zinc-800 px-2 py-0.5 font-mono text-zinc-400 line-through">
                          {mut.old_value}
                        </span>
                        <span className="text-zinc-500">-&gt;</span>
                        <span className="rounded bg-emerald-950/70 px-2 py-0.5 font-mono text-emerald-300 border border-emerald-700/40">
                          {mut.new_value}
                        </span>
                      </div>
                      <p className="mt-2 text-xs leading-relaxed text-zinc-400">{mut.reason}</p>
                    </div>
                  );
                })}
              </CardContent>
            </Card>

            {data.channels && data.channels.length > 0 && (
              <Card>
                <CardHeader>
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle className="flex items-center gap-2 text-base">
                      <Tv className="h-4 w-4 text-zinc-400" />
                      Channels
                    </CardTitle>
                    <Link
                      href="/intake"
                      className="text-xs font-medium text-sky-400 hover:text-sky-300"
                    >
                      Intake &rarr;
                    </Link>
                  </div>
                  <CardDescription>
                    Pause or resume an individual channel without changing the rest of the factory.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-2.5">
                  {data.channels.map((ch) => {
                    const paused = ch.autopilot === "paused";
                    return (
                      <div
                        key={ch.channel_id}
                        className="flex items-center justify-between gap-3 rounded-xl border border-zinc-800/80 bg-zinc-900/50 p-3"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <p className="truncate text-sm font-medium text-zinc-100">
                              {ch.brand_name}
                            </p>
                            <Badge variant={paused ? "warning" : "success"}>
                              {paused ? "Paused" : ch.autopilot.replace(/_/g, " ")}
                            </Badge>
                          </div>
                          {ch.needs_consent && paused && (
                            <p className="mt-0.5 text-[11px] text-amber-300">
                              Needs YouTube autopilot consent before resuming.
                            </p>
                          )}
                        </div>
                        <Button
                          variant={paused ? "primary" : "outline"}
                          size="sm"
                          disabled={busyId === `ch:${ch.channel_id}` || (paused && ch.needs_consent)}
                          onClick={() => handleToggleChannel(ch.channel_id, ch.autopilot)}
                          className="shrink-0 min-h-[36px] px-3"
                        >
                          {paused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
                          {paused ? "Resume" : "Pause"}
                        </Button>
                      </div>
                    );
                  })}
                </CardContent>
              </Card>
            )}
          </div>
        </div>
      </main>

      {/* Mobile bottom tab bar (390px first; only Home active in M1) */}
      <nav
        aria-label="Bottom navigation"
        className="safe-bottom fixed inset-x-0 bottom-0 z-30 border-t border-zinc-800 bg-zinc-950/95 backdrop-blur-md lg:hidden"
      >
        <div className="mx-auto grid max-w-md grid-cols-5 px-2 pt-1.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                disabled={!item.active}
                aria-current={item.active ? "page" : undefined}
                aria-disabled={!item.active}
                className={
                  item.active
                    ? "relative flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-xl text-emerald-400"
                    : "relative flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-xl text-zinc-600 cursor-not-allowed"
                }
              >
                <Icon className="h-5 w-5" />
                <span className="text-[10px] font-medium">{item.label}</span>
                {item.id === "alerts" && openBreakers.length > 0 && (
                  <span className="absolute right-3 top-1.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-500 px-1 text-[9px] font-bold text-white">
                    {openBreakers.length}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </nav>

      {/* Kill 1-step confirmation sheet */}
      <ConfirmSheet
        open={pendingKill !== null}
        title="Confirm Kill"
        description={
          pendingKill
            ? `Permanently cancel "${pendingKill.title}" on ${pendingKill.channelName}? Everything else in the factory keeps running.`
            : ""
        }
        confirmLabel="Confirm Kill"
        cancelLabel="Keep Held"
        destructive
        busy={pendingKill !== null && busyId === pendingKill.alertId}
        onConfirm={confirmKill}
        onCancel={() => setPendingKill(null)}
      />
    </div>
  );
}

function HeartbeatCard({
  data,
  openBreakersCount,
  busy,
  onToggle,
}: {
  data: HomeCommandCenterData;
  openBreakersCount: number;
  busy: boolean;
  onToggle: () => void;
}) {
  const isRunning = data.heartbeat.status === "running";
  return (
    <Card aria-labelledby="heartbeat-heading">
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Activity className="h-4 w-4 text-emerald-400" />
            <CardTitle id="heartbeat-heading">Factory Heartbeat</CardTitle>
          </div>
          <Button
            variant={isRunning ? "outline" : "primary"}
            size="sm"
            disabled={busy}
            onClick={onToggle}
            className="min-h-[34px] px-3"
          >
            {isRunning ? (
              <>
                <Pause className="h-3.5 w-3.5" />
                Pause
              </>
            ) : (
              <>
                <Play className="h-3.5 w-3.5" />
                Resume
              </>
            )}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="grid grid-cols-3 gap-2">
          <div className="rounded-xl border border-zinc-800 bg-zinc-950/60 p-2.5">
            <p className="text-[10px] uppercase tracking-wider text-zinc-500">Workers</p>
            <p className="mt-0.5 text-base font-semibold text-zinc-100">
              {data.heartbeat.active_workers}
            </p>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-950/60 p-2.5">
            <p className="text-[10px] uppercase tracking-wider text-zinc-500">Open Holds</p>
            <p
              className={`mt-0.5 text-base font-semibold ${
                openBreakersCount > 0 ? "text-rose-400" : "text-emerald-400"
              }`}
            >
              {openBreakersCount}
            </p>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-950/60 p-2.5">
            <p className="text-[10px] uppercase tracking-wider text-zinc-500">Mail Path</p>
            <div className="mt-1 flex items-center gap-1 text-xs font-medium">
              {data.heartbeat.mail_path_alive ? (
                <>
                  <MailCheck className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                  <span className="text-emerald-300">Alive</span>
                </>
              ) : (
                <>
                  <MailWarning className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                  <span className="text-amber-300">Down</span>
                </>
              )}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {Object.entries(data.heartbeat.jobs_by_stage).map(([stage, count]) => (
            <Badge key={stage} variant="default">
              {stage}: {count}
            </Badge>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

function VideoCard({
  video,
  expanded,
  onTogglePlayer,
}: {
  video: HomeVideoItem;
  expanded: boolean;
  onTogglePlayer: () => void;
}) {
  const isShort = video.kind !== "long_form";
  const showCleanSoak = video.hold === null && Boolean(video.soak_signal_label);

  return (
    <Card>
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
            <Badge variant="info">{isShort ? "Short 9:16" : "Long-form 16:9"}</Badge>
            <Badge variant="default">{video.stage}</Badge>
            <Badge variant="neutral">
              {video.privacy === "not_uploaded" ? "local" : video.privacy}
            </Badge>
            {video.hold && <Badge variant="danger">Held</Badge>}
          </div>
          <span className="shrink-0 font-mono text-xs text-zinc-300">
            ${video.cost_usd.toFixed(2)}
          </span>
        </div>
        <CardTitle className="pt-1 text-base text-zinc-50">
          {video.title ?? video.video_id}
        </CardTitle>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-zinc-400">
          <span>{video.channel_name}</span>
          <span>{formatDuration(video.duration_sec)}</span>
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3 w-3" />
            Slot: {formatPacificTime(video.publish_slot_at)}
          </span>
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-3">
        {video.hold ? (
          <div className="rounded-xl border border-rose-800/50 bg-rose-950/30 px-3 py-2 text-xs text-rose-200">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
              <span>
                Held ({video.hold}): {video.hold_reason ?? "Waiting on triage"}
              </span>
            </div>
            <HoldCritiqueDetails bars={video.failed_bars} feedback={video.critique_feedback} />
          </div>
        ) : (
          showCleanSoak && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-800/50 bg-emerald-950/30 px-3 py-2 text-xs">
              <div className="flex items-center gap-1.5 text-emerald-300">
                <ShieldCheck className="h-4 w-4 shrink-0" />
                <span className="font-medium">{video.soak_signal_label}</span>
              </div>
              {video.soak_evidence_level && (
                <span className="text-[11px] text-emerald-200/75">
                  Evidence: {EVIDENCE_LABELS[video.soak_evidence_level]}
                </span>
              )}
            </div>
          )
        )}

        {video.preview_url && (
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between">
              <Button
                variant="secondary"
                size="sm"
                onClick={onTogglePlayer}
                className="min-h-[36px]"
              >
                <Play className="h-3.5 w-3.5" />
                {expanded ? "Hide player" : "Preview video"}
              </Button>
              {video.soak_ends_at && !video.hold && (
                <span className="text-[11px] text-zinc-500">
                  Soak ends {formatPacificTime(video.soak_ends_at)}
                </span>
              )}
            </div>

            {expanded && (
              <div
                className={`overflow-hidden rounded-xl border border-zinc-800 bg-black ${
                  isShort ? "mx-auto w-full max-w-[240px]" : "w-full"
                }`}
              >
                <video
                  controls
                  playsInline
                  preload="metadata"
                  poster={video.poster_url ?? undefined}
                  src={video.preview_url}
                  className={isShort ? "aspect-[9/16] w-full object-cover" : "aspect-video w-full"}
                />
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
