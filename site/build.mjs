// Builds the site into ../web. The first answer on the page is worked out here by the real engine,
// running in the same Python-for-browsers that visitors get. All 100 checks have to pass.

import { cp, mkdir, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { loadPyodide } from "pyodide";
import { startPython } from "./python.js";
import { render, schema } from "./render.js";

const here = dirname(fileURLToPath(import.meta.url));
const source = join(here, "..", "src");
const web = join(here, "..", "web");
const python = join(web, "python");
const EXAMPLES = [
  "Ten highest run scorers",
  "Top three batters in each season",
  "Best economy in the last five overs, for bowlers with at least 120 legal balls",
  "Longest run of wins for each team",
  "The largest win by runs in each season",
  "Runs per over in each phase, by season",
  "True, false and unknown",
];

await rm(web, { recursive: true, force: true });
await mkdir(python, { recursive: true });
const pyodide = join(here, "node_modules", "pyodide");
for (const name of ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]) {
  await cp(join(pyodide, name), join(python, name));
}
await cp(join(here, "..", "data"), join(web, "data"), { recursive: true });
await cp(join(here, "answers.json"), join(web, "data", "answers.json"));

// This repository's own package, as text.
const texts = { "demo.py": await readFile(join(here, "demo.py"), "utf8") };
for (const entry of await readdir(join(source, "minisql"), { withFileTypes: true })) {
  if (entry.isFile()) {
    const path = join(entry.parentPath, entry.name);
    texts[relative(source, path).replaceAll("\\", "/")] = await readFile(path, "utf8");
  }
}
await writeFile(join(python, "package.json"), JSON.stringify(texts));

const engine = await startPython(loadPyodide, { read: (path) => readFile(join(web, path), "utf8") });
const answers = JSON.parse(await readFile(join(here, "answers.json"), "utf8"));
for (const question of answers) {
  const { ok, why } = engine.check(question);
  if (!ok) throw new Error(`Different from DuckDB: ${question.title}. ${why ?? ""}`);
}

const first = answers.find((q) => q.title === EXAMPLES[0]);
const answer = engine.run(first.sql);
delete answer.seconds; // This computer's time says nothing about the visitor's.

const groups = [...new Set(answers.map((q) => q.group))];
const grid = groups.map((group) => {
  const cells = answers.flatMap((q, i) => {
    if (q.group !== group) return [];
    const title = q.title.replaceAll('"', "&quot;");
    return `<button type="button" data-check="${i}" title="${title}" aria-label="${i + 1}. ${title}">${i + 1}</button>`;
  });
  return `<div class="over"><h3>${group}</h3><div>${cells.join("")}</div></div>`;
});
const options = EXAMPLES.map((title) => {
  const i = answers.findIndex((q) => q.title === title);
  if (i < 0) throw new Error(`No query called ${title}`);
  return `<option value="${i}">${title}</option>`;
});
const slim = JSON.stringify(answers.map(({ title, sql }) => ({ title, sql })));

const page = (await readFile(join(here, "index.html"), "utf8"))
  .replace("<!--options-->", () => options.join(""))
  .replace("<!--sql-->", () => first.sql.replaceAll("&", "&amp;").replaceAll("<", "&lt;"))
  .replace("<!--result-->", () => render(answer))
  .replace("<!--schema-->", () => schema(engine.tables()))
  .replace("<!--grid-->", () => grid.join(""))
  .replace("<!--questions-->", () => slim.replaceAll("<", "\\u003c"));
await writeFile(join(web, "index.html"), page);

for (const name of ["style.css", "app.js", "render.js", "python.js", "worker.js", "favicon.svg"]) {
  await cp(join(here, name), join(web, name));
}
await mkdir(join(web, "fonts"));
for (const font of ["schibsted-grotesk", "spline-sans-mono"]) {
  const file = `${font}-latin-wght-normal.woff2`;
  await cp(join(here, "node_modules/@fontsource-variable", font, "files", file), join(web, "fonts", `${font}.woff2`));
}
console.log(`Built ${web}. All ${answers.length} answers match DuckDB.`);
