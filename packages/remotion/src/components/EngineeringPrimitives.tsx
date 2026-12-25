import React from "react";
import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { computeWhisperXCue, CueStepInput } from "../whisperxCue";

const PALETTE = {
  bg: "#0B1017",
  panel: "#111A26",
  border: "#253449",
  text: "#E6EDF6",
  muted: "#8B9BB2",
  bypass: "#38BDF8", // Cool cyan for bypass airflow
  core: "#F97316", // Warm amber-orange for hot core airflow
  alert: "#EF4444", // Impact / peak load
  accent: "#22C55E", // Safe margin / contained
};

export interface TurbofanCutawayFlowProps {
  /** Optional WhisperX cues for [0: fan intake, 1: bypass duct, 2: core compressor/combustor/turbine]. */
  stepCues?: CueStepInput[];
  /** Label for the bypass ratio readout (e.g. "BPR 9:1"). */
  bypassLabel?: string;
  /** Label for the core flow readout (e.g. "Core ~10–15%"). */
  coreLabel?: string;
  /** Width in pixels. Default: 960. */
  width?: number;
  /** Height in pixels. Default: 420. */
  height?: number;
}

/**
 * Code-rendered SVG cutaway comparing turbofan bypass vs. core airflow
 * with a deterministic, non-looping progressive highlight cue.
 */
