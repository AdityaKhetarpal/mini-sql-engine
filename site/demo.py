"""What the website asks Python to do. Runs in the visitor's browser."""

import json
import math
import re
import time

from minisql import Database, SqlError
from minisql.engine import count
from minisql.plan import Node, Shared
from minisql.values import to_text

db = Database("/data")
SHOWN = 50


def cell(value, kind):
    if value is None:
        return None
    if kind == "DOUBLE":
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return to_text(value)


def steps(node: Node, seen: set) -> dict:
    """The plan as nested boxes: what the step does, the details, and the rows it gave."""
    text = node.describe()
    words = re.match(r"(?:[A-Z]+ )*[A-Z]+(?= |:|$)", text)
    title = words.group() if words else text
    step = {"title": title, "detail": text[len(title) :].lstrip(": "), "rows": node.rows_out}
    if id(node) in seen:
        return {**step, "again": True, "steps": []}
    if isinstance(node, Shared):
        seen.add(id(node))
    inside = [steps(child, seen) for child in node.children]
    for expr in node.expressions():
        for part in expr.walk():
            if part.op == "subquery" and id(part.data) not in seen:
                seen.add(id(part.data))
                times = count(len(part.data.answers), "time")
                inside.append({**steps(part.data.plan, seen), "note": f"Subquery, ran {times}"})
    return {**step, "steps": inside}


def run(sql: str) -> str:
    started = time.perf_counter()
    try:
        result = db.query(sql)
    except SqlError as error:
        return json.dumps({"error": error.pretty(sql), "pos": error.pos})
    except RecursionError:
        return json.dumps({"error": "This query is nested too deeply.", "pos": None})
    seconds = time.perf_counter() - started
    rows = [
        [cell(v, kind) for v, kind in zip(row, result.types, strict=True)]
        for row in result.rows[:SHOWN]
    ]
    return json.dumps(
        {
            "columns": result.columns,
            "types": result.types,
            "rows": rows,
            "count": len(result.rows),
            "seconds": seconds,
            "plan": steps(result.plan, set()),
        }
    )


def same(a, b) -> bool:
    numbers = (int, float)
    if isinstance(a, numbers) and isinstance(b, numbers) and not isinstance(a, bool):
        return not isinstance(b, bool) and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return type(a) is type(b) and a == b


def check(question_json: str) -> str:
    """Run one of the 100 queries, and compare every value with the answer DuckDB gave."""
    question = json.loads(question_json)
    started = time.perf_counter()
    try:
        # Through JSON and back, so that dates look the way they do in the saved answers.
        rows = json.loads(json.dumps(db.query(question["sql"]).rows, default=str))
    except SqlError as error:
        return json.dumps({"ok": False, "why": error.message})
    wanted = question["rows"]
    if not question["ordered"]:
        rows, wanted = sorted(rows, key=order), sorted(wanted, key=order)
    ok = len(rows) == len(wanted) and all(
        len(a) == len(b) and all(map(same, a, b)) for a, b in zip(rows, wanted, strict=True)
    )
    return json.dumps({"ok": ok, "rows": len(rows), "seconds": time.perf_counter() - started})


def order(row):
    key = []
    for value in row:
        if isinstance(value, (int, float)):
            key.append((0, round(float(value), 6), ""))
        else:
            key.append((2, 0.0, "") if value is None else (1, 0.0, value))
    return key


def tables() -> str:
    return json.dumps(
        [
            {
                "name": name,
                "rows": db.table(name).count,
                "columns": list(zip(db.table(name).names, db.table(name).types, strict=True)),
            }
            for name in ("matches", "deliveries", "players")
        ]
    )
