// Loads Python, the engine and the CSV files. Runs in a browser worker and in build.mjs.

export async function startPython(loadPyodide, { indexURL, read }) {
  const names = ["matches", "deliveries", "players"];
  const [python, sources, ...tables] = await Promise.all([
    loadPyodide(indexURL ? { indexURL } : {}),
    read("python/package.json"),
    ...names.map((name) => read(`data/${name}.csv`)),
  ]);
  python.FS.mkdirTree("/data");
  names.forEach((name, i) => python.FS.writeFile(`/data/${name}.csv`, tables[i]));
  const site = python.runPython("import site; site.getsitepackages()[0]");
  for (const [path, text] of Object.entries(JSON.parse(sources))) {
    const full = `${site}/${path}`;
    python.FS.mkdirTree(full.slice(0, full.lastIndexOf("/")));
    python.FS.writeFile(full, text);
  }
  python.runPython("import importlib; importlib.invalidate_caches()");
  const demo = python.pyimport("demo");
  return {
    run: (sql) => JSON.parse(demo.run(sql)),
    check: (question) => JSON.parse(demo.check(JSON.stringify(question))),
    tables: () => JSON.parse(demo.tables()),
  };
}
