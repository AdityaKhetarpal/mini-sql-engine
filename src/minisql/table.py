"""CSV files as tables. A column is read as text, and turned into its type when first used."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .errors import SqlError
from .values import (
    BIGINT,
    BOOLEAN,
    CONVERTERS,
    DATE,
    DAY,
    DECIMAL,
    DOUBLE,
    VARCHAR,
    WHOLE,
)


def _is_day(text: str) -> bool:
    if not DAY.fullmatch(text):
        return False
    try:
        CONVERTERS[DATE](text)
    except ValueError:
        return False
    return True


TESTS = (
    (BIGINT, lambda text: WHOLE.fullmatch(text) is not None),
    (DOUBLE, lambda text: DECIMAL.fullmatch(text) is not None),
    (DATE, _is_day),
    (BOOLEAN, lambda text: text.lower() in ("true", "false")),
)


def guess_type(texts: Iterable[str]) -> str:
    """The first type that every value fits. Empty cells are NULL, and fit any type."""
    different = set(texts) - {""}
    if different:
        for kind, fits in TESTS:
            if all(map(fits, different)):
                return kind
    return VARCHAR


class Table:
    def __init__(self, name: str, names: list[str], texts: list[list[str]]) -> None:
        self.name = name
        self.names = names
        self.texts = texts  # one list for each column
        self.count = len(texts[0]) if texts else 0
        self.types = [guess_type(column) for column in texts]
        self._columns: dict[int, list[Any]] = {}

    def column(self, index: int) -> list[Any]:
        if index not in self._columns:
            convert = CONVERTERS[self.types[index]] if self.types[index] != VARCHAR else str
            # Convert each different text once. A column with few values becomes fast to read.
            known = {text: convert(text) if text else None for text in set(self.texts[index])}
            self._columns[index] = [known[text] for text in self.texts[index]]
        return self._columns[index]


def read_csv(name: str, lines: Iterable[str]) -> Table:
    reader = csv.reader(lines)
    names = next(reader, None)
    if not names:
        raise SqlError(f"{name} is empty. The first line of a CSV file has to be the column names")
    rows = []
    for row in reader:
        if not row:
            continue
        if len(row) != len(names):
            raise SqlError(
                f"{name}, line {reader.line_num}: {len(row)} values, but there are"
                f" {len(names)} columns"
            )
        rows.append(row)
    lowered = [n.lower() for n in names]
    for n in names:
        if lowered.count(n.lower()) > 1:
            raise SqlError(f"{name} has two columns called {n}")
    texts = [list(column) for column in zip(*rows, strict=True)] or [[] for _ in names]
    return Table(name, names, texts)


def open_csv(path: Path) -> Table:
    try:
        with path.open(encoding="utf-8-sig", newline="") as file:
            return read_csv(path.stem, file)
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        raise SqlError(f"Cannot read {path}: {error}") from None
