import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(new URL("../package.json", import.meta.url));
const { compile } = require("json-schema-to-typescript");
const root = new URL("..", import.meta.url);
const names = readdirSync(new URL("schemas/", root)).filter((f) => f.endsWith(".schema.json")).sort();
const index = [];
for (const file of names) {
  const schema = JSON.parse(readFileSync(new URL(`schemas/${file}`, root), "utf8"));
  const name = file.replace(".schema.json", "");
  const ts = await compile(schema, schema.title, {
    bannerComment: `/* Generated from schemas/${file}. Run pnpm contracts:generate. */`,
  });
  writeFileSync(new URL(`src/${name}.ts`, root), ts);
  index.push(`export type { ${schema.title} } from "./${name}";`);
}
writeFileSync(new URL("src/index.ts", root), index.join("\n") + "\n");
