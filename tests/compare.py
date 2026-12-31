"""Run the same query in this engine and in DuckDB, and compare the answers."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from minisql import Database

DATA = Path(__file__).parent.parent / "data"
QUERIES = Path(__file__).parent / "queries"


@dataclass(frozen=True)
class Question:
    group: str
    title: str
    sql: str

    @property
    def ordered(self) -> bool:
        """Does the query itself fix the order? Look for ORDER BY outside every bracket."""
        text = re.sub(r"'[^']*'", "''", self.sql)
        while "(" in text:
            text = re.sub(r"\([^()]*\)", " ", text)
        return "ORDER BY" in text


def questions() -> Iterator[Question]:
    for path in sorted(QUERIES.glob("*.sql")):
        group = path.stem[3:].replace("_", " ").capitalize()
        for part in re.split(r"^-- ", path.read_text(encoding="utf-8"), flags=re.M)[1:]:
            title, sql = part.split("\n", 1)
            yield Question(group, title.strip(), sql.strip().rstrip(";"))


def connect(folder: Path = DATA) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for path in sorted(folder.glob("*.csv")):
        con.execute(
            f"CREATE TABLE {path.stem} AS FROM read_csv('{path.as_posix()}', sample_size = -1)"
        )
    return con


def plain(value: Any) -> Any:
    """DuckDB's DECIMAL and TIMESTAMP, which this engine does not have, as float and date."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        assert value.time() == datetime.min.time()
        return value.date()
    return value


def sort_key(row: tuple[Any, ...]) -> list[Any]:
    """Any fixed order will do. Numbers are rounded so that tiny differences do not move a row."""
    key: list[Any] = []
    for value in row:
        if isinstance(value, int | float):
            key.append((0, round(float(value), 6), ""))
        else:
            key.append((2, 0.0, "") if value is None else (1, 0.0, str(value)))
    return key


def same_value(a: Any, b: Any) -> bool:
    if a is None or b is None or isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    assert isinstance(a, str | date) and type(a) is type(b), (a, b)
    return a == b


def difference(db: Database, con: duckdb.DuckDBPyConnection, sql: str, ordered: bool) -> str | None:
    """What is different between the two answers, or None if they are the same."""
    mine = db.query(sql).rows
    theirs = [tuple(map(plain, row)) for row in con.execute(sql).fetchall()]
    if len(mine) != len(theirs):
        return f"{len(mine)} rows here, {len(theirs)} in DuckDB"
    if not ordered:
        mine, theirs = sorted(mine, key=sort_key), sorted(theirs, key=sort_key)
    for i, (a, b) in enumerate(zip(mine, theirs, strict=True)):
        if len(a) != len(b) or not all(map(same_value, a, b)):
            return f"row {i + 1} is {a} here, {b} in DuckDB"
    return None