export const TurbofanCutawayFlow: React.FC<TurbofanCutawayFlowProps> = ({
  stepCues = [{}, {}, {}],
  bypassLabel = "Bypass Air (Cold)",
  coreLabel = "Core Flow (Hot)",
  width = 960,
  height = 420,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const timeline = computeWhisperXCue({
    frame,
    fps,
    durationInFrames,
    items: stepCues.length >= 3 ? stepCues.slice(0, 3) : [{}, {}, {}],
    transitionFrames: 16,
    dimmedOpacity: 0.65,
    leadInFrames: 6,
    tailFrames: 24,
  });

  const fanReveal = timeline.steps[0]?.revealProgress ?? 1;
  const bypassReveal = timeline.steps[1]?.revealProgress ?? 1;
  const coreReveal = timeline.steps[2]?.revealProgress ?? 1;

  const bypassStrokeDash = interpolate(bypassReveal, [0, 1], [620, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const coreStrokeDash = interpolate(coreReveal, [0, 1], [520, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <svg
      width={width}
      height={height}
      viewBox="0 0 960 420"
      style={{ background: PALETTE.bg, borderRadius: 16, border: `1px solid ${PALETTE.border}` }}
    >
      {/* Nacelle outer cowl cutaway */}
      <path
        d="M 140 70 Q 460 55 810 115 L 810 305 Q 460 365 140 350 Z"
        fill={PALETTE.panel}
        stroke={PALETTE.border}
        strokeWidth={3}
      />

      {/* Core engine housing */}
      <path
        d="M 270 148 L 690 156 L 780 185 L 780 235 L 690 264 L 270 272 Z"
        fill="#172233"
        stroke="#3A4F6B"
        strokeWidth={2}
      />

      {/* Fan rotor assembly */}
      <g opacity={fanReveal}>
        <ellipse cx={210} cy={210} rx={18} ry={118} fill="#1E293B" stroke={PALETTE.text} strokeWidth={2.5} />
        <line x1={210} y1={96} x2={210} y2={324} stroke={PALETTE.muted} strokeWidth={2} strokeDasharray="8 6" />
        <circle cx={210} cy={210} r={22} fill="#334155" stroke={PALETTE.text} strokeWidth={2} />
        <text x={210} y={54} fill={PALETTE.text} fontSize={16} fontWeight={600} textAnchor="middle">
          Fan Intake
        </text>
      </g>

      {/* Upper & lower bypass airflow ribbons */}
      <path
        d="M 90 120 L 220 120 Q 470 96 860 145"
        fill="none"
        stroke={PALETTE.bypass}
        strokeWidth={10}
        strokeLinecap="round"
        strokeDasharray={620}
        strokeDashoffset={bypassStrokeDash}
        opacity={0.35 + 0.65 * bypassReveal}
      />
      <path
        d="M 90 300 L 220 300 Q 470 324 860 275"
        fill="none"
        stroke={PALETTE.bypass}
        strokeWidth={10}
        strokeLinecap="round"
        strokeDasharray={620}
        strokeDashoffset={bypassStrokeDash}
        opacity={0.35 + 0.65 * bypassReveal}
      />

      {/* Core hot airflow path */}
      <path
        d="M 225 210 L 360 210 L 520 210 L 860 210"
        fill="none"
        stroke={PALETTE.core}
        strokeWidth={12}
        strokeLinecap="round"
        strokeDasharray={520}
        strokeDashoffset={coreStrokeDash}
        opacity={0.3 + 0.7 * coreReveal}
      />

      {/* Labels */}
      <g opacity={bypassReveal}>
        <rect x={410} y={66} width={220} height={32} rx={8} fill="#0C2438" stroke={PALETTE.bypass} strokeWidth={1.5} />
        <text x={520} y={88} fill={PALETTE.bypass} fontSize={15} fontWeight={600} textAnchor="middle">
          {bypassLabel}
        </text>
      </g>

      <g opacity={coreReveal}>
        <rect x={410} y={194} width={220} height={32} rx={8} fill="#311709" stroke={PALETTE.core} strokeWidth={1.5} />
        <text x={520} y={216} fill={PALETTE.core} fontSize={15} fontWeight={600} textAnchor="middle">
          {coreLabel}
        </text>
      </g>
    </svg>
  );
};

export interface LoadPathNode {
  label: string;
  detail?: string;
  start_s?: number;
}

export interface LoadPathSchematicProps {
  /** Defaults to the 4-stage FBO load path: blade release -> casing -> fitting -> cowl. */
  nodes?: LoadPathNode[];
  width?: number;
  height?: number;
}

const DEFAULT_LOAD_PATH: LoadPathNode[] = [
  { label: "1. Blade Release", detail: "Radial separation" },
  { label: "2. Casing Impact", detail: "Containment ring" },
  { label: "3. Load Fitting", detail: "Shear transfer" },
  { label: "4. Outer Cowl", detail: "Energy dissipated" },
];

/**
 * Deterministic radial blade-release -> casing impact -> fitting -> cowl load-path animator.
 */
export const LoadPathSchematic: React.FC<LoadPathSchematicProps> = ({
  nodes = DEFAULT_LOAD_PATH,
  width = 960,
  height = 280,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const items = nodes.length > 0 ? nodes : DEFAULT_LOAD_PATH;
  const timeline = computeWhisperXCue({
    frame,
    fps,
    durationInFrames,
    items,
    transitionFrames: 14,
    dimmedOpacity: 0.62,
    leadInFrames: 6,
    tailFrames: 18,
  });

  const nodeColors = [PALETTE.alert, PALETTE.core, PALETTE.bypass, PALETTE.accent];
  const padX = 64;
  const usableW = width - padX * 2;
  const boxW = Math.min(186, (usableW - 36 * (items.length - 1)) / items.length);
  const gap = items.length > 1 ? (usableW - boxW * items.length) / (items.length - 1) : 0;
  const centerY = height / 2;

  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      style={{ background: PALETTE.bg, borderRadius: 16, border: `1px solid ${PALETTE.border}` }}
    >
      {items.map((node, i) => {
        const state = timeline.steps[i];
        const x = padX + i * (boxW + gap);
        const color = nodeColors[i % nodeColors.length];
        const nextRevealed = timeline.steps[i + 1]?.revealProgress ?? 0;

        return (
          <g key={node.label} opacity={state?.opacity ?? 1}>
            {/* Connector line to next stage */}
            {i < items.length - 1 && (
              <g>
                <line
                  x1={x + boxW}
                  y1={centerY}
                  x2={x + boxW + gap}
                  y2={centerY}
                  stroke={PALETTE.border}
                  strokeWidth={4}
                />
                <line
                  x1={x + boxW}
                  y1={centerY}
                  x2={x + boxW + gap * nextRevealed}
                  y2={centerY}
                  stroke={color}
                  strokeWidth={4}
                />
              </g>
            )}

            {/* Node card */}
            <rect
              x={x}
              y={centerY - 52}
              width={boxW}
              height={104}
              rx={12}
              fill={PALETTE.panel}
              stroke={state?.active ? color : PALETTE.border}
              strokeWidth={state?.active ? 3 : 1.5}
            />
            <circle cx={x + 22} cy={centerY - 26} r={7} fill={color} />
            <text
              x={x + 38}
              y={centerY - 20}
              fill={PALETTE.text}
              fontSize={16}
              fontWeight={700}
            >
              {node.label}
            </text>
            {node.detail && (
              <text
                x={x + 18}
                y={centerY + 18}
                fill={PALETTE.muted}
                fontSize={14}
              >
                {node.detail}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
};

export interface ComparatorDatum {
  label: string;
  value: number;
  unit: string;
  color?: string;
  start_s?: number;
}

export interface ScaledComparatorBarProps {
  items: ComparatorDatum[];
  /** Optional explicit max value for scale; defaults to max(item.value). */
  maxValue?: number;
  width?: number;
  barHeight?: number;
}

/**
 * Quantitative scaled bar/meter comparator with exact unit labels and clamped animated grow-in.
 */
export const ScaledComparatorBar: React.FC<ScaledComparatorBarProps> = ({
  items,
  maxValue,
  width = 880,
  barHeight = 32,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const timeline = computeWhisperXCue({
    frame,
    fps,
    durationInFrames,
    items,
    transitionFrames: 18,
    dimmedOpacity: 0.72,
    leadInFrames: 6,
    tailFrames: 18,
  });

  const computedMax =
    typeof maxValue === "number" && maxValue > 0
      ? maxValue
      : Math.max(1, ...items.map((d) => Math.max(0, d.value)));

  return (
    <div
      style={{
        width,
        padding: "24px 28px",
        background: PALETTE.bg,
        borderRadius: 16,
        border: `1px solid ${PALETTE.border}`,
        display: "flex",
        flexDirection: "column",
        gap: 20,
        fontFamily: "system-ui, -apple-system, sans-serif",
      }}
    >
      {items.map((item, i) => {
        const state = timeline.steps[i];
        const ratio = Math.min(1, Math.max(0, item.value / computedMax));
        const pct = ratio * 100 * (state?.revealProgress ?? 1);
        const fill = item.color ?? (i === 0 ? PALETTE.bypass : PALETTE.core);

        return (
          <div
            key={item.label}
            style={{
              opacity: state?.opacity ?? 1,
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
              <span style={{ color: PALETTE.text, fontSize: 18, fontWeight: 600 }}>{item.label}</span>
              <span style={{ color: fill, fontSize: 18, fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
                {item.value.toLocaleString()} {item.unit}
              </span>
            </div>
            <div
              style={{
                width: "100%",
                height: barHeight,
                background: PALETTE.panel,
                borderRadius: 8,
                overflow: "hidden",
                border: `1px solid ${PALETTE.border}`,
              }}
            >
              <div
                style={{
                  width: `${pct}%`,
                  height: "100%",
                  background: fill,
                  borderRadius: 6,
                }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
};
