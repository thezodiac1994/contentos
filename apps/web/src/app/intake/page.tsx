"use client";

import * as React from "react";
import Link from "next/link";
import {
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  ClipboardPaste,
  Film,
  KeyRound,
  Link2,
  Plus,
  Trash2,
  Tv,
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
} from "@contentos/ui";

interface ChannelRow {
  channel_id: string;
  brand_name: string;
  track: "niche" | "trends";
  autopilot: string;
  active_bible_version: number;
}

interface TopicRow {
  topic_id: string;
  channel_id: string;
  channel_name: string;
  headline: string;
  sources: Array<{ url: string; title?: string }>;
  status: string;
  created_at: string;
}

interface VideoRow {
  video_id: string;
  channel_id: string;
  channel_name: string;
  topic_id: string | null;
  kind: "long_form" | "derivative_short" | "trending_short";
  title: string | null;
  state: string;
  created_at: string;
}

interface IntakeOverview {
  channels: ChannelRow[];
  topics: TopicRow[];
  videos: VideoRow[];
}

interface ChannelPreview {
  confirmation_token: string;
  summary: {
    show_id: string;
    brand_name: string;
    description: string;
    track: string;
    voice_id: string;
    target_wpm: number;
    visual_style: string;
    warning: string;
  };
}

const SAMPLE_SHOW_BIBLE = {
  schema_version: 1,
  show: {
    id: "orbital-ledger",
    name: "Orbital Ledger",
    description: "Short, source-backed engineering explainers on spaceflight hardware.",
    is_placeholder: false,
  },
  voice_id: "en_US-lessac-medium",
  target_wpm: 155,
  palette: {
    background: "#0B1020",
    surface: "#141B33",
    text: "#F4F6FB",
    muted: "#9AA5C4",
    accent: "#38BDF8",
    accent_alt: "#F59E0B",
  },
  typography: {
    headline_family: "Inter",
    body_family: "Inter",
    headline_min_px: 108,
    body_min_px: 52,
  },
  motifs: {
    intro: "Blueprint grid snap with mission timestamp",
    transition: "Horizontal telemetry wipe",
    outro: "Citation strip and next-mission teaser",
  },
  persona: {
    point_of_view: "Calm aerospace systems engineer explaining real trade-offs",
    banned_phrases: ["smash that like button", "you won't believe"],
  },
  music_stems: [{ id: "telemetry-bed-01", title: "Telemetry Pulse", role: "bed" }],
  visual_template: {
    style: "blueprint",
    composition_weights: {
      ColdOpen: 1,
      DiagramBuild: 3,
      AnimatedChart: 2,
      CitationStrip: 1,
      Outro: 1,
    },
    safe_margin_pct: 8,
    max_words_on_screen: 8,
  },
  rsi_bounds: {
    target_wpm: { min: 135, max: 175 },
    cut_interval_s: { min: 3.5, max: 5.5 },
  },
};

type TabKey = "queue" | "topic" | "channel";

