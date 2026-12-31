"""The `minisql` command."""

from __future__ import annotations

import argparse
import csv
import sys
import time
from collections.abc import Sequence
from typing import Any

from . import __version__
from .engine import Database, Result
from .errors import SqlError
from .values import NUMBERS, to_text

SHOWN = 40  # rows printed as a table, unless --all is given


def text(value: Any, kind: str) -> str:
    if value is None:
        return "NULL"
    if kind == "DOUBLE":
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return to_text(value)


def draw(result: Result, limit: int | None) -> str:
    rows = result.rows if limit is None else result.rows[:limit]
    cells = [[text(v, k) for v, k in zip(row, result.types, strict=True)] for row in rows]
    columns = zip(result.columns, *cells, strict=True)
    widths = [max(map(len, column)) for column in columns]
    right = [kind in NUMBERS for kind in result.types]

    def line(values: Sequence[str]) -> str:
        parts = [
            v.rjust(w) if r else v.ljust(w) for v, w, r in zip(values, widths, right, strict=True)
        ]
        return "  ".join(parts).rstrip()

    lines = [line(result.columns), "  ".join("-" * w for w in widths), *map(line, cells)]
    count = len(result.rows)
    left_out = f", showing {len(rows)}. Add --all to see every row" if len(rows) < count else ""
    lines.append(f"({count:,} row{'' if count == 1 else 's'}{left_out})")
    return "\n".join(lines)


def run(db: Database, sql: str, args: argparse.Namespace) -> bool:
    started = time.perf_counter()
    try:
        result = db.query(sql)
    except SqlError as error:
        print(error.pretty(sql), file=sys.stderr)
        return False
    except RecursionError:
        print("This query is nested too deeply", file=sys.stderr)
        return False
    seconds = time.perf_counter() - started
    if args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(result.columns)
        writer.writerows(["" if v is None else to_text(v) for v in row] for row in result.rows)
    else:
        print(draw(result, None if args.all else SHOWN))
    if args.explain:
        print(f"\n{result.explain()}\n\n{seconds:.2f} seconds", file=sys.stderr)
    return True


def shell(db: Database, args: argparse.Namespace) -> None:
    print(f"minisql {__version__}. Tables: {', '.join(db.table_names()) or 'none here'}.")
    print("End a query with ; and press Enter. Type .quit to leave.")
    lines: list[str] = []
    while True:
        try:
            line = input("...> " if lines else "sql> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not lines and line.strip() in (".quit", ".exit"):
            return
        lines.append(line)
        if line.rstrip().endswith(";"):
            run(db, "\n".join(lines), args)
            lines = []
        elif not "".join(lines).strip():
            lines = []


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="minisql", description="Run SQL over CSV files.")
    parser.add_argument("sql", nargs="?", help="the query. Leave it out to type queries one by one")
    parser.add_argument("-d", "--data", default=".", help="the folder with the CSV files")
    parser.add_argument("-f", "--file", help="read the query from this file")
    parser.add_argument("--explain", action="store_true", help="also show the steps that ran")
    parser.add_argument("--csv", action="store_true", help="print the answer as CSV")
    parser.add_argument("--all", action="store_true", help="print every row")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    if args.sql and args.file:
        parser.error("give a query or --file, not both")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    db = Database(args.data)
    sql = args.sql
    if args.file:
        try:
            with open(args.file, encoding="utf-8") as file:
                sql = file.read()
        except OSError as error:
            parser.error(str(error))
    if sql is None:
        shell(db, args)
        return 0
    return 0 if run(db, sql, args) else 1
