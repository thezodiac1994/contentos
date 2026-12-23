/** Each style's backdrop, scene change and title card. These differ in layout and motion, not only colour. */
import React from "react";
import {AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig} from "remotion";
import {Body, Headline, useBeat, useEnter, useTheme} from "./layout";
import {WorldMap} from "./route";

const BlueprintBackground: React.FC = () => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {width, height} = useVideoConfig();
  const grid = (size: number, alpha: string, speed: number): React.CSSProperties => ({
    backgroundImage: `linear-gradient(${theme.muted}${alpha} 2px, transparent 2px), linear-gradient(90deg, ${theme.muted}${alpha} 2px, transparent 2px)`,
    backgroundSize: `${size}px ${size}px`,
    backgroundPosition: `${frame * speed}px ${frame * speed * 0.6}px`,
  });
  const margin = 28;
  const trace = Array.from({length: 61}, (_, i) => `${i * 8} ${28 + 20 * Math.sin(i * 0.45 + frame * 0.12) * Math.sin(i * 0.11)}`).join("L");
  return (
    <AbsoluteFill style={{background: theme.background}}>
      <AbsoluteFill style={grid(48, "1c", 0.25)} />
      <AbsoluteFill style={grid(240, "38", 0.6)} />
      <AbsoluteFill style={{background: `radial-gradient(ellipse at 45% 45%, transparent 40%, #00000088 100%)`}} />
      <svg width={width} height={height} style={{position: "absolute"}} fill="none" stroke={theme.muted} strokeWidth={3}>
        <rect x={margin} y={margin} width={width - margin * 2} height={height - margin * 2} strokeOpacity={0.6} />
        {Array.from({length: 24}, (_, i) => (
          <line key={i} x1={(width / 24) * i} y1={margin} x2={(width / 24) * i} y2={margin + (i % 4 ? 12 : 24)} />
        ))}
        <g transform={`translate(${width - 160} 150) rotate(${frame * 0.8})`} strokeOpacity={0.5}>
          <circle r={84} strokeDasharray="4 14" />
          <circle r={58} />
          <path d="M-104 0H104M0 -104V104" />
        </g>
        <path d={`M${trace}`} transform={`translate(${margin + 30} ${height - margin - 66})`} stroke={theme.accent_alt} strokeOpacity={0.7} />
      </svg>
    </AbsoluteFill>
  );
};

const AtlasBackground: React.FC = () => {
  const theme = useTheme();
  return (
    <AbsoluteFill>
      <WorldMap keys={[{t: 0, center: [-95, 18], span: 120}, {t: 1, center: [-70, 8], span: 92}]} />
      <AbsoluteFill style={{background: `${theme.background}33`}} />
    </AbsoluteFill>
  );
};

export const ShowBackground: React.FC<{plain: React.ReactNode}> = ({plain}) => {
  const {style} = useTheme();
  if (style === "blueprint") return <BlueprintBackground />;
  if (style === "atlas") return <AtlasBackground />;
  return <>{plain}</>;
};

const TRANSITION_FRAMES = 14;

/** Reveals an incoming scene: a plotter head for blueprint, a turning map sheet for atlas. */
export const Reveal: React.FC<{enabled: boolean; children: React.ReactNode}> = ({enabled, children}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const p = interpolate(frame, [0, TRANSITION_FRAMES], [0, 1], {extrapolateRight: "clamp"});
  if (!enabled || theme.style === "plain" || p >= 1) return <>{children}</>;
  if (theme.style === "blueprint") {
    return (
      <>
        <AbsoluteFill style={{clipPath: `inset(0 ${(1 - p) * 100}% 0 0)`}}>{children}</AbsoluteFill>
        <div style={{position: "absolute", top: 0, bottom: 0, left: `${p * 100}%`, width: 8, background: theme.accent, boxShadow: `0 0 60px 18px ${theme.accent}88`}} />
      </>
    );
  }
  const edge = p * 140;
  return (
    <>
      <AbsoluteFill style={{clipPath: `polygon(0 0, ${edge}% 0, ${edge - 40}% 100%, 0 100%)`, transform: `scale(${1.08 - 0.08 * p})`}}>{children}</AbsoluteFill>
      <AbsoluteFill style={{clipPath: `polygon(${edge}% 0, ${edge + 7}% 0, ${edge - 33}% 100%, ${edge - 40}% 100%)`, background: `linear-gradient(100deg, ${theme.muted}, ${theme.surface})`}} />
    </>
  );
};

type StatementProps = {title: string; kicker?: string};

export const BlueprintStatement: React.FC<StatementProps> = ({title, kicker}) => {
  const theme = useTheme();
  const {active} = useBeat(2);
  const draw = useEnter(4);
  const {box} = theme;
  const corner = (x: "left" | "right", y: "top" | "bottom"): React.CSSProperties => ({
    position: "absolute", [x]: -4, [y]: -4, width: 90 * draw, height: 90 * draw, [`border${x === "left" ? "Left" : "Right"}`]: `8px solid ${theme.accent}`, [`border${y === "top" ? "Top" : "Bottom"}`]: `8px solid ${theme.accent}`,
  });
  return (
    <div style={{position: "absolute", ...box, display: "flex", flexDirection: "column", justifyContent: "center", alignItems: "flex-start", gap: 40}}>
      {kicker ? <Body style={{color: active === 1 ? theme.background : theme.accent_alt, background: active === 1 ? theme.accent_alt : "transparent", border: `3px solid ${theme.accent_alt}`, padding: "10px 26px"}}>{kicker}</Body> : null}
      <div style={{position: "relative", padding: "60px 56px", background: active === 0 ? `${theme.accent_alt}40` : "transparent", maxWidth: "100%", boxSizing: "border-box"}}>
        <div style={corner("left", "top")} />
        <div style={corner("right", "top")} />
        <div style={corner("left", "bottom")} />
        <div style={corner("right", "bottom")} />
        <Headline scale={theme.portrait ? 1 : 1.35} style={{clipPath: `inset(0 ${(1 - draw) * 100}% 0 0)`}}>{title}</Headline>
      </div>
      <svg width={box.width} height={40} stroke={theme.muted} strokeWidth={3} fill="none">
        <path d={`M2 20H${box.width * 0.82 * draw}M2 4V36M${box.width * 0.82 * draw} 4V36`} />
      </svg>
    </div>
  );
};

export const AtlasStatement: React.FC<StatementProps> = ({title, kicker}) => {
  const theme = useTheme();
  const t = useEnter(8);
  const {box} = theme;
  return (
    <div style={{position: "absolute", ...box, display: "flex", flexDirection: "column", justifyContent: theme.portrait ? "center" : "flex-end", alignItems: "flex-start"}}>
      {kicker ? <Body style={{background: theme.accent, color: theme.surface, padding: "12px 34px", transform: `translateX(${(1 - t) * -80}px)`, opacity: t}}>{kicker}</Body> : null}
      <div style={{background: theme.surface, color: theme.text, padding: "36px 56px 44px", boxShadow: `0 30px 60px ${theme.text}77`, transform: `perspective(1400px) rotateX(${(1 - t) * 60}deg)`, transformOrigin: "bottom", maxWidth: "100%", boxSizing: "border-box"}}>
        <Headline scale={theme.portrait ? 1 : 1.3} style={{textAlign: "left"}}>{title}</Headline>
        <div style={{height: 10, width: `${t * 100}%`, background: theme.accent_alt, marginTop: 18}} />
      </div>
    </div>
  );
};
