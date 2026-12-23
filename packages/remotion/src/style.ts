import type {ShowBible} from "@contentos/contracts";

export type VisualStyle = "plain" | "blueprint" | "atlas";

/**
 * The bible has no style field yet. Until `visual_template.style` is added to the schema, a show
 * takes the look of whichever signature composition it weights most.
 */
export const styleOf = (bible: ShowBible): VisualStyle => {
  const template = bible.visual_template as ShowBible["visual_template"] & {style?: VisualStyle};
  if (template.style) return template.style;
  const blueprint = template.composition_weights.AnnotatedIllustration ?? 0;
  const atlas = template.composition_weights.RouteTrace ?? 0;
  if (blueprint === atlas) return "plain";
  return blueprint > atlas ? "blueprint" : "atlas";
};
