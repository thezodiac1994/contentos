import world from "./mapdata/world.json";

export type LonLat = [number, number];
export type CameraKey = {t: number; center: LonLat; span: number};

/** Web Mercator in degree units, y pointing down. */
export const project = ([lon, lat]: number[]): [number, number] => {
  const clamped = Math.max(-82, Math.min(82, lat));
  return [lon, (-180 / Math.PI) * Math.log(Math.tan(Math.PI / 4 + (clamped * Math.PI) / 360))];
};

export type Ring = {points: [number, number][]; box: [number, number, number, number]};

const toRing = (ring: number[][]): Ring => {
  const points = ring.map(project);
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  return {points, box: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]};
};

export const COUNTRIES = world.countries.map((c) => ({name: c.name, rings: c.rings.map(toRing)}));
export const LAND = COUNTRIES.flatMap((c) => c.rings);
export const LAKES = world.lakes.map(toRing);

export const GRATICULE: [number, number][][] = [
  ...Array.from({length: 37}, (_, i) => Array.from({length: 31}, (_, j): [number, number] => [-180 + i * 10, -150 + j * 10])),
  ...Array.from({length: 15}, (_, i) => Array.from({length: 73}, (_, j): [number, number] => [-180 + j * 5, project([0, -70 + i * 10])[1]])),
];

const smooth = (x: number) => x * x * (3 - 2 * x);

/** `span` is the longitude range across the frame width; it is interpolated geometrically. */
export const cameraAt = (keys: CameraKey[], t: number) => {
  const next = keys.findIndex((k) => k.t > t);
  const b = keys[next === -1 ? keys.length - 1 : next];
  const a = keys[next <= 0 ? (next === 0 ? 0 : keys.length - 1) : next - 1];
  const f = a === b ? 0 : smooth((t - a.t) / (b.t - a.t));
  const from = project(a.center);
  const to = project(b.center);
  return {
    x: from[0] + (to[0] - from[0]) * f,
    y: from[1] + (to[1] - from[1]) * f,
    span: a.span * (b.span / a.span) ** f,
  };
};

/** Where a point on a plane tilted by `tilt` radians about its horizontal centre line lands on screen. */
export const tiltPoint = (x: number, y: number, tilt: number, depth: number): [number, number] => {
  const scale = depth / (depth - y * Math.sin(tilt));
  return [x * scale, y * Math.cos(tilt) * scale];
};

/** Catmull-Rom samples through the waypoints, in projected units. */
export const spline = (points: LonLat[], perSegment = 14): [number, number][] => {
  const p = points.map(project);
  const out: [number, number][] = [];
  for (let i = 0; i < p.length - 1; i++) {
    const [a, b, c, d] = [p[Math.max(0, i - 1)], p[i], p[i + 1], p[Math.min(p.length - 1, i + 2)]];
    for (let s = 0; s < perSegment; s++) {
      const u = s / perSegment;
      const at = (k: 0 | 1) =>
        0.5 * (2 * b[k] + (c[k] - a[k]) * u + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * u ** 2 + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * u ** 3);
      out.push([at(0), at(1)]);
    }
  }
  out.push(p[p.length - 1]);
  return out;
};
