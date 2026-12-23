// Renders one still per composition and aspect: node scripts/golden.mjs <out-dir>
// A fixture key "Name@show" renders composition Name with that sample show's bible.
import {bundle} from "@remotion/bundler";
import {renderStill, selectComposition} from "@remotion/renderer";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const out = path.resolve(process.argv[2] ?? "golden-out");
const read = async (p) => JSON.parse(await readFile(path.join(root, p), "utf8"));
const bibleFor = (show) =>
  read(show ? `../../workers/contentos/media/samples/${show}/show_bible.json` : "../../shows/placeholder-show/show_bible.json");
const fixtures = await read("../../tests/media-golden/compositions.json");

const serveUrl = await bundle({entryPoint: path.join(root, "src/index.ts")});

for (const [name, props] of Object.entries(fixtures)) {
  const [composition_id, show] = name.split("@");
  const bible = await bibleFor(show);
  for (const [aspect, id, width, height] of [["16x9", "LongForm", 1920, 1080], ["9x16", "Short", 1080, 1920]]) {
    const scene = {
      scene_no: 1, composition_id, start_s: 0, end_s: 6, narration: "", props,
      voice: {audio_path: "none.wav", duration_s: 5.45, words: [{word: "Caption", start_s: 0, end_s: 5}]},
    };
    const inputProps = {
      bible,
      manifest: {
        schema_version: 1, video_id: "00000000-0000-0000-0000-000000000000", revision: 0,
        kind: id === "Short" ? "derivative_short" : "long_form", show_id: bible.show.id, show_bible_version: 1,
        fps: 30, width, height, scenes: [scene],
      },
    };
    const composition = await selectComposition({serveUrl, id, inputProps});
    if (composition.durationInFrames !== 180) throw new Error(`duration ${composition.durationInFrames}, expected 180`);
    await renderStill({
      serveUrl, composition, inputProps, frame: 150, scale: 0.2,
      output: path.join(out, `${name.replace("@", "-")}-${aspect}.png`), logLevel: "error",
    });
  }
}
