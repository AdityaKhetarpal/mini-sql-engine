"""What the parser produces: the query as a tree, exactly as it was written.

Nothing here knows whether a table or a column exists. That is checked later, in `binder.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True, kw_only=True)
class Node:
    pos: int = field(default=0, compare=False)  # two equal parts can be in different places


@dataclass(slots=True)
class Literal(Node):
    value: object


@dataclass(slots=True)
class Name(Node):
    name: str
    table: str | None = None


@dataclass(slots=True)
class Star(Node):
    table: str | None = None


@dataclass(slots=True)
class Operator(Node):
    """+, =, AND, LIKE, IS NULL and so on. A minus sign in front of one value is NEGATE."""

    op: str
    args: list[Expression]


@dataclass(slots=True)
class Cast(Node):
    value: Expression
    type: str


@dataclass(slots=True)
class Case(Node):
    whens: list[tuple[Expression, Expression]]
    default: Expression | None


@dataclass(slots=True)
class InList(Node):
    value: Expression
    items: list[Expression]


@dataclass(slots=True)
class Subquery(Node):
    """A query used as a value. `kind` is "scalar", "exists" or "in"."""

    kind: str
    query: Query
    value: Expression | None = None


@dataclass(slots=True)
class OrderItem(Node):
    value: Expression
    descending: bool = False
    nulls_first: bool = False


@dataclass(slots=True)
class Frame:
    """The rows a window function looks at. Offsets count from the current row. None has no end."""

    unit: str  # "ROWS" or "RANGE"
    start: int | None
    end: int | None


@dataclass(slots=True)
class Over(Node):
    partition: list[Expression]
    order: list[OrderItem]
    frame: Frame | None


@dataclass(slots=True)
class Call(Node):
    name: str
    args: list[Expression]
    distinct: bool = False
    order: list[OrderItem] = field(default_factory=list)
    filter: Expression | None = None
    over: Over | None = None


Expression = Literal | Name | Star | Operator | Cast | Case | InList | Subquery | Call


@dataclass(slots=True)
class Table(Node):
    name: str
    alias: str | None = None


@dataclass(slots=True)
class Derived(Node):
    """A query in FROM."""

    query: Query
    alias: str | None = None


@dataclass(slots=True)
class Join(Node):
    kind: str  # "INNER", "LEFT", "RIGHT", "FULL" or "CROSS"
    left: Source
    right: Source
    on: Expression | None = None
    using: list[str] = field(default_factory=list)


Source = Table | Derived | Join


@dataclass(slots=True)
class SelectItem(Node):
    value: Expression
    alias: str | None = None
    text: str = ""  # as written, to name the column when there is no alias


@dataclass(slots=True)
class Select(Node):
    items: list[SelectItem]
    distinct: bool = False
    source: Source | None = None
    where: Expression | None = None
    group_by: list[Expression] = field(default_factory=list)
    having: Expression | None = None
    qualify: Expression | None = None


@dataclass(slots=True)
class SetOperation(Node):
    op: str  # "UNION", "INTERSECT" or "EXCEPT"
    all: bool
    left: Query
    right: Query


@dataclass(slots=True)
class Query(Node):
    """A whole query: WITH, then the body, then ORDER BY and LIMIT, which apply to all of it."""

    body: Select | SetOperation
    ctes: list[tuple[str, list[str], Query]] = field(default_factory=list)
    order_by: list[OrderItem] = field(default_factory=list)
    limit: int | None = None
    offset: int = 0
