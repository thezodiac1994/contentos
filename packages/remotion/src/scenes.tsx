import React from "react";
import {AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig} from "remotion";
import {AnnotatedIllustration} from "./blueprint";
import {
  LoadPathSchematic,
  ScaledComparatorBar,
  TurbofanCutawayFlow,
} from "./components/EngineeringPrimitives";
import {Body, Card, Headline, Rise, useBeat, useEnter, useTheme} from "./layout";
import {RouteTrace} from "./route";
import {AtlasStatement, BlueprintStatement} from "./shows";
import type {SceneProps, SupportedId} from "./types";
import {computeWhisperXCue, type CueStepInput} from "./whisperxCue";

/** Re-export engineering primitives for composition props / golden tests. */
export {LoadPathSchematic, ScaledComparatorBar, TurbofanCutawayFlow};

const processStepCueItems = (steps: SceneProps["ProcessSteps"]["steps"]): CueStepInput[] =>
  steps.map((step) => (typeof step === "string" ? {} : {start_s: step.start_s, end_s: step.end_s}));

const processStepText = (step: SceneProps["ProcessSteps"]["steps"][number], index: number): string =>
  typeof step === "string" ? step : step.text;

const Box: React.FC<{children: React.ReactNode; style?: React.CSSProperties}> = ({children, style}) => {
  const {box} = useTheme();
  return (
    <div style={{position: "absolute", ...box, display: "flex", flexDirection: "column", justifyContent: "center", ...style}}>
      {children}
    </div>
  );
};

/** Title above a set of items laid out in a row (16:9) or a column (9:16). */
const Titled: React.FC<{title?: string; children: React.ReactNode; row?: boolean; gap?: number}> = ({
  title,
  children,
  row = true,
  gap = 36,
}) => {
  const {portrait} = useTheme();
  return (
    <Box style={{justifyContent: "flex-start", gap: 56}}>
      {title ? (
        <Rise>
          <Headline style={{textAlign: portrait ? "center" : "left"}}>{title}</Headline>
        </Rise>
      ) : null}
      <div style={{flex: 1, display: "flex", flexDirection: row && !portrait ? "row" : "column", gap, justifyContent: "center", alignItems: "stretch", minHeight: 0}}>
        {children}
      </div>
    </Box>
  );
};

/** Big centred statement whose kicker and headline plates take turns holding the accent colour. */
const PlainStatement: React.FC<{title: string; kicker?: string; scale?: number}> = ({title, kicker, scale = 1.35}) => {
  const theme = useTheme();
  const {active} = useBeat(2);
  const plate = (on: boolean): React.CSSProperties => ({
    background: on ? theme.accent : "transparent",
    color: on ? theme.background : theme.text,
    border: `5px solid ${theme.accent}`,
    borderRadius: 32,
  });
  return (
    <Box style={{alignItems: "center", textAlign: "center", gap: 48}}>
      {kicker ? (
        <Rise>
          <Body style={{...plate(active === 1), padding: "18px 44px", textWrap: "balance"}}>{kicker}</Body>
        </Rise>
      ) : null}
      <Rise delay={4} style={{alignSelf: "stretch"}}>
        <Headline scale={theme.portrait ? 1.1 : scale} style={{...plate(active === 0), padding: "56px 40px"}}>
          {title}
        </Headline>
      </Rise>
    </Box>
  );
};

const Statement: React.FC<{title: string; kicker?: string; scale?: number}> = (props) => {
  const {style} = useTheme();
  if (style === "blueprint") return <BlueprintStatement {...props} />;
  if (style === "atlas") return <AtlasStatement {...props} />;
  return <PlainStatement {...props} />;
};

const QuoteReveal: React.FC<SceneProps["QuoteReveal"]> = ({quote, attribution}) => (
  <Statement title={`“${quote}”`} kicker={attribution} scale={1} />
);

