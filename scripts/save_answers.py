"""Save DuckDB's answers to the 100 queries, so that the website can check them in the browser.

python scripts/save_answers.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "tests"))

from compare import connect, plain, questions  # noqa: E402


def answers() -> str:
    con = connect()
    saved = []
    for q in questions():
        rows = [[plain(value) for value in row] for row in con.execute(q.sql).fetchall()]
        if not q.ordered:
            rows.sort(key=lambda row: json.dumps(row, default=str))
        saved.append(
            {"group": q.group, "title": q.title, "sql": q.sql, "ordered": q.ordered, "rows": rows}
        )
    lines = [json.dumps(item, default=str, ensure_ascii=False) for item in saved]
    return "[\n" + ",\n".join(lines) + "\n]\n"


if __name__ == "__main__":
    (ROOT / "site" / "answers.json").write_text(answers(), encoding="utf-8")