export default function IntakePage() {
  const [tab, setTab] = React.useState<TabKey>("queue");
  const [overview, setOverview] = React.useState<IntakeOverview>({
    channels: [],
    topics: [],
    videos: [],
  });
  const [unauth, setUnauth] = React.useState(false);
  const [busy, setBusy] = React.useState<string | null>(null);
  const [message, setMessage] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  // Queue video state
  const [queueChannelId, setQueueChannelId] = React.useState("");
  const [queueTopicId, setQueueTopicId] = React.useState("");
  const [queueKind, setQueueKind] = React.useState<"long_form" | "derivative_short" | "trending_short">("long_form");
  const [queueTitle, setQueueTitle] = React.useState("");

  // Add topic state
  const [topicChannelId, setTopicChannelId] = React.useState("");
  const [headline, setHeadline] = React.useState("");
  const [sources, setSources] = React.useState<Array<{ title: string; url: string; excerpt: string }>>([
    { title: "", url: "", excerpt: "" },
  ]);

  // Add channel (structural) state
  const [track, setTrack] = React.useState<"niche" | "trends">("niche");
  const [bibleText, setBibleText] = React.useState(() =>
    JSON.stringify(SAMPLE_SHOW_BIBLE, null, 2),
  );
  const [pendingChannel, setPendingChannel] = React.useState<{
    bible: Record<string, unknown>;
    track: "niche" | "trends";
    preview: ChannelPreview;
  } | null>(null);

  const loadOverview = React.useCallback(async () => {
    try {
      const resp = await fetch("/api/v1/intake/overview", {
        credentials: "include",
        cache: "no-store",
      });
      if (resp.status === 401) {
        setUnauth(true);
        return;
      }
      if (!resp.ok) throw new Error(`Failed to load intake (${resp.status})`);
      const data = (await resp.json()) as IntakeOverview;
      setOverview(data);
      setUnauth(false);
      if (data.channels.length > 0) {
        setQueueChannelId((prev) => prev || data.channels[0].channel_id);
        setTopicChannelId((prev) => prev || data.channels[0].channel_id);
      }
      if (data.topics.length > 0) {
        setQueueTopicId((prev) => prev || data.topics[0].topic_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load intake");
    }
  }, []);

  React.useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const channelTopics = React.useMemo(
    () => overview.topics.filter((t) => !queueChannelId || t.channel_id === queueChannelId),
    [overview.topics, queueChannelId],
  );

  React.useEffect(() => {
    if (channelTopics.length > 0 && !channelTopics.some((t) => t.topic_id === queueTopicId)) {
      setQueueTopicId(channelTopics[0].topic_id);
    }
  }, [channelTopics, queueTopicId]);

  const selectedQueueTopic = React.useMemo(
    () => channelTopics.find((t) => t.topic_id === queueTopicId) ?? null,
    [channelTopics, queueTopicId],
  );

  async function handleToggleChannel(channelId: string, currentAutopilot: string) {
    const action = currentAutopilot === "paused" ? "resume" : "pause";
    setBusy(`ch:${channelId}`);
    setError(null);
    setMessage(null);
    try {
      const resp = await fetch(`/api/v1/channels/${encodeURIComponent(channelId)}/autopilot`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail ?? "Could not update channel");
      setMessage(body.message);
      await loadOverview();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update channel");
    } finally {
      setBusy(null);
    }
  }

  async function handleQueueVideo(e: React.FormEvent) {
    e.preventDefault();
    if (!queueChannelId || !queueTopicId) return;
    setBusy("queue");
    setError(null);
    setMessage(null);
    try {
      const resp = await fetch("/api/v1/intake/videos", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          channel_id: queueChannelId,
          topic_id: queueTopicId,
          kind: queueKind,
          title: queueTitle.trim() || undefined,
        }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail ?? "Could not queue video");
      setOverview(body.overview);
      setQueueTitle("");
      setMessage(
        body.video.already_queued
          ? `Already queued: ${body.video.title}`
          : `Queued ${body.video.kind.replace("_", " ")}: ${body.video.title}`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not queue video");
    } finally {
      setBusy(null);
    }
  }

  async function handleAddTopic(e: React.FormEvent) {
    e.preventDefault();
    if (!topicChannelId || !headline.trim()) return;
    const cleanedSources = sources
      .map((s) => ({
        url: s.url.trim(),
        title: s.title.trim(),
        excerpt: s.excerpt.trim(),
      }))
      .filter((s) => s.url.length > 0);
    if (cleanedSources.length === 0) {
      setError("Add at least one https:// source link.");
      return;
    }
    setBusy("topic");
    setError(null);
    setMessage(null);
    try {
      const resp = await fetch("/api/v1/intake/topics", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          channel_id: topicChannelId,
          headline: headline.trim(),
          sources: cleanedSources,
        }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail ?? "Could not add topic");
      setOverview(body.overview);
      setQueueChannelId(topicChannelId);
      setQueueTopicId(body.topic.topic_id);
      setHeadline("");
      setSources([{ title: "", url: "", excerpt: "" }]);
      setMessage(
        cleanedSources.length < 5
          ? `Topic added (${cleanedSources.length}/5 sources — the pipeline will hold videos until 5 sources are attached): ${body.topic.headline}`
          : `Topic added: ${body.topic.headline}`,
      );
      setTab("queue");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add topic");
    } finally {
      setBusy(null);
    }
  }

  async function handlePrepareChannel(e: React.FormEvent) {
    e.preventDefault();
    setBusy("prepare-channel");
    setError(null);
    setMessage(null);
    try {
      const parsed = JSON.parse(bibleText) as Record<string, unknown>;
      const resp = await fetch("/api/v1/intake/channels/prepare", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ show_bible: parsed, track }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail ?? "Show bible validation failed");
      setPendingChannel({ bible: parsed, track, preview: body as ChannelPreview });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid show bible JSON");
    } finally {
      setBusy(null);
    }
  }

  async function handleConfirmChannel() {
    if (!pendingChannel) return;
    setBusy("confirm-channel");
    setError(null);
    setMessage(null);
    try {
      const resp = await fetch("/api/v1/intake/channels", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          show_bible: pendingChannel.bible,
          track: pendingChannel.track,
          confirmed: true,
          confirmation_token: pendingChannel.preview.confirmation_token,
        }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail ?? "Could not create channel");
      setOverview(body.overview);
      setTopicChannelId(body.channel.channel_id);
      setQueueChannelId(body.channel.channel_id);
      setPendingChannel(null);
      setMessage(
        `Channel created (paused): ${body.channel.brand_name} (Show Bible v${body.channel.show_bible_version})`,
      );
      setTab("topic");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create channel");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <div className="mx-auto flex w-full max-w-[440px] flex-col gap-4 px-3 pb-16 pt-4">
        <header className="flex items-center justify-between gap-2">
          <Link
            href="/"
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-zinc-300 hover:bg-zinc-900"
          >
            <ArrowLeft className="h-4 w-4" />
            Home
          </Link>
          <Link
            href="/gemini"
            className="ml-auto inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-xs font-medium text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
          >
            <ClipboardPaste className="h-3.5 w-3.5" />
            Gemini packets
          </Link>
          <Link
            href="/signin"
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-xs font-medium text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
          >
            <KeyRound className="h-3.5 w-3.5" />
            Passkeys
          </Link>
        </header>

        <div className="space-y-1 px-1">
          <h1 className="text-xl font-semibold tracking-tight text-zinc-50">
            Channel &amp; Topic Intake
          </h1>
          <p className="text-sm text-zinc-400">
            Add a channel from a Show Bible, log source-backed topics, and queue videos.
          </p>
        </div>

        {unauth && (
          <Card className="border-amber-500/40 bg-amber-950/20">
            <CardHeader>
              <CardTitle className="text-base text-amber-200">Passkey sign-in required</CardTitle>
              <CardDescription>
                Live intake routes refuse unauthenticated requests. Sign in with your passkey first.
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
        )}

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

        {/* Compact 3-tab phone switcher */}
        <div
          role="tablist"
          aria-label="Intake actions"
          className="grid grid-cols-3 gap-1.5 rounded-xl border border-zinc-800 bg-zinc-900/70 p-1"
        >
          {(
            [
              { id: "queue", label: "Queue video", icon: Film },
              { id: "topic", label: "Add topic", icon: Link2 },
              { id: "channel", label: "New channel", icon: Tv },
            ] as const
          ).map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                role="tab"
                type="button"
                aria-selected={active}
                onClick={() => setTab(item.id)}
                className={`flex min-h-11 items-center justify-center gap-1.5 rounded-lg px-2 text-xs font-medium transition ${
                  active
                    ? "bg-zinc-100 text-zinc-950"
                    : "text-zinc-300 hover:bg-zinc-800/80"
                }`}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>

        {/* TAB 1: QUEUE VIDEO */}
        {tab === "queue" && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Queue a video</CardTitle>
              <CardDescription>
                Pick a channel and a source-backed topic to enter the pipeline.
              </CardDescription>
            </CardHeader>
            <form onSubmit={handleQueueVideo}>
              <CardContent className="space-y-3">
                <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                  <span>Channel</span>
                  <select
                    required
                    value={queueChannelId}
                    onChange={(e) => setQueueChannelId(e.target.value)}
                    className="min-h-11 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 text-sm text-zinc-100 focus:border-zinc-500 focus:outline-none"
                  >
                    {overview.channels.length === 0 && (
                      <option value="">No channels yet — add one first</option>
                    )}
                    {overview.channels.map((ch) => (
                      <option key={ch.channel_id} value={ch.channel_id}>
                        {ch.brand_name} ({ch.autopilot})
                      </option>
                    ))}
                  </select>
                </label>

                <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                  <span>Topic</span>
                  <select
                    required
                    value={queueTopicId}
                    onChange={(e) => setQueueTopicId(e.target.value)}
                    className="min-h-11 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 text-sm text-zinc-100 focus:border-zinc-500 focus:outline-none"
                  >
                    {channelTopics.length === 0 && (
                      <option value="">No topics for this channel yet</option>
                    )}
                    {channelTopics.map((t) => (
                      <option key={t.topic_id} value={t.topic_id}>
                        {t.headline} ({t.sources.length} source{t.sources.length === 1 ? "" : "s"})
                      </option>
                    ))}
                  </select>
                </label>

                {selectedQueueTopic && selectedQueueTopic.sources.length < 5 && (
                  <div
                    role="alert"
                    className="rounded-lg border border-amber-500/40 bg-amber-950/30 px-3 py-2.5 text-xs text-amber-200"
                  >
                    <strong>
                      Only {selectedQueueTopic.sources.length} of 5 required sources attached.
                    </strong>{" "}
                    The pipeline requires at least 5 primary sources with excerpts and will hold
                    this video if queued as-is.
                  </div>
                )}

                <div className="space-y-1.5">
                  <span className="block text-xs font-medium text-zinc-300">Format</span>
                  <div className="grid grid-cols-2 gap-2">
                    {(
                      [
                        { id: "long_form", label: "Long-form" },
                        { id: "trending_short", label: "Short" },
                      ] as const
                    ).map((k) => (
                      <button
                        key={k.id}
                        type="button"
                        onClick={() => setQueueKind(k.id)}
                        className={`min-h-11 rounded-lg border text-sm font-medium transition ${
                          queueKind === k.id
                            ? "border-zinc-200 bg-zinc-100 text-zinc-950"
                            : "border-zinc-800 bg-zinc-900 text-zinc-300"
                        }`}
                      >
                        {k.label}
                      </button>
                    ))}
                  </div>
                </div>

                <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                  <span>Working title (optional)</span>
                  <input
                    type="text"
                    value={queueTitle}
                    onChange={(e) => setQueueTitle(e.target.value)}
                    placeholder="Defaults to the topic headline"
                    className="min-h-11 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none"
                  />
                </label>
              </CardContent>
              <CardFooter>
                <Button
                  type="submit"
                  variant="primary"
                  size="md"
                  className="w-full"
                  disabled={busy !== null || !queueChannelId || !queueTopicId}
                >
                  <Film className="h-4 w-4" />
                  {busy === "queue" ? "Queueing..." : "Queue video"}
                </Button>
              </CardFooter>
            </form>
          </Card>
        )}

        {/* TAB 2: ADD TOPIC */}
        {tab === "topic" && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Add topic with sources</CardTitle>
              <CardDescription>
                Every topic must carry at least one primary source link for script grounding.
              </CardDescription>
            </CardHeader>
            <form onSubmit={handleAddTopic}>
              <CardContent className="space-y-3">
                <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                  <span>Channel</span>
                  <select
                    required
                    value={topicChannelId}
                    onChange={(e) => setTopicChannelId(e.target.value)}
                    className="min-h-11 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 text-sm text-zinc-100 focus:border-zinc-500 focus:outline-none"
                  >
                    {overview.channels.length === 0 && (
                      <option value="">No channels yet — add one first</option>
                    )}
                    {overview.channels.map((ch) => (
                      <option key={ch.channel_id} value={ch.channel_id}>
                        {ch.brand_name}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                  <span>Topic headline</span>
                  <input
                    type="text"
                    required
                    value={headline}
                    onChange={(e) => setHeadline(e.target.value)}
                    placeholder="e.g. Why NASA's solar sail uses 4-micron film"
                    className="min-h-11 w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none"
                  />
                </label>

                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-zinc-300">
                      Source links ({sources.filter((s) => s.url.trim().length > 0).length}/5
                      recommended)
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        setSources((prev) => [...prev, { title: "", url: "", excerpt: "" }])
                      }
                      className="inline-flex min-h-9 items-center gap-1 rounded-lg px-2 text-xs font-medium text-sky-300 hover:bg-zinc-900"
                    >
                      <Plus className="h-3.5 w-3.5" />
                      Add link
                    </button>
                  </div>
                  {sources.filter((s) => s.url.trim().length > 0).length < 5 && (
                    <p className="rounded-lg border border-amber-500/30 bg-amber-950/20 px-2.5 py-2 text-[11px] text-amber-200">
                      The pipeline requires at least 5 sources with excerpts to verify facts and
                      figures; topics with fewer than 5 sources will be held before scripting.
                    </p>
                  )}
                  {sources.map((src, idx) => (
                    <div
                      key={idx}
                      className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-900/50 p-2.5"
                    >
                      <div className="flex items-center gap-2">
                        <input
                          type="url"
                          required
                          value={src.url}
                          onChange={(e) =>
                            setSources((prev) =>
                              prev.map((item, i) =>
                                i === idx ? { ...item, url: e.target.value } : item,
                              ),
                            )
                          }
                          placeholder="https://nasa.gov/..."
                          className="min-h-11 flex-1 rounded-lg border border-zinc-800 bg-zinc-950 px-3 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none"
                        />
                        {sources.length > 1 && (
                          <button
                            type="button"
                            aria-label="Remove source"
                            onClick={() =>
                              setSources((prev) => prev.filter((_, i) => i !== idx))
                            }
                            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg border border-zinc-800 text-zinc-400 hover:text-red-300"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        )}
                      </div>
                      <input
                        type="text"
                        value={src.title}
                        onChange={(e) =>
                          setSources((prev) =>
                            prev.map((item, i) =>
                              i === idx ? { ...item, title: e.target.value } : item,
                            ),
                          )
                        }
                        placeholder="Source title (optional)"
                        className="min-h-10 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 text-xs text-zinc-200 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none"
                      />
                      <textarea
                        rows={2}
                        value={src.excerpt}
                        onChange={(e) =>
                          setSources((prev) =>
                            prev.map((item, i) =>
                              i === idx ? { ...item, excerpt: e.target.value } : item,
                            ),
                          )
                        }
                        placeholder="Source excerpt / key quote (used to verify figures in scripts & diagrams)"
                        className="w-full rounded-lg border border-zinc-800 bg-zinc-950 p-2.5 text-xs text-zinc-200 placeholder:text-zinc-500 focus:border-zinc-500 focus:outline-none"
                      />
                    </div>
                  ))}
                </div>
              </CardContent>
              <CardFooter>
                <Button
                  type="submit"
                  variant="primary"
                  size="md"
                  className="w-full"
                  disabled={busy !== null || !topicChannelId}
                >
                  <Link2 className="h-4 w-4" />
                  {busy === "topic" ? "Saving topic..." : "Add topic"}
                </Button>
              </CardFooter>
            </form>
          </Card>
        )}

        {/* TAB 3: ADD CHANNEL (STRUCTURAL ACTION) */}
        {tab === "channel" && (
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-base">Add channel from Show Bible</CardTitle>
                <Badge variant="warning">Structural</Badge>
              </div>
              <CardDescription>
                Validated against <code className="text-xs">show_bible.schema.json</code>. Requires
                explicit confirmation before creating the channel.
              </CardDescription>
            </CardHeader>
            <form onSubmit={handlePrepareChannel}>
              <CardContent className="space-y-3">
                <div className="space-y-1.5">
                  <span className="block text-xs font-medium text-zinc-300">Channel track</span>
                  <div className="grid grid-cols-2 gap-2">
                    {(["niche", "trends"] as const).map((t) => (
                      <button
                        key={t}
                        type="button"
                        onClick={() => setTrack(t)}
                        className={`min-h-11 rounded-lg border text-sm font-medium capitalize transition ${
                          track === t
                            ? "border-zinc-200 bg-zinc-100 text-zinc-950"
                            : "border-zinc-800 bg-zinc-900 text-zinc-300"
                        }`}
                      >
                        {t}
                      </button>
                    ))}
                  </div>
                </div>

                <label className="block space-y-1.5 text-xs font-medium text-zinc-300">
                  <span>Show Bible JSON</span>
                  <textarea
                    required
                    rows={8}
                    value={bibleText}
                    onChange={(e) => setBibleText(e.target.value)}
                    className="w-full rounded-lg border border-zinc-800 bg-zinc-900 p-3 font-mono text-xs text-zinc-100 focus:border-zinc-500 focus:outline-none"
                  />
                </label>
              </CardContent>
              <CardFooter>
                <Button
                  type="submit"
                  variant="primary"
                  size="md"
                  className="w-full"
                  disabled={busy !== null}
                >
                  <BookOpen className="h-4 w-4" />
                  {busy === "prepare-channel" ? "Validating..." : "Review & confirm channel"}
                </Button>
              </CardFooter>
            </form>
          </Card>
        )}

        {/* Channels autopilot control */}
        {overview.channels.length > 0 && (
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle className="text-sm">Channels ({overview.channels.length})</CardTitle>
                <Badge variant="neutral">Per-channel control</Badge>
              </div>
              <CardDescription>
                New channels start paused. Resume one channel here without toggling others.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              {overview.channels.map((ch) => {
                const paused = ch.autopilot === "paused";
                return (
                  <div
                    key={ch.channel_id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-zinc-800/80 bg-zinc-900/50 px-3 py-2"
                  >
                    <div className="min-w-0">
                      <div className="truncate text-xs font-medium text-zinc-100">
                        {ch.brand_name}
                      </div>
                      <div className="text-[11px] text-zinc-400">
                        {ch.track} · {paused ? "paused" : ch.autopilot.replace(/_/g, " ")}
                      </div>
                    </div>
                    <Button
                      type="button"
                      variant={paused ? "primary" : "secondary"}
                      size="sm"
                      disabled={busy === `ch:${ch.channel_id}`}
                      onClick={() => handleToggleChannel(ch.channel_id, ch.autopilot)}
                      className="shrink-0 min-h-[36px] px-3"
                    >
                      {paused ? "Resume" : "Pause"}
                    </Button>
                  </div>
                );
              })}
            </CardContent>
          </Card>
        )}

        {/* Recent queue snapshot */}
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm">Recently queued ({overview.videos.length})</CardTitle>
              <Badge variant="neutral">{overview.channels.length} channels</Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            {overview.videos.length === 0 ? (
              <p className="text-xs text-zinc-400">No videos queued yet.</p>
            ) : (
              overview.videos.slice(0, 5).map((v) => (
                <div
                  key={v.video_id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-zinc-800/80 bg-zinc-900/50 px-3 py-2"
                >
                  <div className="min-w-0">
                    <div className="truncate text-xs font-medium text-zinc-100">
                      {v.title ?? "Untitled video"}
                    </div>
                    <div className="text-[11px] text-zinc-400">
                      {v.channel_name} · {v.kind === "long_form" ? "Long-form" : "Short"}
                    </div>
                  </div>
                  <Badge variant="info">{v.state}</Badge>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </div>

      {/* Explicit structural confirmation sheet for adding a channel */}
      <ConfirmSheet
        open={pendingChannel !== null}
        title="Confirm new channel"
        description={
          pendingChannel
            ? `${pendingChannel.preview.summary.warning} Brand: ${pendingChannel.preview.summary.brand_name} (show id: ${pendingChannel.preview.summary.show_id}, track: ${pendingChannel.preview.summary.track}, style: ${pendingChannel.preview.summary.visual_style}).`
            : ""
        }
        confirmLabel="Confirm & add channel"
        cancelLabel="Cancel"
        busy={busy === "confirm-channel"}
        onConfirm={handleConfirmChannel}
        onCancel={() => setPendingChannel(null)}
      />
    </div>
  );
}
