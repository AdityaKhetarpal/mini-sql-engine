"""The functions a query can call.

A function here takes ordinary values. Unless it says `sees_null`, it is never called with a NULL:
the answer is NULL as soon as one argument is.
"""

from __future__ import annotations

import math
import operator
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

from .errors import SqlError
from .values import BIGINT, BOOLEAN, DATE, DOUBLE, VARCHAR, round_half_away, to_text

ANY = "ANY"  # any type
NUMBER = "NUMBER"  # BIGINT or DOUBLE
SAME = "SAME"  # every SAME argument is converted to one type, which is also the result


@dataclass(frozen=True, slots=True)
class Function:
    run: Callable[..., Any]
    takes: tuple[str, ...]
    gives: str
    optional: int = 0  # how many arguments at the end can be left out
    repeats: bool = False  # the last argument can be given many times
    sees_null: bool = False


# --- operators ---


def divide(a: float, b: float) -> float:
    if b == 0:
        raise SqlError("Division by zero. Use NULLIF(x, 0) under the line to get NULL instead")
    return a / b


def divide_whole(a: Any, b: Any) -> Any:
    """Drop the part after the point: -7 // 2 is -3. Python's own // gives -4."""
    if b == 0:
        return divide(a, b)
    if isinstance(a, float) or isinstance(b, float):
        return float(math.trunc(a / b))
    whole = abs(a) // abs(b)
    return whole if (a < 0) == (b < 0) else -whole


def remainder(a: Any, b: Any) -> Any:
    """The sign follows the first number: -7 % 2 is -1. Python's own % gives 1."""
    if b == 0:
        return divide(a, b)
    if isinstance(a, float) or isinstance(b, float):
        return math.fmod(a, b)
    return a - b * divide_whole(a, b)


@lru_cache(maxsize=256)
def like_pattern(pattern: str, ignore_case: bool) -> re.Pattern[str]:
    parts = {"%": ".*", "_": "."}
    text = "".join(parts.get(c) or re.escape(c) for c in pattern)
    return re.compile(text, re.DOTALL | (re.IGNORECASE if ignore_case else 0))


def add_days(day: date, days: int) -> date:
    try:
        return day + timedelta(days=days)
    except OverflowError:
        raise SqlError("This date is out of range") from None


COMPARISONS: dict[str, Callable[[Any, Any], bool]] = {
    "=": operator.eq,
    "<>": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
ARITHMETIC: dict[str, Callable[[Any, Any], Any]] = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": divide,
    "//": divide_whole,
    "%": remainder,
}


# --- text ---


def substring(text: str, start: int, length: int | None = None) -> str:
    """Positions start at 1. A negative start counts from the end."""
    first = start - 1 if start > 0 else (len(text) + start if start < 0 else -1)
    end = len(text) if length is None else first + length
    if end < first:
        first, end = end, first
    return text[max(first, 0) : max(end, 0)]


def split_part(text: str, separator: str, part: int) -> str:
    parts = text.split(separator) if separator else [text]
    index = part - 1 if part > 0 else len(parts) + part
    return parts[index] if part and 0 <= index < len(parts) else ""


def pad(text: str, length: int, fill: str, left: bool) -> str:
    if len(text) >= length:
        return text[: max(length, 0)]
    if not fill:
        raise SqlError("There is nothing to pad with")
    extra = (fill * length)[: length - len(text)]
    return extra + text if left else text + extra


def join_text(separator: str | None, *values: Any) -> str | None:
    if separator is None:
        return None
    return separator.join(to_text(v) for v in values if v is not None)


# --- numbers ---


def round_number(value: Any, digits: int = 0) -> Any:
    if isinstance(value, int):
        return value if digits >= 0 else int(round_half_away(value, digits))
    return round_half_away(value, digits)


def real(function: Callable[..., float], problem: str) -> Callable[..., float]:
    def run(*args: float) -> float:
        try:
            result = function(*args)
        except (ValueError, OverflowError, ZeroDivisionError):
            raise SqlError(problem) from None
        if isinstance(result, complex):
            raise SqlError(problem)
        return result

    return run


def sign(value: float) -> int:
    return (value > 0) - (value < 0)


# --- dates ---

DATE_PARTS: dict[str, Callable[[date], int]] = {
    "year": lambda d: d.year,
    "quarter": lambda d: (d.month + 2) // 3,
    "month": lambda d: d.month,
    "week": lambda d: d.isocalendar().week,
    "day": lambda d: d.day,
    "dayofweek": lambda d: d.isoweekday() % 7,  # Sunday is 0
    "isodow": lambda d: d.isoweekday(),  # Sunday is 7
    "dayofyear": lambda d: d.timetuple().tm_yday,
}
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def date_trunc(part: str, day: date) -> date:
    match part.lower():
        case "year":
            return day.replace(month=1, day=1)
        case "quarter":
            return day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)
        case "month":
            return day.replace(day=1)
        case "week":
            return day - timedelta(days=day.weekday())
        case "day":
            return day
    raise SqlError(f"date_trunc cannot cut a date to {part!r}. Use year, quarter, month or week")