const Chart: React.FC<SceneProps["AnimatedChart"]> = ({title, bars}) => {
  const theme = useTheme();
  const {active} = useBeat(bars.length, 3.5);
  const grow = useEnter(6);
  const max = Math.max(1, ...bars.map((b) => b.value));
  return (
    <Box style={{justifyContent: "flex-start", gap: 40}}>
      <Headline style={{textAlign: theme.portrait ? "center" : "left"}}>{title}</Headline>
      <div style={{flex: 1, display: "flex", gap: theme.portrait ? 24 : 72, alignItems: "stretch", minHeight: 0}}>
        {bars.map((bar, i) => (
          <div key={bar.label} style={{flex: 1, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", gap: 16}}>
            <Body scale={1.2} style={{color: i === active ? theme.accent : theme.text}}>{bar.value}</Body>
            <div style={{flex: 1, width: "100%", display: "flex", alignItems: "flex-end", background: i === active ? `${theme.accent}59` : theme.surface, borderRadius: 20}}>
              <div style={{width: "100%", height: `${Math.max(3, (bar.value / max) * 100 * grow)}%`, borderRadius: 20, background: i === active ? theme.accent : theme.muted}} />
            </div>
            <Body style={{color: i === active ? theme.background : theme.muted, background: i === active ? theme.accent : "transparent", borderRadius: 14, padding: "4px 16px"}}>
              {bar.label}
            </Body>
          </div>
        ))}
      </div>
    </Box>
  );
};

const Counter: React.FC<SceneProps["NumberCounter"]> = ({value, unit, label}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {active} = useBeat(2, 3.5);
  const shown = Math.round(interpolate(frame, [0, 45], [0, value], {extrapolateRight: "clamp"}));
  return (
    <Box style={{alignItems: "center", textAlign: "center", gap: 40}}>
      <div style={{color: active === 0 ? theme.accent : theme.text}}>
        <Headline scale={3.4} style={{fontVariantNumeric: "tabular-nums"}}>{shown.toLocaleString("en-US")}</Headline>
        <Headline>{unit}</Headline>
      </div>
      <Body scale={1.3} style={{background: active === 1 ? theme.accent : theme.surface, color: active === 1 ? theme.background : theme.text, borderRadius: 28, padding: "28px 56px", alignSelf: "stretch", textWrap: "balance"}}>
        {label}
      </Body>
    </Box>
  );
};

const Table: React.FC<SceneProps["ComparisonTable"]> = ({columns, rows}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const rowCue = computeWhisperXCue({
    frame,
    fps,
    durationInFrames,
    items: rows.map((r) => ({start_s: r.start_s, end_s: r.end_s})),
    transitionFrames: 10,
    dimmedOpacity: 0.65,
    leadInFrames: 10,
    tailFrames: 18,
  });
  const line: React.CSSProperties = {display: "grid", gridTemplateColumns: "1.2fr 1fr 1fr", gap: 20, alignItems: "center", padding: "32px 28px", borderRadius: 24};
  const mutedBorder = theme.muted;
  const accentColor = theme.accent;
  return (
    <Box style={{gap: 20, textAlign: "center"}}>
      <div style={{...line, color: theme.accent_alt}}>
        <span />
        {columns.map((c) => <Body key={c}>{c}</Body>)}
      </div>
      {rows.map((row, i) => {
        const state = rowCue.steps[i];
        return (
          <div
            key={row.label}
            style={{
              ...line,
              background: state.active ? theme.accent : theme.surface,
              color: state.active ? theme.background : theme.text,
              opacity: state.opacity,
              border: `4px solid ${state.active ? theme.accent_alt : mutedBorder}`,
              transform: `scale(${state.scale})`,
              transformOrigin: "left center",
            }}
          >
            <Body style={{textAlign: "left"}}>{row.label}</Body>
            {row.values.map((v, j) => <Body key={j}>{v}</Body>)}
          </div>
        );
      })}
    </Box>
  );
};

const Timeline: React.FC<SceneProps["Timeline"]> = ({title, events}) => {
  const theme = useTheme();
  const {active, revealed} = useBeat(events.length);
  return (
    <Titled title={title}>
      {events.map((e, i) => (
        <Card key={e.when} active={i === active} shown={revealed(i)} style={{flex: 1, height: theme.portrait ? undefined : 440, alignSelf: theme.portrait ? "stretch" : "center"}}>
          <Headline>{e.when}</Headline>
          <Body style={{marginTop: 20}}>{e.label}</Body>
        </Card>
      ))}
    </Titled>
  );
};

const Steps: React.FC<SceneProps["ProcessSteps"]> = ({title, steps}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const cue = computeWhisperXCue({
    frame,
    fps,
    durationInFrames,
    items: processStepCueItems(steps),
    transitionFrames: 12,
    dimmedOpacity: 0.48,
    leadInFrames: 8,
    tailFrames: 16,
  });
  const mutedBorder = theme.muted;
  const accentColor = theme.accent;
  return (
    <Titled title={title} row={false} gap={24}>
      {steps.map((step, i) => {
        const state = cue.steps[i];
        const label = processStepText(step, i);
        return (
          <Card
            key={`${i}-${label}`}
            active={state.active}
            shown={state.revealed}
            style={{
              flex: 1,
              maxHeight: 200,
              opacity: state.opacity,
              transform: `scale(${state.scale})`,
              borderColor: state.active ? accentColor : mutedBorder,
            }}
          >
            <Body>{`${i + 1}. ${label}`}</Body>
          </Card>
        );
      })}
    </Titled>
  );
};

const Diagram: React.FC<SceneProps["DiagramBuild"]> = ({title, nodes}) => {
  const theme = useTheme();
  const {active, revealed} = useBeat(nodes.length);
  return (
    <Titled title={title} gap={0}>
      {nodes.map((node, i) => (
        <React.Fragment key={node}>
          {i > 0 ? (
            <div style={{alignSelf: "center", width: theme.portrait ? 10 : 90, height: theme.portrait ? 60 : 10, background: revealed(i) ? theme.accent_alt : theme.surface}} />
          ) : null}
          <Card active={i === active} shown={revealed(i)} style={{flex: 1, maxHeight: theme.portrait ? 240 : 360, alignSelf: theme.portrait ? "stretch" : "center", height: theme.portrait ? undefined : 360}}>
            <Body scale={1.2}>{node}</Body>
          </Card>
        </React.Fragment>
      ))}
    </Titled>
  );
};

/** A fictional, code-drawn map: stops along a route, with the walker moving stop to stop. */
const MapJourney: React.FC<SceneProps["MapJourney"]> = ({title, stops}) => {
  const theme = useTheme();
  const {active, revealed, startOf} = useBeat(stops.length);
  const travel = useEnter(startOf(active));
  const width = theme.box.width;
  const height = theme.box.height - theme.headlinePx * (theme.portrait ? 2.6 : 1.6);
  const at = (i: number) => {
    const t = stops.length === 1 ? 0.5 : i / (stops.length - 1);
    return theme.portrait
      ? {x: width * (i % 2 ? 0.68 : 0.32), y: height * (0.82 - 0.68 * t)}
      : {x: width * (0.12 + 0.76 * t), y: height * (i % 2 ? 0.3 : 0.68)};
  };
  const from = at(Math.max(0, active - 1));
  const to = at(active);
  return (
    <Box style={{justifyContent: "flex-start", gap: 24}}>
      <Headline style={{textAlign: theme.portrait ? "center" : "left"}}>{title}</Headline>
      <div style={{position: "relative", width, height, background: theme.surface, borderRadius: 40, overflow: "hidden"}}>
        <svg width={width} height={height} style={{position: "absolute"}}>
          {[0.2, 0.5, 0.8].map((y) => (
            <path key={y} d={`M0 ${height * y} Q ${width * 0.3} ${height * (y - 0.14)} ${width * 0.55} ${height * y} T ${width} ${height * y}`} fill="none" stroke={theme.accent_alt} strokeOpacity={0.25} strokeWidth={10} />
          ))}
          <polyline points={stops.map((_, i) => `${at(i).x},${at(i).y}`).join(" ")} fill="none" stroke={theme.muted} strokeWidth={10} strokeDasharray="24 20" />
          <circle cx={interpolate(travel, [0, 1], [from.x, to.x])} cy={interpolate(travel, [0, 1], [from.y, to.y])} r={46} fill={theme.accent} />
        </svg>
        {stops.map((stop, i) => (
          <div key={stop} style={{position: "absolute", left: at(i).x, top: at(i).y + 64, transform: "translateX(-50%)", opacity: revealed(i) ? 1 : 0.3}}>
            <Body style={{background: i === active ? theme.accent : theme.background, color: i === active ? theme.background : theme.text, borderRadius: 20, padding: "20px 48px", whiteSpace: "nowrap"}}>
              {stop}
            </Body>
          </div>
        ))}
      </div>
    </Box>
  );
};

const KeyTerm: React.FC<SceneProps["KeyTerm"]> = ({term, definition}) => <Statement title={term} kicker={definition} scale={1.5} />;

const KineticType: React.FC<SceneProps["KineticType"]> = ({lines}) => {
  const theme = useTheme();
  const {active, revealed} = useBeat(lines.length, 3.5);
  return (
    <Box style={{gap: 32, alignItems: "stretch", textAlign: "center"}}>
      {lines.map((line, i) => (
        <Headline key={line} scale={1.2} style={{padding: "24px 32px", borderRadius: 24, background: i === active ? theme.accent : "transparent", color: i === active ? theme.background : theme.text, opacity: revealed(i) ? 1 : 0.2}}>
          {line}
        </Headline>
      ))}
    </Box>
  );
};

const ChapterCard: React.FC<SceneProps["ChapterCard"]> = ({number, title}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {durationInFrames} = useVideoConfig();
  const entrance = interpolate(frame, [0, 18], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const ruleExpand = interpolate(frame, [6, 30], [0, 100], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const exitFade = interpolate(
    frame,
    [Math.max(0, durationInFrames - 15), Math.max(1, durationInFrames - 1)],
    [1, 0],
    {extrapolateLeft: "clamp", extrapolateRight: "clamp"},
  );
  const opacity = entrance * exitFade;
  const translateY = interpolate(entrance, [0, 1], [16, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const plate: React.CSSProperties = {
    border: `5px solid ${theme.accent}`,
    borderRadius: 32,
    padding: "28px 44px",
  };
  return (
    <Box style={{alignItems: "center", textAlign: "center", gap: 40, opacity, transform: `translateY(${translateY}px)`}}>
      <Body style={{...plate, color: theme.accent}}>{`Chapter ${number}`}</Body>
      <Headline scale={1.35} style={{...plate, color: theme.text, textWrap: "balance"}}>
        {title}
      </Headline>
      <div
        style={{
          alignSelf: "stretch",
          height: 6,
          borderRadius: 4,
          background: theme.surface,
          overflow: "hidden",
        }}
      >
        <div style={{height: "100%", width: `${ruleExpand}%`, background: theme.accent}} />
      </div>
    </Box>
  );
};

const ColdOpen: React.FC<SceneProps["ColdOpen"]> = ({title, kicker}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {durationInFrames} = useVideoConfig();
  const hookScale = interpolate(frame, [0, Math.max(1, durationInFrames - 1)], [1.0, 1.035], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const hookOpacity = interpolate(frame, [0, 12], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const plate: React.CSSProperties = {
    border: `5px solid ${theme.accent}`,
    borderRadius: 32,
    padding: "40px 44px",
    textWrap: "balance",
  };
  return (
    <Box
      style={{
        alignItems: "center",
        textAlign: "center",
        gap: 40,
        opacity: hookOpacity,
        transform: `scale(${hookScale})`,
      }}
    >
      {kicker ? (
        <Body style={{...plate, color: theme.accent, background: "transparent"}}>{kicker}</Body>
      ) : null}
      <Headline scale={theme.portrait ? 1.1 : 1.35} style={{...plate, color: theme.text}}>
        {title}
      </Headline>
    </Box>
  );
};

export const SCENES: {[K in SupportedId]: React.FC<SceneProps[K]>} = {
  ColdOpen,
  RouteTrace,
  AnnotatedIllustration,
  ChapterCard,
  QuoteReveal,
  Outro: Statement,
  AnimatedChart: Chart,
  NumberCounter: Counter,
  ComparisonTable: Table,
  Timeline,
  ProcessSteps: Steps,
  DiagramBuild: Diagram,
  MapJourney,
  KeyTerm,
  KineticType,
  ShortHook: Statement,
  ShortPayoff: Statement,
};

export const Background: React.FC = () => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{backgroundColor: theme.background}}>
      <AbsoluteFill
        style={{
          backgroundImage: `radial-gradient(${theme.surface} 3px, transparent 4px)`,
          backgroundSize: "56px 56px",
          backgroundPosition: `${frame * 0.2}px ${frame * 0.1}px`,
        }}
      />
    </AbsoluteFill>
  );
};

/** The plain show's scene change: an accent sheet that sweeps off to the left. */
export const Transition: React.FC = () => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  if (frame > 9) return null;
  return <AbsoluteFill style={{background: theme.accent_alt, transform: `translateX(${interpolate(frame, [0, 9], [0, -100])}%)`, opacity: 0.9}} />;
};
