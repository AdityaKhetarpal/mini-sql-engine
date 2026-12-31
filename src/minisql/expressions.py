"""Checked expressions, and how one becomes a Python function.

The binder turns the parser's tree into `Expr` objects: names have become column positions, and
every expression knows its type. `build` then turns an `Expr` into a function that takes a row
(a tuple) and returns a value. Building once and calling many times is much faster than walking the
tree for every row.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from . import functions as f
from .errors import SqlError
from .values import BOOLEAN, NULL, converter, to_text

if TYPE_CHECKING:
    from .plan import Node

Row = tuple[Any, ...]
RowFunction = Callable[[Row], Any]


@dataclass(frozen=True, slots=True)
class Expr:
    """An operation, its arguments and the type of its answer.

    Two expressions are equal when they compute the same thing, wherever they are in the query. That
    is how `GROUP BY year(day)` finds `year(day)` again in SELECT.
    """

    op: str
    type: str
    args: tuple[Expr, ...] = ()
    data: Any = None
    name: str = field(default="", compare=False)  # what a column is called, for messages
    pos: int | None = field(default=None, compare=False)

    def walk(self) -> Iterator[Expr]:
        yield self
        for arg in self.args:
            yield from arg.walk()

    def columns(self) -> set[int]:
        return {e.data for e in self.walk() if e.op == "column"}

    def has(self, op: str) -> bool:
        return any(e.op == op for e in self.walk())

    def transform(self, change: Callable[[Expr], Expr | None]) -> Expr:
        """Replace parts of the expression. `change` returns None to leave a part as it is."""
        changed = change(self)
        if changed is not None:
            return changed
        if not self.args:
            return self
        return replace(self, args=tuple(arg.transform(change) for arg in self.args))

    def move(self, places: dict[int, int]) -> Expr:
        """The same expression for rows whose columns are in other places."""
        return self.transform(
            lambda e: replace(e, data=places[e.data]) if e.op == "column" else None
        )


def column(index: int, kind: str, name: str, pos: int | None = None) -> Expr:
    return Expr("column", kind, data=index, name=name, pos=pos)


def constant(value: Any, kind: str = NULL, pos: int | None = None) -> Expr:
    return Expr("constant", kind, data=value, pos=pos)


def both(parts: list[Expr]) -> Expr:
    return parts[0] if len(parts) == 1 else Expr("and", BOOLEAN, tuple(parts))


def conjuncts(expr: Expr) -> list[Expr]:
    """Split `a AND b AND c` into its parts."""
    if expr.op == "and":
        return [part for arg in expr.args for part in conjuncts(arg)]
    return [expr]


# --- subqueries ---


class Frame:
    """The values a subquery uses from the query around it.

    `captures` are expressions over the outer row. Before the subquery runs, their values are put in
    `values`, where the subquery's "param" expressions read them.
    """

    def __init__(self) -> None:
        self.captures: list[Expr] = []
        self.values: list[Any] = []

    def capture(self, outer: Expr) -> Expr:
        if outer not in self.captures:
            self.captures.append(outer)
            self.values.append(None)
        slot = self.captures.index(outer)
        return Expr("param", outer.type, data=(self, slot), name=outer.name, pos=outer.pos)


class Subplan:
    """A query used as a value. It runs once for each different set of outer values."""

    def __init__(self, kind: str, plan: Node, frame: Frame) -> None:
        self.kind = kind
        self.plan = plan
        self.frame = frame
        self.answers: dict[Row, Any] = {}

    def answer(self, outer: Row) -> Any:
        if outer in self.answers:
            return self.answers[outer]
        self.frame.values[:] = outer
        rows = self.plan.run()
        found: Any
        if self.kind == "exists":
            found = next(rows, None) is not None
        elif self.kind == "in":
            values = {row[0] for row in rows}
            found = (values - {None}, None in values)
        else:
            row = next(rows, None)
            if next(rows, None) is not None:
                raise SqlError("A subquery used as a value returned more than one row")
            found = None if row is None else row[0]
        self.answers[outer] = found
        return found


# --- turning an expression into a function ---


def build(expr: Expr) -> RowFunction:
    return BUILDERS[expr.op](expr)


def build_column(expr: Expr) -> RowFunction:
    return itemgetter(expr.data)


def build_constant(expr: Expr) -> RowFunction:
    value = expr.data
    return lambda row: value


def build_param(expr: Expr) -> RowFunction:
    frame, slot = expr.data
    values = frame.values
    return lambda row: values[slot]


def build_and(expr: Expr) -> RowFunction:
    """False if any part is false, else NULL if any part is NULL, else true."""
    parts = [build(arg) for arg in expr.args]

    def run(row: Row) -> bool | None:
        answer: bool | None = True
        for part in parts:
            value = part(row)
            if value is None:
                answer = None
            elif not value:
                return False
        return answer

    return run


def build_or(expr: Expr) -> RowFunction:
    parts = [build(arg) for arg in expr.args]

    def run(row: Row) -> bool | None:
        answer: bool | None = False
        for part in parts:
            value = part(row)
            if value:
                return True
            if value is None:
                answer = None
        return answer

    return run


def strict(function: Callable[..., Any], args: tuple[Expr, ...]) -> RowFunction:
    """Call a function on the arguments, or answer NULL if one of them is NULL."""
    if len(args) == 1:
        only = build(args[0])

        def run_one(row: Row) -> Any:
            a = only(row)
            return None if a is None else function(a)

        return run_one
    if len(args) == 2 and args[1].op == "constant" and args[1].data is not None:
        first, b = build(args[0]), args[1].data

        def run_constant(row: Row) -> Any:
            a = first(row)
            return None if a is None else function(a, b)

        return run_constant
    if len(args) == 2:
        first, second = build(args[0]), build(args[1])

        def run_two(row: Row) -> Any:
            a = first(row)
            if a is None:
                return None
            b = second(row)
            return None if b is None else function(a, b)

        return run_two
    parts = [build(arg) for arg in args]

    def run(row: Row) -> Any:
        values = [part(row) for part in parts]
        return None if None in values else function(*values)

    return run


def build_call(expr: Expr) -> RowFunction:
    function = f.FUNCTIONS[expr.data]
    if not function.sees_null:
        return strict(function.run, expr.args)
    parts = [build(arg) for arg in expr.args]
    call = function.run
    return lambda row: call(*[part(row) for part in parts])


def build_cast(expr: Expr) -> RowFunction:
    convert = converter(expr.args[0].type, expr.type)
    assert convert is not None, "the binder checks this"
    return strict(convert, expr.args)


def build_is_null(expr: Expr) -> RowFunction:
    value = build(expr.args[0])
    return lambda row: value(row) is None


def build_same(expr: Expr) -> RowFunction:
    a, b = build(expr.args[0]), build(expr.args[1])
    return lambda row: a(row) == b(row)  # None == None is True, which is what this one wants


def build_case(expr: Expr) -> RowFunction:
    parts = [build(arg) for arg in expr.args]
    default = parts.pop()
    choices = list(zip(parts[::2], parts[1::2], strict=True))

    def run(row: Row) -> Any:
        for test, value in choices:
            if test(row):
                return value(row)
        return default(row)

    return run


def build_in(expr: Expr) -> RowFunction:
    value = build(expr.args[0])
    items = expr.args[1:]
    if all(item.op == "constant" for item in items):
        known = {item.data for item in items if item.data is not None}
        missing = None if any(item.data is None for item in items) else False

        def run_constants(row: Row) -> bool | None:
            wanted = value(row)
            if wanted is None:
                return None
            return True if wanted in known else missing

        return run_constants
    parts = [build(item) for item in items]

    def run(row: Row) -> bool | None:
        wanted = value(row)
        if wanted is None:
            return None
        found = [part(row) for part in parts]
        return True if wanted in found else (None if None in found else False)

    return run


def build_subquery(expr: Expr) -> RowFunction:
    subplan: Subplan = expr.data
    parts = [build(arg) for arg in expr.args]
    answer = subplan.answer
    if subplan.kind != "in":
        return lambda row: answer(tuple([part(row) for part in parts]))
    value = parts.pop()

    def run(row: Row) -> bool | None:
        known, has_null = answer(tuple([part(row) for part in parts]))
        wanted = value(row)
        if wanted is None:  # NULL IN (nothing) is false: there is nothing it could be equal to
            return None if known or has_null else False
        return True if wanted in known else (None if has_null else False)

    return run


OPERATORS: dict[str, Callable[..., Any]] = {
    **f.COMPARISONS,
    **f.ARITHMETIC,
    "negate": lambda a: -a,
    "not": lambda a: not a,
    "||": lambda a, b: a + b,
    "like": lambda text, pattern: f.like_pattern(pattern, False).fullmatch(text) is not None,
    "ilike": lambda text, pattern: f.like_pattern(pattern, True).fullmatch(text) is not None,
    "date + days": f.add_days,
    "date - days": lambda day, days: f.add_days(day, -days),
    "date - date": lambda a, b: (a - b).days,
}


def build_operator(expr: Expr) -> RowFunction:
    return strict(OPERATORS[expr.op], expr.args)


BUILDERS: dict[str, Callable[[Expr], RowFunction]] = {
    "column": build_column,
    "constant": build_constant,
    "param": build_param,
    "and": build_and,
    "or": build_or,
    "call": build_call,
    "cast": build_cast,
    "is null": build_is_null,
    "same": build_same,
    "case": build_case,
    "in": build_in,
    "subquery": build_subquery,
    **dict.fromkeys(OPERATORS, build_operator),
}


# --- showing an expression in a plan ---


def show(expr: Expr) -> str:
    a = [show(arg) for arg in expr.args]
    match expr.op:
        case "column" | "param":
            return expr.name
        case "constant":
            if expr.data is None:
                return "NULL"
            text = to_text(expr.data)
            return text if expr.type in ("BIGINT", "DOUBLE", "BOOLEAN") else f"'{text}'"
        case "and" | "or":
            word = f" {expr.op.upper()} "
            return "(" + word.join(a) + ")"
        case "not":
            return f"NOT {a[0]}"
        case "negate":
            return f"-{a[0]}"
        case "is null":
            return f"{a[0]} IS NULL"
        case "same":
            return f"{a[0]} IS NOT DISTINCT FROM {a[1]}"
        case "cast":
            return f"{a[0]}::{expr.type}"
        case "case":
            return "CASE ... END"
        case "in":
            items = ", ".join(a[1:5]) + (", ..." if len(a) > 5 else "")
            return f"{a[0]} IN ({items})"
        case "subquery":
            kind = expr.data.kind
            return f"{a[-1]} IN (subquery)" if kind == "in" else f"{kind}(subquery)"
        case "call":
            return f"{expr.data}({', '.join(a)})"
        case "aggregate" | "window":
            count = expr.data.args
            inside = ("DISTINCT " if expr.data.distinct else "") + (", ".join(a[:count]) or "*")
            if expr.data.name in ("row_number", "rank", "dense_rank", "percent_rank", "cume_dist"):
                inside = ""
            return f"{expr.data.name}({inside})"
    symbol = {"date + days": "+", "date - days": "-", "date - date": "-"}.get(expr.op, expr.op)
    return f"{a[0]} {symbol.upper()} {a[1]}"
