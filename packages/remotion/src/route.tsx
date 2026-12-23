import React, {useLayoutEffect, useMemo, useRef} from "react";
import {AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig} from "remotion";
import {type CameraKey, cameraAt, COUNTRIES, GRATICULE, LAKES, LAND, project, type Ring, spline, tiltPoint} from "./geo";
import {Body, Headline, useEnter, useTheme} from "./layout";
import type {SceneProps} from "./types";

const TILT = (22 * Math.PI) / 180;

const useMapView = (keys: CameraKey[]) => {
  const frame = useCurrentFrame();
  const {width, height, durationInFrames} = useVideoConfig();
  const camera = cameraAt(keys, frame / Math.max(1, durationInFrames - 1));
  // In portrait the span still frames the same stretch of longitude, a little wider than the screen.
  const scale = (height > width ? width * 1.25 : width) / camera.span;
  const depth = width * 1.6;
  return {
    camera,
    scale,
    depth,
    width,
    height,
    /** Screen position of a projected point, after the tilt. */
    screen: ([x, y]: [number, number]): [number, number] => {
      const [sx, sy] = tiltPoint((x - camera.x) * scale, (y - camera.y) * scale, TILT, depth);
      return [width / 2 + sx, height / 2 + sy];
    },
  };
};

/**
 * Country borders, lakes and graticule on a tilted plane, with a raised edge under the land.
 * Drawn on a canvas with the tilt applied per point: CSS 3D over a large SVG renders many times slower.
 */
export const WorldMap: React.FC<{keys: CameraKey[]; highlight?: string[]}> = ({keys, highlight = []}) => {
  const theme = useTheme();
  const view = useMapView(keys);
  const {camera, scale, width, height} = view;
  const canvas = useRef<HTMLCanvasElement>(null);

  useLayoutEffect(() => {
    const ctx = canvas.current!.getContext("2d")!;
    const reach = {x: (width * 0.9) / scale, y: (height * 1.1) / scale};
    const clamp = (v: number, c: number, r: number) => Math.max(c - 2 * r, Math.min(c + 2 * r, v));
    const trace = (rings: Ring[], lift = 0) => {
      ctx.beginPath();
      for (const {points, box} of rings) {
        if (box[2] < camera.x - reach.x || box[0] > camera.x + reach.x || box[3] < camera.y - reach.y || box[1] > camera.y + reach.y) continue;
        points.forEach(([px, py], i) => {
          const [x, y] = view.screen([clamp(px, camera.x, reach.x), clamp(py, camera.y, reach.y)]);
          if (i) ctx.lineTo(x, y + lift);
          else ctx.moveTo(x, y + lift);
        });
        ctx.closePath();
      }
    };
    ctx.fillStyle = theme.background;
    ctx.fillRect(0, 0, width, height);
    ctx.strokeStyle = `${theme.accent_alt}4d`;
    ctx.lineWidth = 2;
    for (const line of GRATICULE) {
      ctx.beginPath();
      line.forEach(([px, py], i) => {
        const [x, y] = view.screen([clamp(px, camera.x, reach.x), clamp(py, camera.y, reach.y)]);
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      });
      ctx.stroke();
    }
    trace(LAND, 14);
    ctx.fillStyle = theme.muted;
    ctx.fill();
    trace(LAND);
    ctx.fillStyle = theme.surface;
    ctx.fill();
    ctx.strokeStyle = theme.muted;
    ctx.lineWidth = 2.5;
    ctx.lineJoin = "round";
    ctx.stroke();
    for (const country of COUNTRIES) {
      if (!highlight.includes(country.name)) continue;
      trace(country.rings);
      ctx.fillStyle = `${theme.accent}4d`;
      ctx.fill();
    }
    trace(LAKES);
    ctx.fillStyle = theme.background;
    ctx.fill();
    const vignette = ctx.createRadialGradient(width / 2, height / 2, Math.min(width, height) * 0.45, width / 2, height / 2, Math.hypot(width, height) / 2);
    vignette.addColorStop(0, `${theme.text}00`);
    vignette.addColorStop(1, `${theme.text}66`);
    ctx.fillStyle = vignette;
    ctx.fillRect(0, 0, width, height);
  });

  return <canvas ref={canvas} width={width} height={height} style={{position: "absolute"}} />;
};

