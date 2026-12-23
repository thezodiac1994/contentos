/* Generated from schemas/scene_props.schema.json. Run pnpm contracts:generate. */

/**
 * The shape of a scene's props, keyed by composition_id. A composition not listed here has no renderer yet.
 */
export interface SceneProps {
  ColdOpen?: {
    title: string;
    kicker?: string;
  };
  Outro?: {
    title: string;
    kicker?: string;
  };
  ShortHook?: {
    title: string;
    kicker?: string;
  };
  ShortPayoff?: {
    title: string;
    kicker?: string;
  };
  ChapterCard?: {
    number: number;
    title: string;
  };
  QuoteReveal?: {
    quote: string;
    attribution: string;
  };
  AnimatedChart?: {
    title: string;
    /**
     * @minItems 1
     */
    bars: [
      {
        label: string;
        value: number;
      },
      ...{
        label: string;
        value: number;
      }[]
    ];
  };
  NumberCounter?: {
    value: number;
    unit: string;
    label: string;
  };
  ComparisonTable?: {
    /**
     * @minItems 2
     * @maxItems 2
     */
    columns: [string, string];
    /**
     * @minItems 1
     */
    rows: [
      {
        label: string;
        /**
         * @minItems 2
         * @maxItems 2
         */
        values: [string, string];
      },
      ...{
        label: string;
        /**
         * @minItems 2
         * @maxItems 2
         */
        values: [string, string];
      }[]
    ];
  };
  Timeline?: {
    title: string;
    /**
     * @minItems 1
     */
    events: [
      {
        when: string;
        label: string;
      },
      ...{
        when: string;
        label: string;
      }[]
    ];
  };
  ProcessSteps?: {
    title: string;
    /**
     * @minItems 1
     */
    steps: [string, ...string[]];
  };
  DiagramBuild?: {
    title: string;
    /**
     * @minItems 1
     */
    nodes: [string, ...string[]];
  };
  MapJourney?: {
    title: string;
    /**
     * @minItems 1
     */
    stops: [string, ...string[]];
  };
  KeyTerm?: {
    term: string;
    definition: string;
  };
  KineticType?: {
    /**
     * @minItems 1
     */
    lines: [string, ...string[]];
  };
}