def date_diff(part: str, start: date, end: date) -> int:
    """How many times the calendar moves on to a new year, month, ... between the two days."""
    part = part.lower()
    if part == "day":
        return (end - start).days
    if part == "week":
        return (date_trunc("week", end) - date_trunc("week", start)).days // 7
    if part in ("month", "quarter"):
        size = 1 if part == "month" else 3
        return (end.year * 12 + end.month - 1) // size - (start.year * 12 + start.month - 1) // size
    if part == "year":
        return end.year - start.year
    raise SqlError(f"date_diff cannot count in {part!r}. Use year, quarter, month, week or day")


# --- NULLs ---


def coalesce(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)


def pick(best: Callable[..., Any]) -> Callable[..., Any]:
    """greatest() and least() skip NULLs."""

    def run(*values: Any) -> Any:
        known = [v for v in values if v is not None]
        return best(known) if known else None

    return run


def nullif(value: Any, unwanted: Any) -> Any:
    return None if value == unwanted else value


T, W, D, N = VARCHAR, BIGINT, DOUBLE, NUMBER

FUNCTIONS: dict[str, Function] = {
    "lower": Function(str.lower, (T,), T),
    "upper": Function(str.upper, (T,), T),
    "length": Function(len, (T,), W),
    "trim": Function(lambda s: s.strip(" "), (T,), T),
    "ltrim": Function(lambda s: s.lstrip(" "), (T,), T),
    "rtrim": Function(lambda s: s.rstrip(" "), (T,), T),
    "reverse": Function(lambda s: s[::-1], (T,), T),
    "replace": Function(lambda s, old, new: s.replace(old, new) if old else s, (T, T, T), T),
    "substring": Function(substring, (T, W, W), T, optional=1),
    "left": Function(lambda s, n: s[:n], (T, W), T),
    "right": Function(lambda s, n: s[-n:] if n else "", (T, W), T),
    "lpad": Function(lambda s, n, fill: pad(s, n, fill, True), (T, W, T), T),
    "rpad": Function(lambda s, n, fill: pad(s, n, fill, False), (T, W, T), T),
    "split_part": Function(split_part, (T, T, W), T),
    "instr": Function(lambda s, part: s.find(part) + 1, (T, T), W),
    "contains": Function(lambda s, part: part in s, (T, T), BOOLEAN),
    "starts_with": Function(str.startswith, (T, T), BOOLEAN),
    "ends_with": Function(str.endswith, (T, T), BOOLEAN),
    "concat": Function(lambda *v: join_text("", *v), (ANY,), T, repeats=True, sees_null=True),
    "concat_ws": Function(join_text, (T, ANY), T, repeats=True, sees_null=True),
    "abs": Function(abs, (N,), N),
    "round": Function(round_number, (N, W), N, optional=1),
    "floor": Function(lambda v: v if isinstance(v, int) else float(math.floor(v)), (N,), N),
    "ceil": Function(lambda v: v if isinstance(v, int) else float(math.ceil(v)), (N,), N),
    "sign": Function(sign, (N,), W),
    "mod": Function(remainder, (N, N), N),
    "sqrt": Function(real(math.sqrt, "sqrt needs a number that is not negative"), (D,), D),
    "power": Function(real(operator.pow, "power has no answer for these numbers"), (D, D), D),
    "exp": Function(real(math.exp, "The answer of exp is too large"), (D,), D),
    "ln": Function(real(math.log, "ln needs a number above zero"), (D,), D),
    "log10": Function(real(math.log10, "log10 needs a number above zero"), (D,), D),
    "date_trunc": Function(date_trunc, (T, DATE), DATE),
    "date_diff": Function(date_diff, (T, DATE, DATE), W),
    "monthname": Function(lambda d: MONTHS[d.month - 1], (DATE,), T),
    "dayname": Function(lambda d: DAYS[d.weekday()], (DATE,), T),
    "coalesce": Function(coalesce, (SAME,), SAME, repeats=True, sees_null=True),
    "greatest": Function(pick(max), (SAME,), SAME, repeats=True, sees_null=True),
    "least": Function(pick(min), (SAME,), SAME, repeats=True, sees_null=True),
    "nullif": Function(nullif, (SAME, SAME), SAME, sees_null=True),
    **{name: Function(part, (DATE,), W) for name, part in DATE_PARTS.items()},
}
ALIASES = {
    "len": "length", "ucase": "upper", "lcase": "lower", "substr": "substring", "strpos": "instr",
    "prefix": "starts_with", "suffix": "ends_with", "ceiling": "ceil", "pow": "power",
    "log": "log10", "datetrunc": "date_trunc", "datediff": "date_diff", "ifnull": "coalesce",
    "dow": "dayofweek", "weekday": "dayofweek", "doy": "dayofyear",
    "mean": "avg", "stddev_samp": "stddev", "var_samp": "variance", "group_concat": "string_agg",
    "max_by": "arg_max", "min_by": "arg_min",
}  # fmt: skip
