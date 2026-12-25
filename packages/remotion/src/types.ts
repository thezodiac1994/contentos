import type {SceneManifest, ShowBible} from "@contentos/contracts";

export type Scene = SceneManifest["scenes"][number];
export type CompositionId = Scene["composition_id"];
export type VideoProps = {bible: ShowBible; manifest: SceneManifest};

/** Shapes of `scene.props`, which the shared schema leaves open. */
export type SceneProps = {
  RouteTrace: {
    title?: string;
    places: {name: string; at: [number, number]; side?: "left" | "right" | "top" | "bottom"}[];
    /** `draw` is the share of the scene over which the line is traced; without it the line is already there. */
    routes: {points: [number, number][]; style?: "primary" | "ghost"; draw?: [number, number]}[];
    camera: {t: number; center: [number, number]; span: number}[];
    /** Natural Earth country names. */
    highlight?: string[];
    stat?: {value: number; unit: string};
  };
  AnnotatedIllustration: {
    title?: string;
    /** Size of the drawing's own coordinate space. */
    view: [number, number];
    strokes: {d: string; kind?: "line" | "thin" | "accent" | "fill" | "water"; draw: [number, number]; move?: Move}[];
    callouts?: {text: string; anchor: [number, number]; label: [number, number]; at_t: number; move?: Move}[];
    /** Values must be real: they are shown to viewers as measurements. */
    readouts?: {label: string; unit: string; from: number; to: number; decimals?: number; window: [number, number]}[];
    camera?: {t: number; center: [number, number]; zoom: number}[];
  };
  ColdOpen: {title: string; kicker?: string};
  ChapterCard: {number: number; title: string};
  QuoteReveal: {quote: string; attribution: string};
  Outro: {title: string; kicker?: string};
  AnimatedChart: {title: string; bars: {label: string; value: number}[]};
  NumberCounter: {value: number; unit: string; label: string};
  ComparisonTable: {
    columns: [string, string];
    rows: {label: string; values: [string, string]; start_s?: number; end_s?: number}[];
  };
  Timeline: {title: string; events: {when: string; label: string}[]};
  ProcessSteps: {title: string; steps: (string | {text: string; start_s?: number; end_s?: number})[]};
  DiagramBuild: {title: string; nodes: string[]};
  MapJourney: {title: string; stops: string[]};
  KeyTerm: {term: string; definition: string};
  KineticType: {lines: string[]};
  ShortHook: {title: string; kicker?: string};
  ShortPayoff: {title: string; kicker?: string};
};

export type Move = {dy: number; window: [number, number]};

export type SupportedId = keyof SceneProps;
