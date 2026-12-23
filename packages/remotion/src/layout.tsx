import type {ShowBible} from "@contentos/contracts";
import React, {createContext, useContext} from "react";
import {interpolate, spring, useCurrentFrame, useVideoConfig} from "remotion";
import {styleOf, type VisualStyle} from "./style";

export type Theme = ShowBible["palette"] & {
  headline: string;
  body: string;
  headlinePx: number;
  bodyPx: number;
  portrait: boolean;
  style: VisualStyle;
  /** Content box inside the safe area, in pixels. */
  box: {left: number; top: number; width: number; height: number};
};

export const makeTheme = (bible: ShowBible, width: number, height: number): Theme => {
  const portrait = height > width;
  const margin = bible.visual_template.safe_margin_pct / 100;
  // Shorts players cover the bottom and right edge with their own controls, and captions sit below the content.
  const inset = portrait
    ? {left: margin + 0.01, right: 0.12, top: 0.09, bottom: 0.36}
    : {left: margin + 0.02, right: margin + 0.02, top: margin + 0.02, bottom: margin + 0.02};
  const fallback = ", Inter, 'Helvetica Neue', Arial, sans-serif";
  return {
    ...bible.palette,
    headline: `'${bible.typography.headline_family}'${fallback}`,
    body: `'${bible.typography.body_family}'${fallback}`,
    headlinePx: bible.typography.headline_min_px,
    bodyPx: bible.typography.body_min_px,
    portrait,
    style: styleOf(bible),
    box: {
      left: width * inset.left,
      top: height * inset.top,
      width: width * (1 - inset.left - inset.right),
      height: height * (1 - inset.top - inset.bottom),
    },
  };
};

export const ThemeContext = createContext<Theme | null>(null);
export const useTheme = (): Theme => useContext(ThemeContext)!;

/**
 * Splits a scene into equal beats no longer than the bible's cut interval. Something large must
 * change on every beat so that no shot sits still; `active` is the item carrying the highlight.
 */
export const useBeat = (items: number, maxBeatS = 4.5) => {
  const frame = useCurrentFrame();
  const {durationInFrames, fps} = useVideoConfig();
  const count = Math.max(items, Math.ceil(durationInFrames / fps / maxBeatS), 2);
  const length = durationInFrames / count;
  const beat = Math.min(count - 1, Math.floor(frame / length));
  return {
    beat,
    active: beat % items,
    revealed: (i: number) => beat >= i,
    startOf: (i: number) => Math.round(i * length),
  };
};

export const useEnter = (delay = 0): number => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  return spring({frame: frame - delay, fps, config: {damping: 200}, durationInFrames: Math.round(fps * 0.5)});
};

export const Rise: React.FC<{delay?: number; style?: React.CSSProperties; children: React.ReactNode}> = ({
  delay = 0,
  style,
  children,
}) => {
  const t = useEnter(delay);
  return <div style={{...style, opacity: t, transform: `translateY(${interpolate(t, [0, 1], [40, 0])}px)`}}>{children}</div>;
};

export const Headline: React.FC<{children: React.ReactNode; scale?: number; style?: React.CSSProperties}> = ({
  children,
  scale = 1,
  style,
}) => {
  const theme = useTheme();
  return (
    <div
      style={{
        fontFamily: theme.headline,
        fontWeight: 800,
        fontSize: theme.headlinePx * Math.max(1, scale),
        lineHeight: 1.08,
        letterSpacing: "-0.02em",
        textWrap: "balance",
        ...style,
      }}
    >
      {children}
    </div>
  );
};

export const Body: React.FC<{children: React.ReactNode; scale?: number; style?: React.CSSProperties}> = ({
  children,
  scale = 1,
  style,
}) => {
  const theme = useTheme();
  return (
    <div style={{fontFamily: theme.body, fontWeight: 600, fontSize: theme.bodyPx * Math.max(1, scale), lineHeight: 1.2, ...style}}>
      {children}
    </div>
  );
};

/** A card that fills with the accent colour while it is the active item. */
export const Card: React.FC<{active: boolean; shown?: boolean; style?: React.CSSProperties; children: React.ReactNode}> = ({
  active,
  shown = true,
  style,
  children,
}) => {
  const theme = useTheme();
  return (
    <div
      style={{
        background: active ? theme.accent : theme.surface,
        color: active ? theme.background : theme.text,
        border: `4px solid ${active ? theme.accent : theme.muted}`,
        borderRadius: 28,
        opacity: shown ? 1 : 0.25,
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        alignItems: "center",
        textAlign: "center",
        padding: 24,
        boxSizing: "border-box",
        ...style,
      }}
    >
      <div style={{visibility: shown ? "visible" : "hidden"}}>{children}</div>
    </div>
  );
};
