"""The front door: give it a folder of CSV files, and ask it questions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .binder import Binder, Output
from .errors import SqlError, suggest
from .expressions import Row, Subplan
from .optimizer import keep_columns
from .parser import parse
from .plan import Node, Shared
from .table import Table, open_csv


@dataclass(frozen=True, slots=True)
class Result:
    columns: list[str]
    types: list[str]
    rows: list[Row]
    plan: Node

    def explain(self) -> str:
        """The steps that ran, with the number of rows that came out of each one."""
        return "\n".join(plan_lines(self.plan))


class Database:
    """Tables are the CSV files in a folder. `runs.csv` is the table `runs`."""

    def __init__(self, folder: str | Path = ".", tables: Mapping[str, Table] | None = None) -> None:
        self.folder = Path(folder)
        self.tables = {name.lower(): table for name, table in (tables or {}).items()}

    def table_names(self) -> list[str]:
        files = {path.stem for path in self.folder.glob("*.csv")}
        return sorted(files | {table.name for table in self.tables.values()})

    def table(self, name: str, pos: int | None = None) -> Table:
        """Find a table by name, or by path if the name ends in .csv."""
        key = name.lower()
        if key not in self.tables:
            if key.endswith(".csv"):
                path = self.folder / name
            else:
                files = {path.stem.lower(): path for path in self.folder.glob("*.csv")}
                if key not in files:
                    known = suggest(name, self.table_names())
                    raise SqlError(f"No table {name}: there is no {name}.csv.{known}", pos)
                path = files[key]
            self.tables[key] = open_csv(path)
        return self.tables[key]

    def plan(self, sql: str) -> Output:
        """Read and check a query without running it."""
        output = Binder(self.table).query(parse(sql), {})
        output.plan = keep_columns(output.plan, len(output.names))
        return output

    def query(self, sql: str) -> Result:
        output = self.plan(sql)
        return Result(output.names, output.types, list(output.plan.run()), output.plan)


def count(number: int, word: str) -> str:
    return f"{number:,} {word}{'' if number == 1 else 's'}"


def plan_lines(node: Node, depth: int = 0, seen: set[int] | None = None) -> list[str]:
    seen = set() if seen is None else seen
    lines = [f"{'  ' * depth}{node.describe()}  [{count(node.rows_out, 'row')}]"]
    if id(node) in seen:
        return [f"{lines[0]} (already worked out above)"]
    if isinstance(node, Shared):
        seen.add(id(node))
    for child in node.children:
        lines += plan_lines(child, depth + 1, seen)
    for expr in node.expressions():
        for part in expr.walk():
            if part.op == "subquery" and id(part.data) not in seen:
                subplan: Subplan = part.data
                seen.add(id(subplan))
                times = len(subplan.answers)
                lines.append(f"{'  ' * (depth + 1)}SUBQUERY, ran {count(times, 'time')}")
                lines += plan_lines(subplan.plan, depth + 2, seen)
    return lines
