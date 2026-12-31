// Turns an answer from Python into HTML. Used in the browser and in build.mjs.

const escape = (text) =>
  String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const number = (n) => n.toLocaleString("en-IN");
const rowsText = (n) => `${number(n)} row${n === 1 ? "" : "s"}`;

function table({ columns, types, rows, count }) {
  const right = types.map((type) => type === "BIGINT" || type === "DOUBLE");
  const head = columns.map((c, i) => `<th scope="col"${right[i] ? ' class="n"' : ""}>${escape(c)}</th>`);
  const body = rows.map((row) => {
    const cells = row.map((v, i) => {
      const value = v === null ? "<i>NULL</i>" : escape(v);
      return `<td${right[i] ? ' class="n"' : ""} data-name="${escape(columns[i])}"><span>${value}</span></td>`;
    });
    return `<tr>${cells.join("")}</tr>`;
  });
  // Many columns do not fit side by side, so each row becomes a small list instead.
  const shape = columns.length > 7 ? "tall" : columns.length > 3 ? "tall-on-phones" : "";
  const none = rows.length ? "" : '<p class="none">No rows match.</p>';
  const more = count > rows.length ? `<p class="none">The first ${rows.length} are shown here.</p>` : "";
  return `<table class="${shape}"><thead><tr>${head.join("")}</tr></thead><tbody>${body.join("")}</tbody></table>${none}${more}`;
}

function step(s, most) {
  const width = s.rows ? Math.max((100 * s.rows) / most, 0.6) : 0;
  const again = s.again ? '<span class="aside">already worked out</span>' : "";
  const note = s.note ? `<span class="aside">${escape(s.note)}</span>` : "";
  const inside = s.steps.length ? `<ul>${s.steps.map((x) => step(x, most)).join("")}</ul>` : "";
  return `<li><div class="step">${note}<p><b>${escape(s.title)}</b> <code>${escape(s.detail)}</code>${again}</p>
<p class="rows"><i style="--w:${width.toFixed(2)}%"></i><span>${rowsText(s.rows)}</span></p></div>${inside}</li>`;
}

const largest = (s) => Math.max(s.rows, ...s.steps.map(largest));

export function render(answer) {
  if (answer.error) {
    return `<div class="problem"><h3>The query did not run</h3><pre>${escape(answer.error)}</pre></div>`;
  }
  const time = answer.seconds === undefined ? "" : ` in ${answer.seconds.toFixed(2)} seconds`;
  return `<div class="answer"><h3>${rowsText(answer.count)}${time}</h3>${table(answer)}</div>
<div class="plan"><h3>How it ran</h3><p>Read this from the bottom up. Each bar is the number of rows a step passed on.</p>
<ul>${step(answer.plan, largest(answer.plan) || 1)}</ul></div>`;
}

export function schema(tables) {
  const words = { BIGINT: "whole number", DOUBLE: "decimal", VARCHAR: "text", DATE: "date", BOOLEAN: "true or false" };
  return tables
    .map(({ name, rows, columns }) => {
      const list = columns.map(([c, type]) => `<li><code>${c}</code> ${words[type]}</li>`).join("");
      return `<div><h4>${name}</h4><p>${rowsText(rows)}</p><ul>${list}</ul></div>`;
    })
    .join("");
}
