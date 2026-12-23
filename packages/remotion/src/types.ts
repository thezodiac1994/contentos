import type {SceneManifest, ShowBible} from "@contentos/contracts";

export type Scene = SceneManifest["scenes"][number];
export type CompositionId = Scene["composition_id"];
export type VideoProps = {bible: ShowBible; manifest: SceneManifest};

/** Shapes of `scene.props`, which the shared schema leaves open. */
export type SceneProps = {
  ColdOpen: {title: string; kicker?: string};
  ChapterCard: {number: number; title: string};
  QuoteReveal: {quote: string; attribution: string};
  Outro: {title: string; kicker?: string};
  AnimatedChart: {title: string; bars: {label: string; value: number}[]};
  NumberCounter: {value: number; unit: string; label: string};
  ComparisonTable: {columns: [string, string]; rows: {label: string; values: [string, string]}[]};
  Timeline: {title: string; events: {when: string; label: string}[]};
  ProcessSteps: {title: string; steps: string[]};
  DiagramBuild: {title: string; nodes: string[]};
  MapJourney: {title: string; stops: string[]};
  KeyTerm: {term: string; definition: string};
  KineticType: {lines: string[]};
  ShortHook: {title: string; kicker?: string};
  ShortPayoff: {title: string; kicker?: string};
};

export type SupportedId = keyof SceneProps;
