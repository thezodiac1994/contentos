import React from "react";
import {useCurrentFrame, useVideoConfig} from "remotion";
import {Headline, useTheme} from "./layout";
import {LEAD_IN_S} from "./timing";
import type {Scene} from "./types";

const MAX_WORDS = 3;
const MAX_CHARS = 16;

/** Groups word timings into short phrases that break at punctuation. */
export const chunkWords = (words: NonNullable<Scene["voice"]>["words"]) => {
  const chunks: (typeof words)[] = [];
  let current: typeof words = [];
  for (const word of words) {
    const length = current.reduce((n, w) => n + w.word.length + 1, 0) + word.word.length;
    if (current.length && (current.length === MAX_WORDS || length > MAX_CHARS)) {
      chunks.push(current);
      current = [];
    }
    current.push(word);
    if (/[.,?!]$/.test(word.word)) {
      chunks.push(current);
      current = [];
    }
  }
  if (current.length) chunks.push(current);
  return chunks;
};

export const ShortCaptionTrack: React.FC<{scene: Scene}> = ({scene}) => {
  const theme = useTheme();
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const t = frame / fps - LEAD_IN_S;
  const chunks = chunkWords(scene.voice?.words ?? []);
  const chunk = [...chunks].reverse().find((c) => c[0].start_s <= t) ?? chunks[0];
  if (!chunk) return null;
  return (
    <div style={{position: "absolute", left: theme.box.left, width: theme.box.width, top: "67%", textAlign: "center"}}>
      <Headline style={{display: "inline-block", background: theme.background, borderRadius: 24, padding: "14px 28px"}}>
        {chunk.map((w, i) => (
          <span key={i} style={{color: t >= w.start_s && t < w.end_s ? theme.accent : theme.text}}>
            {w.word}
            {i < chunk.length - 1 ? " " : ""}
          </span>
        ))}
      </Headline>
    </div>
  );
};
