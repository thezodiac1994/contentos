import {SCENES} from "./scenes";
import type {SupportedId, VideoProps} from "./types";

const strings = (value: unknown): string[] => {
  if (typeof value === "string" || typeof value === "number") return [String(value)];
  if (value && typeof value === "object") return Object.values(value).flatMap(strings);
  return [];
};

/** Geometry such as SVG paths and coordinates is data, not text, so these two list what is drawn as words. */
const visible = (id: string, props: Record<string, any>): unknown => {
  if (id === "RouteTrace") return [props.title, props.places?.map((p: any) => p.name), props.stat && [props.stat.value, props.stat.unit]];
  if (id === "AnnotatedIllustration") {
    return [props.title, props.callouts?.map((c: any) => c.text), props.readouts?.map((r: any) => [r.label, r.to, r.unit])];
  }
  return props;
};

export const wordsOnScreen = (id: string, props: Record<string, unknown>): number =>
  strings(visible(id, props)).join(" ").split(/\s+/).filter(Boolean).length;

/** Fails the render early on a scene the library cannot draw or that breaks the TV word limit. */
export const validate = ({bible, manifest}: VideoProps): void => {
  const limit = bible.visual_template.max_words_on_screen;
  for (const scene of manifest.scenes) {
    if (!(scene.composition_id in SCENES)) {
      throw new Error(`scene ${scene.scene_no}: composition ${scene.composition_id as SupportedId} is not implemented`);
    }
    const words = wordsOnScreen(scene.composition_id, scene.props);
    if (words > limit) {
      throw new Error(`scene ${scene.scene_no}: ${words} words on screen, the show allows ${limit}`);
    }
  }
};
