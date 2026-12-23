/* Generated from schemas/show_bible.schema.json. Run pnpm contracts:generate. */

export interface ShowBible {
  schema_version: 1;
  show: {
    id: string;
    name: string;
    description: string;
    is_placeholder: boolean;
  };
  voice_id: string;
  target_wpm: number;
  palette: {
    background: string;
    surface: string;
    text: string;
    muted: string;
    accent: string;
    accent_alt: string;
  };
  typography: {
    headline_family: string;
    body_family: string;
    headline_min_px: number;
    body_min_px: number;
  };
  motifs: {
    intro: string;
    transition: string;
    outro: string;
  };
  persona: {
    point_of_view: string;
    banned_phrases: string[];
  };
  music_stems: {
    id: string;
    title: string;
    role: "bed" | "sting";
  }[];
  visual_template: {
    /**
     * The show's look. Without it the renderer infers one from composition_weights.
     */
    style?: "plain" | "blueprint" | "atlas";
    composition_weights: {
      [k: string]: number;
    };
    safe_margin_pct: number;
    max_words_on_screen: number;
  };
  rsi_bounds: {
    target_wpm: {
      min: number;
      max: number;
    };
    cut_interval_s: {
      min: number;
      max: number;
    };
  };
}
