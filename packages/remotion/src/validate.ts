import {SCENES} from "./scenes";
import type {SupportedId, VideoProps} from "./types";

const strings = (value: unknown): string[] => {
  if (typeof value === "string" || typeof value === "number") return [String(value)];
  if (value && typeof value === "object") return Object.values(value).flatMap(strings);
  return [];
};

export const wordsOnScreen = (props: unknown): number =>
  strings(props).join(" ").split(/\s+/).filter(Boolean).length;

/** Fails the render early on a scene the library cannot draw or that breaks the TV word limit. */
export const validate = ({bible, manifest}: VideoProps): void => {
  const limit = bible.visual_template.max_words_on_screen;
  for (const scene of manifest.scenes) {
    if (!(scene.composition_id in SCENES)) {
      throw new Error(`scene ${scene.scene_no}: composition ${scene.composition_id as SupportedId} is not implemented`);
    }
    const words = wordsOnScreen(scene.props);
    if (words > limit) {
      throw new Error(`scene ${scene.scene_no}: ${words} words on screen, the show allows ${limit}`);
    }
  }
};
