// Opens the built site in a real browser: runs queries, and looks for parts that overflow.
// Usage: node check.mjs [address]. Without an address it serves ../web itself.

import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { extname, join } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = createRequire(import.meta.url)("playwright");
const web = fileURLToPath(new URL("../web", import.meta.url));
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".wasm": "application/wasm", ".json": "application/json", ".csv": "text/csv", ".woff2": "font/woff2" };
const server = createServer(async (request, response) => {
  const asked = new URL(request.url, "http://x").pathname;
  const path = asked === "/" ? "/index.html" : asked;
  try {
    const body = await readFile(join(web, path));
    response.writeHead(200, { "content-type": TYPES[extname(path)] ?? "application/octet-stream" });
    response.end(body);
  } catch {
    response.writeHead(404).end();
  }
});
let address = process.argv[2];
if (!address) {
  await new Promise((resolve) => server.listen(0, resolve));
  address = `http://localhost:${server.address().port}/`;
}
const shots = process.env.SHOTS;
const problems = [];
const expect = (ok, words) => {
  console.log(`${ok ? "ok  " : "FAIL"} ${words}`);
  if (!ok) problems.push(words);
};

const browser = await chromium.launch();
async function open(width) {
  const page = await browser.newPage({ viewport: { width, height: 844 }, deviceScaleFactor: width < 700 ? 2 : 1 });
  page.on("pageerror", (error) => expect(false, `page error: ${error.message}`));
  await page.goto(address);
  return page;
}
async function ask(page, sql) {
  await page.fill("#sql", sql);
  await page.evaluate(() => (document.querySelector("#result").innerHTML = ""));
  await page.click("#run");
  await page.waitForSelector("#result h3", { timeout: 30_000 });
  return page.innerText("#result");
}
const EXPLAINED = `SELECT m.day, m.winner, m.city, m.win_by_runs AS margin, (SELECT count(*) FROM players p
WHERE p.match_id = m.match_id) AS squad FROM matches m JOIN deliveries d USING (match_id) WHERE m.season = 2026 LIMIT 12`;

await Promise.all(
  [320, 390, 600, 768, 1024, 1440].map(async (width) => {
    const page = await open(width);
    const look = async (name) => {
      const over = await page.evaluate(() =>
        [...document.querySelectorAll("body, main *")]
          .filter((e) => e.scrollWidth > e.clientWidth + 1 && !["inline", "contents"].includes(getComputedStyle(e).display))
          .map((e) => `${e.tagName}.${e.className}#${e.id}`),
      );
      expect(!over.length, `${width} px, ${name}: nothing overflows ${over}`);
      if (shots) await page.screenshot({ path: `${shots}/${width}-${name}.png`, fullPage: true });
    };
    await page.click("summary");
    await look("start");
    await ask(page, EXPLAINED);
    await look("joined");
    await ask(page, "SELECT * FROM matches LIMIT 3");
    await look("wide");
    await ask(page, "SELECT batter, bater FROM deliveries");
    await look("mistake");
    await page.close();
  }),
);

const page = await open(1280);
const began = Date.now();
let text = await ask(page, "SELECT count(*) AS balls FROM deliveries");
console.log(`     first query took ${Date.now() - began} ms`);
expect(text.includes("51915"), "the whole table is counted");
text = await ask(page, "SELECT bater FROM deliveries");
expect(text.includes("Did you mean batter?"), "a spelling mistake is explained");
text = await ask(page, "SELECT '<img src=x onerror=alert(1)>' AS \"<b>x\"");
expect(!(await page.$("#result img, #result th b")), "HTML in a query is shown as text");
await page.selectOption("#example", { label: "Top three batters in each season" });
await page.waitForFunction(() => document.querySelector("#result").innerText.includes("9 rows"), null, { timeout: 20_000 });
expect(true, "choosing a question runs it");
await page.click("#check-all");
await page.waitForFunction(() => /match DuckDB|could not|stopped/.test(document.querySelector("#check-status").textContent), null, { timeout: 90_000 });
text = await page.innerText("#check-status");
expect(text.startsWith("100 of 100 match DuckDB"), text);
if (shots) await page.locator("section:has(#checks)").screenshot({ path: `${shots}/checks.png` });
await page.click("[data-check='39']");
await page.waitForFunction(() => document.querySelector("#sql").value.includes("RIGHT JOIN"));
expect((await page.inputValue("#example")) === "", "a number opens its query");

await browser.close();
server.close();
if (problems.length) {
  console.error(`${problems.length} problems`);
  process.exit(1);
}
