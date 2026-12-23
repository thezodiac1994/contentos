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
  RouteTrace?: {
    title?: string;
    places: {
      name: string;
      /**
       * @minItems 2
       * @maxItems 2
       */
      at: [number, number];
      side?: "left" | "right" | "top" | "bottom";
    }[];
    routes: {
      /**
       * @minItems 2
       */
      points: [[number, number], [number, number], ...[number, number][]];
      style?: "primary" | "ghost";
      /**
       * @minItems 2
       * @maxItems 2
       */
      draw?: [number, number];
    }[];
    /**
     * @minItems 1
     */
    camera: [
      {
        t: number;
        /**
         * @minItems 2
         * @maxItems 2
         */
        center: [number, number];
        span: number;
      },
      ...{
        t: number;
        /**
         * @minItems 2
         * @maxItems 2
         */
        center: [number, number];
        span: number;
      }[]
    ];
    highlight?: string[];
    stat?: {
      value: number;
      unit: string;
    };
  };
  AnnotatedIllustration?: {
    title?: string;
    /**
     * @minItems 2
     * @maxItems 2
     */
    view: [number, number];
    /**
     * @minItems 1
     */
    strokes: [
      {
        d: string;
        kind?: "line" | "thin" | "accent" | "fill" | "water";
        /**
         * @minItems 2
         * @maxItems 2
         */
        draw: [number, number];
        move?: {
          dy: number;
          /**
           * @minItems 2
           * @maxItems 2
           */
          window: [number, number];
        };
      },
      ...{
        d: string;
        kind?: "line" | "thin" | "accent" | "fill" | "water";
        /**
         * @minItems 2
         * @maxItems 2
         */
        draw: [number, number];
        move?: {
          dy: number;
          /**
           * @minItems 2
           * @maxItems 2
           */
          window: [number, number];
        };
      }[]
    ];
    callouts?: {
      text: string;
      /**
       * @minItems 2
       * @maxItems 2
       */
      anchor: [number, number];
      /**
       * @minItems 2
       * @maxItems 2
       */
      label: [number, number];
      at_t: number;
      move?: {
        dy: number;
        /**
         * @minItems 2
         * @maxItems 2
         */
        window: [number, number];
      };
    }[];
    readouts?: {
      label: string;
      unit: string;
      from: number;
      to: number;
      decimals?: number;
      /**
       * @minItems 2
       * @maxItems 2
       */
      window: [number, number];
    }[];
    /**
     * @minItems 1
     */
    camera?: [
      {
        t: number;
        /**
         * @minItems 2
         * @maxItems 2
         */
        center: [number, number];
        zoom: number;
      },
      ...{
        t: number;
        /**
         * @minItems 2
         * @maxItems 2
         */
        center: [number, number];
        zoom: number;
      }[]
    ];
  };
}
