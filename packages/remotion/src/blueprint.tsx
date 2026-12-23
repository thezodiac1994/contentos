import React from "react";
import {AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig} from "remotion";
import {Body, Headline, useEnter, useTheme} from "./layout";
import type {SceneProps} from "./types";

type Props = SceneProps["AnnotatedIllustration"];

const clamp = {extrapolateLeft: "clamp", extrapolateRight: "clamp"} as const;
const ease = (x: number) => x * x * (3 - 2 * x);

/** 0 to 1 across the `[start, end]` share of the scene. */
const useWindow = () => {
  const frame = useCurrentFrame();
  const {durationInFrames} = useVideoConfig();
  return (window: [number, number]) => ease(interpolate(frame / durationInFrames, window, [0, 1], clamp));
};

const cameraAt = (keys: Props["camera"], view: [number, number], t: number) => {
  const all = keys?.length ? keys : [{t: 0, center: [view[0] / 2, view[1] / 2] as [number, number], zoom: 1}];
  const times = all.map((k) => k.t);
  const pick = (values: number[]) => (all.length === 1 ? values[0] : interpolate(t, times, values, {...clamp, easing: ease}));
  return {x: pick(all.map((k) => k.center[0])), y: pick(all.map((k) => k.center[1])), zoom: pick(all.map((k) => k.zoom))};
};

/** A schematic from the manifest that draws itself, with callouts and readouts. All SVG. */
export const AnnotatedIllustration: React.FC<Props> = ({title, view, strokes, callouts = [], readouts = [], camera}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {durationInFrames, width, height} = useVideoConfig();
  const window = useWindow();
  const enter = useEnter(4);
  const {box, portrait} = theme;
  const panel = readouts.length ? (portrait ? {w: box.width, h: 300} : {w: 520, h: box.height}) : {w: 0, h: 0};
  const titleHeight = title ? theme.headlinePx * 1.5 : 0;
  const area = {
    left: box.left,
    top: box.top + titleHeight,
    width: box.width - (portrait ? 0 : panel.w + (panel.w ? 40 : 0)),
    height: box.height - titleHeight - (portrait ? panel.h : 0),
  };
  const fit = Math.min(area.width / view[0], area.height / view[1]);
  const cam = cameraAt(camera, view, frame / durationInFrames);
  const scale = fit * cam.zoom;
  const place = ([x, y]: [number, number], dy = 0): [number, number] => [
    area.left + area.width / 2 + (x - cam.x) * scale,
    area.top + area.height / 2 + (y + dy - cam.y) * scale,
  ];
  const shift = (move?: {dy: number; window: [number, number]}) => (move ? move.dy * window(move.window) : 0);
  const origin = place([0, 0]);

  return (
    <AbsoluteFill>
      <svg width={width} height={height} style={{position: "absolute"}}>
        <g transform={`translate(${origin[0]} ${origin[1]}) scale(${scale})`}>
          {strokes.map((stroke, i) => {
            const p = window(stroke.draw);
            const dy = shift(stroke.move);
            if (p <= 0) return null;
            if (stroke.kind === "fill" || stroke.kind === "water") {
              return <path key={i} d={stroke.d} transform={`translate(0 ${dy})`} fill={stroke.kind === "water" ? theme.accent_alt : theme.accent} fillOpacity={0.28 * p} />;
            }
            const colour = stroke.kind === "accent" ? theme.accent : stroke.kind === "thin" ? theme.muted : theme.text;
            const weight = stroke.kind === "thin" ? 2.5 : stroke.kind === "accent" ? 8 : 5;
            const dashed = stroke.kind === "thin";
            const line = {d: stroke.d, fill: "none", stroke: colour, strokeLinecap: "round" as const, strokeLinejoin: "round" as const};
            return (
              <g key={i} transform={`translate(0 ${dy})`}>
                {dashed ? (
                  <path {...line} strokeWidth={weight / scale} strokeDasharray={`${14 / scale} ${10 / scale}`} opacity={p} />
                ) : (
                  <>
                    <path {...line} strokeWidth={(weight * 4) / scale} strokeOpacity={0.14} pathLength={1} strokeDasharray="1 2" strokeDashoffset={1 - p} />
                    <path {...line} strokeWidth={weight / scale} pathLength={1} strokeDasharray="1 2" strokeDashoffset={1 - p} />
                  </>
                )}
              </g>
            );
          })}
        </g>
        {callouts.map((callout, i) => {
          const p = window([callout.at_t, Math.min(1, callout.at_t + 0.1)]);
          if (p <= 0) return null;
          const dy = shift(callout.move);
          const a = place(callout.anchor, dy);
          const b = place(callout.label, dy);
          return (
            <g key={i} stroke={theme.accent} strokeWidth={4} fill="none">
              <circle cx={a[0]} cy={a[1]} r={14 + 26 * (1 - p)} />
              <line x1={a[0]} y1={a[1]} x2={a[0] + (b[0] - a[0]) * p} y2={a[1] + (b[1] - a[1]) * p} />
            </g>
          );
        })}
      </svg>
      {callouts.map((callout) => {
        const p = window([callout.at_t + 0.06, Math.min(1, callout.at_t + 0.14)]);
        const [x, y] = place(callout.label, shift(callout.move));
        return (
          <div key={callout.text} style={{position: "absolute", left: x, top: y, transform: "translate(-50%, -50%)", opacity: p, whiteSpace: "nowrap"}}>
            <Body style={{background: theme.background, border: `3px solid ${theme.accent}`, padding: "8px 22px"}}>{callout.text}</Body>
          </div>
        );
      })}
      {title ? (
        <div style={{position: "absolute", left: box.left, top: box.top, opacity: enter}}>
          <Headline>{title}</Headline>
          <div style={{height: 6, width: `${enter * 100}%`, background: theme.accent, marginTop: 10}} />
        </div>
      ) : null}
      {readouts.length ? (
        <div style={{position: "absolute", left: portrait ? box.left : box.left + box.width - panel.w, top: portrait ? box.top + box.height - panel.h : area.top, width: panel.w, height: portrait ? panel.h : area.height, display: "flex", flexDirection: portrait ? "row" : "column", justifyContent: "center", gap: 36}}>
          {readouts.map((readout) => {
            const p = window(readout.window);
            const value = readout.from + (readout.to - readout.from) * p;
            return (
              <div key={readout.label} style={{flex: portrait ? 1 : undefined, border: `3px solid ${theme.muted}`, background: `${theme.surface}ee`, padding: "24px 30px", opacity: enter}}>
                <Body style={{color: theme.accent_alt}}>{readout.label}</Body>
                <Headline scale={1.1} style={{fontVariantNumeric: "tabular-nums", marginTop: 8}}>
                  {value.toLocaleString("en-US", {minimumFractionDigits: readout.decimals ?? 0, maximumFractionDigits: readout.decimals ?? 0})}
                </Headline>
                <Body style={{color: theme.muted}}>{readout.unit}</Body>
                <div style={{height: 14, marginTop: 14, background: theme.background}}>
                  <div style={{height: "100%", width: `${(value / Math.max(readout.from, readout.to)) * 100}%`, background: theme.accent}} />
                </div>
              </div>
            );
          })}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
