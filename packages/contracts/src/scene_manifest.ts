/* Generated from schemas/scene_manifest.schema.json. Run pnpm contracts:generate. */

export interface SceneManifest {
  schema_version: 1;
  video_id: string;
  revision: number;
  kind: "long_form" | "derivative_short" | "trending_short";
  show_id: string;
  show_bible_version: number;
  fps: 30 | 60;
  width: number;
  height: number;
  /**
   * @minItems 1
   */
  scenes: [
    {
      scene_no: number;
      composition_id:
        | "ColdOpen"
        | "ChapterCard"
        | "QuoteReveal"
        | "Outro"
        | "AnimatedChart"
        | "NumberCounter"
        | "ComparisonTable"
        | "RankingLadder"
        | "MapJourney"
        | "Timeline"
        | "RouteTrace"
        | "DiagramBuild"
        | "ProcessSteps"
        | "AnnotatedIllustration"
        | "SplitCompare"
        | "KineticType"
        | "KeyTerm"
        | "CitationStrip"
        | "ShortHook"
        | "ShortCaptionTrack"
        | "ShortPayoff"
        | "ThumbnailA"
        | "ThumbnailB"
        | "ThumbnailC";
      start_s: number;
      end_s: number;
      narration: string;
      props: {
        [k: string]: unknown;
      };
      citations?: {
        title: string;
        url: string;
      }[];
      is_midroll_marker?: boolean;
      is_sponsor_slot?: boolean;
      voice?: {
        audio_path: string;
        duration_s: number;
        words: {
          word: string;
          start_s: number;
          end_s: number;
        }[];
      } | null;
      /**
       * Sound-effect cues for this scene, timed from the scene's start.
       */
      sfx?: {
        name: "chime" | "whoosh";
        at_s: number;
      }[];
    },
    ...{
      scene_no: number;
      composition_id:
        | "ColdOpen"
        | "ChapterCard"
        | "QuoteReveal"
        | "Outro"
        | "AnimatedChart"
        | "NumberCounter"
        | "ComparisonTable"
        | "RankingLadder"
        | "MapJourney"
        | "Timeline"
        | "RouteTrace"
        | "DiagramBuild"
        | "ProcessSteps"
        | "AnnotatedIllustration"
        | "SplitCompare"
        | "KineticType"
        | "KeyTerm"
        | "CitationStrip"
        | "ShortHook"
        | "ShortCaptionTrack"
        | "ShortPayoff"
        | "ThumbnailA"
        | "ThumbnailB"
        | "ThumbnailC";
      start_s: number;
      end_s: number;
      narration: string;
      props: {
        [k: string]: unknown;
      };
      citations?: {
        title: string;
        url: string;
      }[];
      is_midroll_marker?: boolean;
      is_sponsor_slot?: boolean;
      voice?: {
        audio_path: string;
        duration_s: number;
        words: {
          word: string;
          start_s: number;
          end_s: number;
        }[];
      } | null;
      /**
       * Sound-effect cues for this scene, timed from the scene's start.
       */
      sfx?: {
        name: "chime" | "whoosh";
        at_s: number;
      }[];
    }[]
  ];
}
