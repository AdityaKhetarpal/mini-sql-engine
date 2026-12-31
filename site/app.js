import { render } from "./render.js";

const TIME_LIMIT = 30_000;
const $ = (selector) => document.querySelector(selector);
const questions = JSON.parse($("#questions").textContent);
const editor = $("#sql");
const status = $("#status");
const runButton = $("#run");
const picker = $("#example");
const output = $("#result");
const checkButton = $("#check-all");
const checkStatus = $("#check-status");
const cells = [...document.querySelectorAll("[data-check]")];

// --- Python, in a worker so the page never freezes ---------------------------------------------

let worker, ready;
let lastId = 0;
const waiting = new Map();

function wake() {
  if (worker) return ready;
  worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
  ready = new Promise((resolve, reject) => {
    worker.onmessage = ({ data }) => {
      if (data.ready) return resolve();
      const job = waiting.get(data.id);
      waiting.delete(data.id);
      if (data.failed) (job ?? { reject }).reject(new Error(data.failed));
      else job?.resolve(data.answer);
    };
    worker.onerror = (event) => reject(new Error(event.message || "Python could not start"));
  });
  ready.catch(sleep);
  return ready;
}

function sleep() {
  worker?.terminate();
  worker = undefined;
  for (const job of waiting.values()) job.reject(new Error("stopped"));
  waiting.clear();
}

async function ask(job, value) {
  await wake();
  const id = ++lastId;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error("slow"));
      sleep(); // The only way to stop a query that never ends.
    }, TIME_LIMIT);
    const done = (finish) => (result) => {
      clearTimeout(timer);
      finish(result);
    };
    waiting.set(id, { resolve: done(resolve), reject: done(reject) });
    worker.postMessage({ id, job, value });
  });
}

function explain(error) {
  if (error.message === "slow") return "That ran for 30 seconds, so it was stopped. Try a smaller query.";
  if (error.message === "stopped") return "Stopped.";
  console.error(error);
  return "Python could not load. Check your connection and try again.";
}

// Start loading as soon as someone shows interest, so the button feels quick.
for (const type of ["pointerdown", "focusin", "keydown"]) {
  $("main").addEventListener(type, () => wake().catch(() => {}), { once: true });
}

// --- Running a query ----------------------------------------------------------------------------

let busy = false;

async function run() {
  if (busy) return;
  busy = true;
  runButton.disabled = true;
  status.textContent = "Starting Python in your browser. The first time takes a few seconds.";
  try {
    await wake();
    status.textContent = "Running…";
    const answer = await ask("run", editor.value);
    output.innerHTML = render(answer);
    status.textContent = "";
    if (answer.error && answer.pos !== null) {
      editor.focus();
      editor.setSelectionRange(answer.pos, answer.pos);
    }
    const top = output.getBoundingClientRect().top;
    if (top < 0 || top > innerHeight * 0.7) output.scrollIntoView({ block: "nearest" });
  } catch (error) {
    status.textContent = explain(error);
  } finally {
    busy = false;
    runButton.disabled = false;
  }
}

function fit() {
  editor.rows = Math.min(Math.max(editor.value.split("\n").length + 1, 6), 24);
}

function load(index) {
  editor.value = questions[index].sql;
  picker.value = String(index);
  if (picker.selectedIndex < 0) picker.value = "";
  fit();
  return run();
}

$("#query").addEventListener("submit", (event) => {
  event.preventDefault();
  run();
});
editor.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    run();
  }
});
editor.addEventListener("input", () => {
  fit();
  picker.value = ""; // It is the visitor's own query now.
});
picker.addEventListener("change", () => picker.value && load(Number(picker.value)));

// --- The 100 checks -----------------------------------------------------------------------------

let answers;

checkButton.addEventListener("click", async () => {
  checkButton.disabled = true;
  for (const cell of cells) cell.className = "";
  checkStatus.textContent = "Starting Python in your browser. The first time takes a few seconds.";
  let same = 0;
  let seconds = 0;
  try {
    answers ??= await fetch("/data/answers.json").then((r) => {
      if (!r.ok) throw new Error(`answers.json: ${r.status}`);
      return r.json();
    });
    for (const [i, question] of answers.entries()) {
      const result = await ask("check", question);
      cells[i].className = result.ok ? "same" : "different";
      same += result.ok;
      seconds += result.seconds ?? 0;
      checkStatus.textContent = `${same} of ${i + 1} match so far.`;
    }
    checkStatus.textContent = `${same} of ${answers.length} match DuckDB. That took ${seconds.toFixed(1)} seconds in your browser.`;
  } catch (error) {
    checkStatus.textContent = explain(error);
  } finally {
    checkButton.disabled = false;
  }
});

$("#grid").addEventListener("click", (event) => {
  const cell = event.target.closest("[data-check]");
  if (!cell) return;
  $("#try").scrollIntoView();
  load(Number(cell.dataset.check));
});

picker.selectedIndex = 1;
fit();
