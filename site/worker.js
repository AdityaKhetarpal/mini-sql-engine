import { startPython } from "./python.js";

const root = new URL("./", import.meta.url);
const starting = (async () => {
  const { loadPyodide } = await import(new URL("python/pyodide.mjs", root));
  return startPython(loadPyodide, {
    indexURL: new URL("python/", root).href,
    async read(path) {
      const response = await fetch(new URL(path, root));
      if (!response.ok) throw new Error(`${path}: ${response.status}`);
      return response.text();
    },
  });
})();
starting.then(
  () => postMessage({ ready: true }),
  (error) => postMessage({ failed: String(error) }),
);

onmessage = async ({ data: { id, job, value } }) => {
  try {
    const python = await starting;
    postMessage({ id, answer: python[job](value) });
  } catch (error) {
    postMessage({ id, failed: String(error) });
  }
};
