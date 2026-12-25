import { interpolate } from "remotion";

export interface CueStepInput {
  /** Optional WhisperX word/segment start timestamp in seconds, relative to scene start. */
  start_s?: number;
  /** Optional WhisperX end timestamp in seconds, relative to scene start. */
  end_s?: number;
}

export interface StepCueState {
  /** Zero-based index of the step. */
  index: number;
  /** Frame at which this step begins revealing (clamped inside the scene). */
  revealFrame: number;
  /** Whether the step has started revealing (once true, never resets to false). */
  revealed: boolean;
  /** Whether this step is the currently narrated/focused step. */
  active: boolean;
  /** Whether narration has moved past this step to a later step. */
  completed: boolean;
  /** Linear 0..1 progress of this step's reveal animation. */
  revealProgress: number;
  /** Non-looping opacity: 0 before reveal, 1 while active, dimmed once completed. */
  opacity: number;
  /** Subtle scale-in / focus settle (1.0 when active, slightly smaller before/after). */
  scale: number;
}

export interface WhisperXCueTimeline {
  /** Index of the currently active step (-1 if no step has revealed yet). */
  activeIndex: number;
  /** Total number of steps that have revealed so far (monotonic, non-decreasing). */
  revealedCount: number;
  /** Per-step deterministic visual state. */
  steps: StepCueState[];
}

export interface ComputeCueOptions {
  /** Current Remotion frame relative to the scene start. */
  frame: number;
  /** Remotion fps (e.g. 30). */
  fps: number;
  /** Total duration of the scene in frames. */
  durationInFrames: number;
  /** Ordered list of step cue metadata (may omit start_s). */
  items: CueStepInput[];
  /** Number of frames over which a step animates into view. Default: 12. */
  transitionFrames?: number;
  /** Opacity applied to already-revealed steps after focus moves on. Default: 0.48. */
  dimmedOpacity?: number;
  /** Initial lead-in delay before step 0 reveals when using proportional fallback. Default: 0. */
  leadInFrames?: number;
  /** Reserved tail frames at the end of the scene during proportional fallback. Default: 0. */
  tailFrames?: number;
}

/**
 * Resolves deterministic, non-looping reveal frames for a sequence of steps.
 *
 * Rules:
 * - Strictly monotonic: step i+1 never reveals before step i.
 * - Never uses modulo-based looping over the scene duration.
 * - If all items supply finite `start_s` values, converts seconds directly to frames.
 * - If any item omits `start_s`, falls back to safe proportional spacing across the scene
 *   (interpolating between any valid anchors or spacing evenly when none exist).
 */
export function resolveStepRevealFrames(
  items: CueStepInput[],
  fps: number,
  durationInFrames: number,
  leadInFrames = 0,
  tailFrames = 0
): number[] {
  const count = items.length;
  if (count === 0) return [];

  const safeFps = Math.max(1, fps);
  const maxFrame = Math.max(0, durationInFrames - 1);
  const startBound = Math.min(Math.max(0, Math.round(leadInFrames)), maxFrame);
  const endBound = Math.max(startBound, Math.min(maxFrame, maxFrame - Math.max(0, Math.round(tailFrames))));
  const usableSpan = Math.max(0, endBound - startBound);

  const rawFrames: Array<number | null> = items.map((item) => {
    if (typeof item.start_s === "number" && Number.isFinite(item.start_s)) {
      const f = Math.round(item.start_s * safeFps);
      return Math.min(maxFrame, Math.max(0, f));
    }
    return null;
  });

  const resolved: number[] = new Array(count);

  if (rawFrames.every((f) => f !== null)) {
    for (let i = 0; i < count; i++) {
      resolved[i] = rawFrames[i] as number;
    }
  } else {
    // Proportional fallback across missing anchors.
    const stride = count > 1 ? usableSpan / count : 0;
    for (let i = 0; i < count; i++) {
      if (rawFrames[i] !== null) {
        resolved[i] = rawFrames[i] as number;
      } else {
        resolved[i] = Math.min(maxFrame, Math.round(startBound + i * stride));
      }
    }
  }

  // Enforce monotonic non-decreasing order so steps never reveal out of sequence.
  for (let i = 1; i < count; i++) {
    if (resolved[i] < resolved[i - 1]) {
      resolved[i] = resolved[i - 1];
    }
  }

  return resolved;
}

/**
 * Computes deterministic, non-looping cue states forRemotion scenes synced to WhisperX timestamps.
 * Every interpolation uses `extrapolateLeft: "clamp"` and `extrapolateRight: "clamp"`.
 * Steps reveal once, stay visible for the remainder of the scene, and subtly dim when superseded.
 */
export function computeWhisperXCue(options: ComputeCueOptions): WhisperXCueTimeline {
  const {
    frame,
    fps,
    durationInFrames,
    items,
    transitionFrames = 12,
    dimmedOpacity = 0.48,
    leadInFrames = 0,
    tailFrames = 0,
  } = options;

  const count = items.length;
  if (count === 0) {
    return { activeIndex: -1, revealedCount: 0, steps: [] };
  }

  const safeTransition = Math.max(1, transitionFrames);
  const clampedFrame = Math.min(Math.max(0, frame), Math.max(0, durationInFrames - 1));
  const revealFrames = resolveStepRevealFrames(items, fps, durationInFrames, leadInFrames, tailFrames);

  let activeIndex = -1;
  let revealedCount = 0;

  for (let i = 0; i < count; i++) {
    if (clampedFrame >= revealFrames[i]) {
      activeIndex = i;
      revealedCount = i + 1;
    }
  }

  const steps: StepCueState[] = revealFrames.map((revealFrame, index) => {
    const revealed = clampedFrame >= revealFrame;
    const active = index === activeIndex;
    const completed = revealed && index < activeIndex;

    const revealProgress = interpolate(
      clampedFrame,
      [revealFrame, revealFrame + safeTransition],
      [0, 1],
      {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      }
    );

    const nextRevealFrame = index + 1 < count ? revealFrames[index + 1] : null;
    let dimProgress = 0;
    if (nextRevealFrame !== null) {
      dimProgress = interpolate(
        clampedFrame,
        [nextRevealFrame, nextRevealFrame + safeTransition],
        [0, 1],
        {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        }
      );
    }

    const baseOpacity = interpolate(revealProgress, [0, 1], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });

    const dimFactor = interpolate(dimProgress, [0, 1], [1, dimmedOpacity], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });

    const opacity = revealed ? baseOpacity * dimFactor : 0;

    const scaleIn = interpolate(revealProgress, [0, 1], [0.96, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });

    const settleScale = interpolate(dimProgress, [0, 1], [1, 0.985], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });

    const scale = revealed ? scaleIn * settleScale : 0.96;

    return {
      index,
      revealFrame,
      revealed,
      active,
      completed,
      revealProgress,
      opacity,
      scale,
    };
  });

  return {
    activeIndex,
    revealedCount,
    steps,
  };
}