const Route: React.FC<{route: SceneProps["RouteTrace"]["routes"][number]; view: ReturnType<typeof useMapView>}> = ({route, view}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {durationInFrames} = useVideoConfig();
  const samples = useMemo(() => spline(route.points), [route.points]);
  const [start, end] = route.draw ?? [0, 0];
  const progress = end > start ? interpolate(frame / durationInFrames, [start, end], [0, 1], {extrapolateLeft: "clamp", extrapolateRight: "clamp"}) : 1;
  if (progress <= 0) return null;
  const points = samples.slice(0, Math.max(2, Math.ceil(progress * samples.length))).map(view.screen);
  const d = `M${points.map((p) => p.join(" ")).join("L")}`;
  const ghost = route.style === "ghost";
  const head = points[points.length - 1];
  const before = points[points.length - 2];
  const heading = (Math.atan2(head[1] - before[1], head[0] - before[0]) * 180) / Math.PI;
  return (
    <g>
      {ghost ? null : <path d={d} fill="none" stroke={theme.text} strokeOpacity={0.25} strokeWidth={16} strokeLinecap="round" transform="translate(0 10)" />}
      <path d={d} fill="none" stroke={ghost ? theme.text : theme.accent} strokeOpacity={ghost ? 0.55 : 1} strokeWidth={ghost ? 7 : 13} strokeLinecap="round" strokeLinejoin="round" strokeDasharray={ghost ? "4 22" : undefined} />
      {!ghost && progress < 1 ? (
        <path d="M30 0L-20 -20L-8 0L-20 20Z" fill={theme.accent} stroke={theme.surface} strokeWidth={5} transform={`translate(${head[0]} ${head[1]}) rotate(${heading}) scale(1.3)`} />
      ) : null}
    </g>
  );
};

const Place: React.FC<{place: SceneProps["RouteTrace"]["places"][number]; view: ReturnType<typeof useMapView>; delay: number}> = ({place, view, delay}) => {
  const theme = useTheme();
  const t = useEnter(delay);
  const [x, y] = view.screen(project(place.at));
  const side = place.side ?? "right";
  const offset = {right: "translate(34px, -50%)", left: "translate(calc(-100% - 34px), -50%)", top: "translate(-50%, calc(-100% - 34px))", bottom: "translate(-50%, 34px)"}[side];
  return (
    <div style={{position: "absolute", left: x, top: y, opacity: t}}>
      <div style={{position: "absolute", width: 30, height: 30, borderRadius: 15, background: theme.accent, border: `6px solid ${theme.surface}`, boxSizing: "border-box", transform: `translate(-50%, -50%) scale(${2 - t})`, boxShadow: `0 8px 14px ${theme.text}66`}} />
      <div style={{position: "absolute", transform: offset, whiteSpace: "nowrap"}}>
        <Body style={{background: theme.surface, color: theme.text, padding: "8px 22px", borderRadius: 8, boxShadow: `0 10px 24px ${theme.text}55`}}>{place.name}</Body>
      </div>
    </div>
  );
};

export const RouteTrace: React.FC<SceneProps["RouteTrace"]> = ({title, places, routes, camera, highlight, stat}) => {
  const theme = useTheme();
  const view = useMapView(camera);
  const frame = useCurrentFrame();
  const enter = useEnter(8);
  const shown = stat ? Math.round(interpolate(frame, [10, 55], [0, stat.value], {extrapolateLeft: "clamp", extrapolateRight: "clamp"})) : 0;
  const paper: React.CSSProperties = {background: theme.surface, color: theme.text, boxShadow: `0 18px 40px ${theme.text}66`, borderLeft: `18px solid ${theme.accent}`};
  return (
    <AbsoluteFill>
      <WorldMap keys={camera} highlight={highlight} />
      <svg width={view.width} height={view.height} style={{position: "absolute"}}>
        {routes.map((route, i) => <Route key={i} route={route} view={view} />)}
      </svg>
      {places.map((place, i) => <Place key={place.name} place={place} view={view} delay={8 + i * 8} />)}
      {title ? (
        <div style={{position: "absolute", left: theme.box.left, ...(theme.portrait ? {top: theme.box.top} : {bottom: view.height - theme.box.top - theme.box.height}), maxWidth: theme.box.width, transform: `translateX(${(1 - enter) * -60}px)`, opacity: enter}}>
          <Headline style={{...paper, padding: "18px 40px 24px"}}>{title}</Headline>
        </div>
      ) : null}
      {stat ? (
        <div style={{position: "absolute", right: theme.portrait ? undefined : view.width - theme.box.left - theme.box.width, left: theme.portrait ? theme.box.left : undefined, bottom: view.height - theme.box.top - theme.box.height, opacity: enter}}>
          <div style={{...paper, padding: "20px 44px", textAlign: "right"}}>
            <Headline scale={1.5} style={{color: theme.accent, fontVariantNumeric: "tabular-nums"}}>{shown.toLocaleString("en-US")}</Headline>
            <Body>{stat.unit}</Body>
          </div>
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
