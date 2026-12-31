"""The steps that run a query.

Each step takes rows from the step below it and passes rows up, one at a time, as Python generators.
The top step asks for a row, which makes the step below ask for a row, and so on down to the table.
So `LIMIT 5` stops the whole query after five rows, and only the steps that need every row (join,
group, sort, window) keep them in memory.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property
from itertools import islice
from typing import Any, NamedTuple

from .aggregates import AGGREGATES, Aggregate
from .errors import SqlError
from .expressions import Expr, Row, RowFunction, both, build, show
from .table import Table


class Node:
    """One step. `rows_out` counts the rows it has passed up, for EXPLAIN."""

    children: tuple[Node, ...] = ()
    width: int = 0  # how many columns its rows have
    rows_out: int = 0

    def run(self) -> Iterator[Row]:
        for row in self.rows():
            self.rows_out += 1
            yield row

    def rows(self) -> Iterable[Row]:
        raise NotImplementedError

    def expressions(self) -> Iterable[Expr]:
        return ()

    def describe(self) -> str:
        raise NotImplementedError

    def uses_outer_query(self) -> bool:
        """Can its rows change when the outer row of a subquery changes?"""
        return any(e.has("param") for e in self.expressions()) or any(
            child.uses_outer_query() for child in self.children
        )


class OneRow(Node):
    """What SELECT without FROM reads: a single row with no columns."""

    def rows(self) -> Iterable[Row]:
        return [()]

    def describe(self) -> str:
        return "ONE ROW"


class Scan(Node):
    """Read the columns that are needed from a table."""

    def __init__(self, table: Table, columns: list[int] | None = None) -> None:
        self.table = table
        self.columns = list(range(len(table.names))) if columns is None else columns
        self.width = len(self.columns)

    def rows(self) -> Iterable[Row]:
        if not self.columns:
            return (() for _ in range(self.table.count))
        return zip(*(self.table.column(i) for i in self.columns), strict=True)

    def describe(self) -> str:
        names = ", ".join(self.table.names[i] for i in self.columns)
        used = f"{len(self.columns)} of {len(self.table.names)} columns"
        return f"READ {self.table.name} ({used}{': ' + names if names else ''})"


class Filter(Node):
    """Keep the rows where the condition is true. False and NULL are both dropped."""

    def __init__(self, child: Node, conditions: list[Expr]) -> None:
        self.children = (child,)
        self.conditions = conditions
        self.width = child.width

    @cached_property
    def test(self) -> RowFunction:
        return build(both(self.conditions))

    def rows(self) -> Iterable[Row]:
        return filter(self.test, self.children[0].run())

    def expressions(self) -> Iterable[Expr]:
        return self.conditions

    def describe(self) -> str:
        return "FILTER " + " AND ".join(show(c) for c in self.conditions)


class Lookup(Node):
    """A filter for a subquery that runs again and again: `inner column = value from outside`.

    The rows are put in a dictionary by that column once. After that, each run is one lookup.
    """

    def __init__(self, child: Node, keys: list[Expr], wanted: list[Expr]) -> None:
        self.children = (child,)
        self.keys = keys
        self.wanted = wanted
        self.width = child.width

    @cached_property
    def index(self) -> dict[Any, list[Row]]:
        index: dict[Any, list[Row]] = {}
        key = build_key(self.keys)
        for row in self.children[0].run():
            index.setdefault(key(row), []).append(row)
        return index

    @cached_property
    def want(self) -> RowFunction:
        return build_key(self.wanted)

    def rows(self) -> Iterable[Row]:
        wanted = self.want(())
        if has_null(wanted, len(self.keys)):
            return ()
        return self.index.get(wanted, ())

    def expressions(self) -> Iterable[Expr]:
        return [*self.keys, *self.wanted]

    def describe(self) -> str:
        pairs = zip(self.keys, self.wanted, strict=True)
        return "LOOK UP " + " AND ".join(f"{show(k)} = outer {show(w)}" for k, w in pairs)


class Join(Node):
    """A hash join.

    Put the right side in a dictionary by its join key, then look up each left row. With no `=`
    between the two sides there is no key, so every pair of rows is tried.
    """

    def __init__(
        self,
        kind: str,
        left: Node,
        right: Node,
        keys: list[tuple[Expr, Expr]],
        rest: list[Expr],
    ) -> None:
        self.kind = kind
        self.children = (left, right)
        self.keys = keys  # (expression over the left row, expression over the right row)
        self.rest = rest  # other conditions, over the left and right row put together
        self.width = left.width + right.width

    def build_side(self) -> tuple[dict[Any, list[int]], list[Row]]:
        table: dict[Any, list[int]] = {}
        rows = list(self.children[1].run())
        key = build_key([right for _, right in self.keys])
        count = len(self.keys)
        for i, row in enumerate(rows):
            value = key(row)
            if not has_null(value, count):  # NULL is not equal to anything, even another NULL
                table.setdefault(value, []).append(i)
        return table, rows

    @cached_property
    def kept_side(self) -> tuple[dict[Any, list[int]], list[Row]]:
        return self.build_side()

    @cached_property
    def right_can_change(self) -> bool:
        return self.children[1].uses_outer_query()

    @cached_property
    def functions(self) -> tuple[RowFunction, RowFunction | None]:
        rest = build(both(self.rest)) if self.rest else None
        return build_key([left for left, _ in self.keys]), rest

    def rows(self) -> Iterator[Row]:
        table, right_rows = self.build_side() if self.right_can_change else self.kept_side
        key, rest = self.functions
        keep_left = self.kind in ("LEFT", "FULL")
        keep_right = self.kind in ("RIGHT", "FULL")
        no_right = (None,) * self.children[1].width
        matched: set[int] = set()
        for left in self.children[0].run():
            found = False
            for i in table.get(key(left), ()):
                row = left + right_rows[i]
                if rest is None or rest(row):
                    found = True
                    if keep_right:
                        matched.add(i)
                    yield row
            if keep_left and not found:
                yield left + no_right
        if keep_right:
            no_left = (None,) * self.children[0].width
            for i, right in enumerate(right_rows):
                if i not in matched:
                    yield no_left + right

    def expressions(self) -> Iterable[Expr]:
        return [e for pair in self.keys for e in pair] + self.rest

    def describe(self) -> str:
        parts = [f"{show(left)} = {show(right)}" for left, right in self.keys]
        parts += [show(e) for e in self.rest]
        on = f" ON {' AND '.join(parts)}" if parts else ""
        how = "HASH JOIN" if self.keys else "JOIN BY TRYING EVERY PAIR"
        return f"{'' if self.kind in ('INNER', 'CROSS') else self.kind + ' '}{how}{on}"


class Project(Node):
    """Work out the expressions in SELECT."""

    def __init__(self, child: Node, values: list[Expr]) -> None:
        self.children = (child,)
        self.values = values
        self.width = len(values)

    @cached_property
    def functions(self) -> list[RowFunction]:
        return [build(value) for value in self.values]

    def rows(self) -> Iterable[Row]:
        functions = self.functions
        for row in self.children[0].run():
            yield tuple([function(row) for function in functions])

    def expressions(self) -> Iterable[Expr]:
        return self.values

    def describe(self) -> str:
        return "SELECT " + ", ".join(show(value) for value in self.values)


@dataclass(frozen=True, slots=True)
class AggregateSpec:
    """What an "aggregate" expression does. Its arguments are laid out: values, order, filter."""

    name: str
    args: int
    distinct: bool
    order: tuple[tuple[bool, bool], ...]  # (descending, nulls first) for each sort key
    filter: bool


class Accumulator:
    """One aggregate for one group: checks FILTER, NULL and DISTINCT before adding a value."""

    __slots__ = ("aggregate", "kept", "seen", "step")

    def __init__(self, step: AggregateStep) -> None:
        self.step = step
        self.aggregate = step.make()
        self.seen: set[Any] | None = set() if step.distinct else None
        self.kept: list[tuple[Row, Row]] | None = [] if step.order else None

    def add(self, row: Row) -> None:
        step = self.step
        if step.test is not None and not step.test(row):
            return
        values = tuple([value(row) for value in step.values])
        if None in values:
            return
        if self.seen is not None:
            if values in self.seen:
                return
            self.seen.add(values)
        if self.kept is not None:
            self.kept.append((values, tuple([key(row) for key in step.order_keys])))
        else:
            self.aggregate.add(*values)

    def result(self) -> Any:
        if self.kept is not None:
            keys = [
                SortKey([k[i] for _, k in self.kept], *how) for i, how in enumerate(self.step.order)
            ]
            for i in sort_order(len(self.kept), keys):
                self.aggregate.add(*self.kept[i][0])
            self.kept = []
        return self.aggregate.result()


class AggregateStep:
    """An aggregate expression, built and ready to use for every group."""

    def __init__(self, expr: Expr) -> None:
        spec: AggregateSpec = expr.data
        parts = [build(arg) for arg in expr.args]
        self.make: Callable[[], Aggregate] = AGGREGATES[spec.name][0]
        self.values = parts[: spec.args]
        self.order = spec.order
        self.order_keys = parts[spec.args : spec.args + len(spec.order)]
        self.test = parts[-1] if spec.filter else None
        self.distinct = spec.distinct


class GroupBy(Node):
    """Put rows with the same key together in a dictionary, and add up each group as rows arrive."""

    def __init__(self, child: Node, keys: list[Expr], aggregates: list[Expr]) -> None:
        self.children = (child,)
        self.keys = keys
        self.aggregates = aggregates
        self.width = len(keys) + len(aggregates)

    @cached_property
    def functions(self) -> tuple[list[RowFunction], list[AggregateStep]]:
        return [build(k) for k in self.keys], [AggregateStep(a) for a in self.aggregates]

    def rows(self) -> Iterable[Row]:
        keys, steps = self.functions
        groups: dict[Row, list[Accumulator]] = {}
        if not keys:
            groups[()] = [Accumulator(step) for step in steps]  # one answer even for no rows
        for row in self.children[0].run():
            key = tuple([k(row) for k in keys])
            group = groups.get(key)
            if group is None:
                group = groups[key] = [Accumulator(step) for step in steps]
            for accumulator in group:
                accumulator.add(row)
        for key, group in groups.items():
            yield key + tuple([accumulator.result() for accumulator in group])

    def expressions(self) -> Iterable[Expr]:
        return [*self.keys, *self.aggregates]

    def describe(self) -> str:
        keys = ", ".join(show(k) for k in self.keys)
        work = ", ".join(show(a) for a in self.aggregates)
        text = f"GROUP BY {keys}" if keys else "GROUP ALL ROWS"
        return f"{text}: {work}" if work else text


class SortKey(NamedTuple):
    values: list[Any]  # the value of this key for every row
    descending: bool
    nulls_first: bool


def sort_order(count: int, keys: list[SortKey]) -> list[int]:
    """The order to read the rows in.

    Sort by the last key first and the first key last. Python's sort keeps equal items in the order
    they had, so the earlier sorts decide the ties. NULLs cannot be compared, so they are set aside.
    """
    order = list(range(count))
    for values, descending, nulls_first in reversed(keys):
        nulls = [i for i in order if values[i] is None]
        known = [i for i in order if values[i] is not None] if nulls else order
        known.sort(key=values.__getitem__, reverse=descending)
        order = nulls + known if nulls_first else known + nulls
    return order


class Sort(Node):
    def __init__(self, child: Node, keys: list[tuple[Expr, bool, bool]]) -> None:
        self.children = (child,)
        self.keys = keys  # (expression, descending, nulls first)
        self.width = child.width

    @cached_property
    def functions(self) -> list[RowFunction]:
        return [build(key) for key, _, _ in self.keys]

    def rows(self) -> Iterable[Row]:
        rows = list(self.children[0].run())
        keys = [
            SortKey([function(row) for row in rows], descending, nulls_first)
            for function, (_, descending, nulls_first) in zip(
                self.functions, self.keys, strict=True
            )
        ]
        return (rows[i] for i in sort_order(len(rows), keys))

    def expressions(self) -> Iterable[Expr]:
        return [key for key, _, _ in self.keys]

    def describe(self) -> str:
        parts = [show(key) + (" DESC" if down else "") for key, down, _ in self.keys]
        return "SORT BY " + ", ".join(parts)


class Limit(Node):
    def __init__(self, child: Node, limit: int | None, offset: int) -> None:
        self.children = (child,)
        self.limit = limit
        self.offset = offset
        self.width = child.width

    def rows(self) -> Iterable[Row]:
        end = None if self.limit is None else self.offset + self.limit
        return islice(self.children[0].run(), self.offset, end)

    def describe(self) -> str:
        text = "" if self.limit is None else f"LIMIT {self.limit}"
        return f"{text} OFFSET {self.offset}".strip() if self.offset else text


class Distinct(Node):
    def __init__(self, child: Node) -> None:
        self.children = (child,)
        self.width = child.width

    def rows(self) -> Iterable[Row]:
        return iter(dict.fromkeys(self.children[0].run()))

    def describe(self) -> str:
        return "REMOVE REPEATED ROWS"


class SetOperation(Node):
    """UNION, INTERSECT and EXCEPT. With ALL, a row that appears three times counts three times."""

    def __init__(self, op: str, every: bool, left: Node, right: Node) -> None:
        self.op = op
        self.every = every
        self.children = (left, right)
        self.width = left.width

    def rows(self) -> Iterable[Row]:
        left, right = self.children
        if self.op == "UNION":
            seen: set[Row] = set()
            for side in (left, right):
                for row in side.run():
                    if self.every:
                        yield row
                    elif row not in seen:
                        seen.add(row)
                        yield row
            return
        counts: dict[Row, int] = {}
        for row in right.run():
            counts[row] = counts.get(row, 0) + 1
        wanted = self.op == "INTERSECT"
        if not self.every:
            for row in dict.fromkeys(left.run()):
                if (row in counts) == wanted:
                    yield row
            return
        for row in left.run():
            available = counts.get(row, 0) > 0
            if available:
                counts[row] -= 1
            if available == wanted:
                yield row

    def describe(self) -> str:
        return f"{self.op}{' ALL' if self.every else ''}"


class Shared(Node):
    """A WITH query. Its rows are kept, so it runs once however often it is used."""

    def __init__(self, name: str, child: Node) -> None:
        self.name = name
        self.children = (child,)
        self.width = child.width

    @cached_property
    def kept(self) -> list[Row]:
        return list(self.children[0].run())

    def rows(self) -> Iterable[Row]:
        return self.kept

    def describe(self) -> str:
        return f"WITH {self.name}"


@dataclass(frozen=True, slots=True)
class WindowSpec:
    """What a "window" expression does.

    Its arguments are laid out: values, partition, order, filter.
    """

    name: str
    args: int
    distinct: bool
    partition: int
    order: tuple[tuple[bool, bool], ...]
    frame: tuple[str, int | None, int | None] | None
    filter: bool


class Window(Node):
    """Work out window functions, and add one column to every row for each of them."""

    def __init__(self, child: Node, calls: list[Expr]) -> None:
        self.children = (child,)
        self.calls = calls
        self.width = child.width + len(calls)

    def rows(self) -> Iterable[Row]:
        rows = list(self.children[0].run())
        sorted_before: dict[Any, list[list[int]]] = {}
        answers = []
        for call in self.calls:
            spec: WindowSpec = call.data
            start, end = spec.args, spec.args + spec.partition + len(spec.order)
            layout = (call.args[start:end], spec.partition, spec.order)
            if layout not in sorted_before:  # functions with the same OVER share the sorting
                sorted_before[layout] = partitions(rows, *layout)
            answers.append(window_values(call, rows, sorted_before[layout]))
        for i, row in enumerate(rows):
            yield row + tuple([answer[i] for answer in answers])

    def expressions(self) -> Iterable[Expr]:
        return self.calls

    def describe(self) -> str:
        return "WINDOW " + ", ".join(show(call) for call in self.calls)


def partitions(
    rows: list[Row], keys: tuple[Expr, ...], count: int, order: tuple[tuple[bool, bool], ...]
) -> list[list[int]]:
    """Row numbers, split by the PARTITION BY keys and sorted by the ORDER BY keys."""
    functions = [build(key) for key in keys]
    sort_keys = [
        SortKey([function(row) for row in rows], *how)
        for function, how in zip(functions[count:], order, strict=True)
    ]
    groups: dict[Row, list[int]] = {}
    for i in sort_order(len(rows), sort_keys):
        groups.setdefault(tuple([key(rows[i]) for key in functions[:count]]), []).append(i)
    return list(groups.values())


def window_values(call: Expr, rows: list[Row], groups: list[list[int]]) -> list[Any]:
    """The value of one window function for every row, in the order of `rows`."""
    spec: WindowSpec = call.data
    parts = [build(arg) for arg in call.args]
    order_start = spec.args + spec.partition
    order_keys = parts[order_start : order_start + len(spec.order)]
    answers: list[Any] = [None] * len(rows)
    step = None
    if spec.name in AGGREGATES:
        args = call.args[: spec.args] + ((call.args[-1],) if spec.filter else ())
        plain = AggregateSpec(spec.name, spec.args, spec.distinct, (), spec.filter)
        step = AggregateStep(Expr("aggregate", call.type, args, plain))
    for group in groups:
        peers = peer_ranges(group, rows, order_keys)
        if spec.name in RANKINGS:
            values = RANKINGS[spec.name](len(group), peers)
        elif spec.name == "ntile":
            values = ntile(group, rows, parts[0])
        elif spec.name in ("lag", "lead"):
            values = neighbours(spec, group, rows, parts)
        else:
            frames = frame_ranges(spec, len(group), peers)
            if step is not None:
                values = framed_aggregate(step, group, rows, frames)
            else:
                values = framed_pick(spec.name, group, rows, frames, parts)
        for i, value in zip(group, values, strict=True):
            answers[i] = value
    return answers


Range = tuple[int, int]  # the first position, and the one after the last


def peer_ranges(group: list[int], rows: list[Row], keys: list[RowFunction]) -> list[Range]:
    """For each position, the rows that tie with it in ORDER BY."""
    ranges: list[Range] = []
    start = 0
    values = [tuple([key(rows[i]) for key in keys]) for i in group]
    for end in range(1, len(group) + 1):
        if end == len(group) or values[end] != values[start]:
            ranges += [(start, end)] * (end - start)
            start = end
    return ranges


def frame_ranges(spec: WindowSpec, size: int, peers: list[Range]) -> list[Range]:
    """The rows each position looks at. Without a frame, that is the start up to the last peer."""
    unit, first, last = spec.frame or ("RANGE", None, 0)
    ranges = []
    for at in range(size):
        if unit == "ROWS":
            start = 0 if first is None else max(at + first, 0)
            end = size if last is None else min(at + last + 1, size)
        else:
            start = 0 if first is None else peers[at][0]
            end = size if last is None else peers[at][1]
        ranges.append((start, max(start, end)))
    return ranges


def framed_aggregate(
    step: AggregateStep, group: list[int], rows: list[Row], frames: list[Range]
) -> list[Any]:
    values: list[Any] = []
    accumulator, current, value = Accumulator(step), (0, 0), None
    fresh = True
    for start, end in frames:
        if (start, end) != current or fresh:
            if start != current[0] or end < current[1]:
                accumulator, current = Accumulator(step), (start, start)
            for i in group[current[1] : end]:  # a frame that only grows adds only the new rows
                accumulator.add(rows[i])
            current, value, fresh = (start, end), accumulator.result(), False
        values.append(value)
    return values


def framed_pick(
    name: str, group: list[int], rows: list[Row], frames: list[Range], parts: list[RowFunction]
) -> list[Any]:
    values = []
    for at, (start, end) in enumerate(frames):
        if name == "first_value":
            place = start
        elif name == "last_value":
            place = end - 1
        else:  # nth_value
            place = start + (parts[1](rows[group[at]]) or 0) - 1
        values.append(parts[0](rows[group[place]]) if start <= place < end else None)
    return values


def neighbours(
    spec: WindowSpec, group: list[int], rows: list[Row], parts: list[RowFunction]
) -> list[Any]:
    values: list[Any] = []
    for at, i in enumerate(group):
        away = parts[1](rows[i]) if spec.args > 1 else 1
        if away is None:
            values.append(None)
            continue
        place = at - away if spec.name == "lag" else at + away
        if 0 <= place < len(group):
            values.append(parts[0](rows[group[place]]))
        else:
            values.append(parts[2](rows[i]) if spec.args > 2 else None)
    return values


def ntile(group: list[int], rows: list[Row], buckets: RowFunction) -> list[int]:
    count = buckets(rows[group[0]])
    if not count or count < 1:
        raise SqlError("ntile needs a number above zero")
    size, larger = divmod(len(group), count)
    return [b + 1 for b in range(count) for _ in range(size + (b < larger))]


def dense_rank(size: int, peers: list[Range]) -> list[int]:
    ranks: list[int] = []
    for at, (start, _) in enumerate(peers):
        ranks.append((ranks[-1] if ranks else 0) + (start == at))
    return ranks


RANKINGS: dict[str, Callable[[int, list[Range]], list[Any]]] = {
    "row_number": lambda size, peers: list(range(1, size + 1)),
    "rank": lambda size, peers: [start + 1 for start, _ in peers],
    "dense_rank": dense_rank,
    "percent_rank": lambda size, peers: [s / (size - 1) if size > 1 else 0.0 for s, _ in peers],
    "cume_dist": lambda size, peers: [end / size for _, end in peers],
}
# name: (fewest arguments, most arguments). The first argument decides the type.
VALUE_WINDOWS = {"lag": (1, 3), "lead": (1, 3), "first_value": (1, 1), "last_value": (1, 1),
                 "nth_value": (2, 2)}  # fmt: skip


# --- keys ---


def build_key(parts: list[Expr]) -> RowFunction:
    """A function that gives the key of a row: the value itself for one part, else a tuple."""
    functions = [build(part) for part in parts]
    if len(functions) == 1:
        return functions[0]
    return lambda row: tuple([function(row) for function in functions])


def has_null(key: Any, count: int) -> bool:
    return key is None if count == 1 else None in key
