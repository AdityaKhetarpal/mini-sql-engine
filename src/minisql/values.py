"""The five types of value, and how one turns into another.

Values are plain Python objects, and NULL is None. Every column and every expression has one type,
worked out before the query runs, so mistakes are found early and rows need no type checks.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .errors import SqlError

BIGINT, DOUBLE, VARCHAR, BOOLEAN, DATE = "BIGINT", "DOUBLE", "VARCHAR", "BOOLEAN", "DATE"
NULL = "NULL"  # the type of a bare NULL, which fits in with any other type
NUMBERS = (BIGINT, DOUBLE)

TYPE_NAMES = {
    **dict.fromkeys(["INT", "INTEGER", "BIGINT", "SMALLINT", "TINYINT", "HUGEINT"], BIGINT),
    **dict.fromkeys(["DOUBLE", "FLOAT", "REAL"], DOUBLE),
    **dict.fromkeys(["VARCHAR", "TEXT", "STRING", "CHAR"], VARCHAR),
    **dict.fromkeys(["BOOLEAN", "BOOL"], BOOLEAN),
    "DATE": DATE,
}

WHOLE = re.compile(r"[+-]?\d+", re.ASCII)
DECIMAL = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", re.ASCII)
DAY = re.compile(r"\d{4}-\d\d-\d\d", re.ASCII)
WORDS_FOR_BOOLEAN = {"true": True, "false": False, "t": True, "f": False, "1": True, "0": False}


def common_type(a: str, b: str) -> str | None:
    """The type that values of both types can become, or None if they do not mix."""
    if a == b or b == NULL:
        return a
    if a == NULL:
        return b
    if a in NUMBERS and b in NUMBERS:
        return DOUBLE
    if VARCHAR in (a, b):  # '5' = 5 and day > '2024-01-01' read the text as the other type
        return b if a == VARCHAR else a
    return None


def to_text(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def _whole(value: Any) -> int:
    if isinstance(value, str):
        text = value.strip()
        if WHOLE.fullmatch(text):
            return int(text)
        if not DECIMAL.fullmatch(text):
            raise ValueError
        return int(round_half_away(float(text), 0))
    whole: int = round(value)
    return whole  # a half goes to the even neighbour, as in DuckDB


def _decimal(value: Any) -> float:
    if isinstance(value, str) and not DECIMAL.fullmatch(value.strip()):
        raise ValueError
    return float(value)


def _boolean(value: Any) -> bool:
    return WORDS_FOR_BOOLEAN[value.strip().lower()] if isinstance(value, str) else bool(value)


def _day(value: str) -> date:
    if not DAY.fullmatch(value.strip()):
        raise ValueError
    return date.fromisoformat(value.strip())


def round_half_away(value: float, digits: int) -> float:
    """Round as SQL does: 2.5 becomes 3 and -2.5 becomes -3. Python's round() gives 2 and -2.

    This rounds the exact number that is stored. 1.65 is stored as 1.649999..., so it becomes 1.6.
    Multiplying by 10 first would turn it into 16.5, and give 1.7.
    """
    if not math.isfinite(value) or abs(value) >= 1e15 or digits > 12:
        return round(value, digits) if math.isfinite(value) else value
    return float(Decimal(value).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP))


CONVERTERS: dict[str, Callable[[Any], Any]] = {
    BIGINT: _whole,
    DOUBLE: _decimal,
    VARCHAR: to_text,
    BOOLEAN: _boolean,
    DATE: _day,
}


def converter(source: str, target: str) -> Callable[[Any], Any] | None:
    """A function that turns one type into another, or None if that is never possible."""
    if target == DATE and source not in (VARCHAR, DATE, NULL):
        return None
    if source == DATE and target not in (VARCHAR, DATE):
        return None
    convert = CONVERTERS[target]

    def checked(value: Any) -> Any:
        try:
            return convert(value)
        except (ValueError, KeyError, OverflowError):
            raise SqlError(f"Cannot read {to_text(value)!r} as {target}") from None

    return checked
