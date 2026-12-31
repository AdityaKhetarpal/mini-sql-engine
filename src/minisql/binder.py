"""Step 3: check the tree against the real tables, and turn it into a plan.

This is where names become columns, every expression gets a type, and mistakes are reported. The
order things happen in is the order SQL works in, not the order it is written in:
FROM, WHERE, GROUP BY, HAVING, window functions, SELECT, DISTINCT, ORDER BY, LIMIT.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from . import tree
from .aggregates import AGGREGATES
from .errors import SqlError, suggest
from .expressions import Expr, Frame, Subplan, build, column, conjuncts, constant, show
from .functions import ALIASES, ANY, ARITHMETIC, COMPARISONS, FUNCTIONS, NUMBER, SAME
from .optimizer import keep_columns, make_join, push
from .plan import (
    RANKINGS,
    VALUE_WINDOWS,
    AggregateSpec,
    Distinct,
    GroupBy,
    Limit,
    Node,
    OneRow,
    Project,
    Scan,
    SetOperation,
    Shared,
    Sort,
    Window,
    WindowSpec,
)
from .table import Table
from .values import (
    BIGINT,
    BOOLEAN,
    DATE,
    DOUBLE,
    NULL,
    NUMBERS,
    TYPE_NAMES,
    VARCHAR,
    common_type,
    converter,
)


@dataclass(frozen=True, slots=True)
class Field:
    """A column that a query can use. `table` is the name or alias it can be reached by."""

    table: str
    name: str
    type: str
    index: int
    hidden: bool = False  # the second copy of a USING column: only `table.name` finds it
    joined: bool = False  # there are other tables around, so messages say which one this is from

    def expr(self, pos: int | None = None) -> Expr:
        full = f"{self.table}.{self.name}" if self.joined and self.table else self.name
        return column(self.index, self.type, full, pos)


@dataclass(slots=True)
class Scope:
    """The columns in reach, and the scope of the query around this one, if there is one."""

    fields: list[Field]
    parent: Scope | None = None
    frame: Frame | None = None

    def find(self, name: str, table: str | None) -> list[Field]:
        low, wanted = name.lower(), table.lower() if table else None
        return [
            f
            for f in self.fields
            if f.name.lower() == low
            and (not f.hidden if wanted is None else f.table.lower() == wanted)
        ]


@dataclass(slots=True)
class Output:
    """A planned query and the names and types of its columns."""

    plan: Node
    names: list[str]
    types: list[str]

    def fields(self, table: str) -> list[Field]:
        pairs = zip(self.names, self.types, strict=True)
        return [Field(table, name, kind, i) for i, (name, kind) in enumerate(pairs)]


@dataclass(slots=True)
class Context:
    """What is allowed in the part of the query being checked."""

    scope: Scope
    ctes: dict[str, Output]
    clause: str
    aggregates: bool = False
    windows: bool = False
    aliases: dict[str, tree.Expression] = field(default_factory=dict)


def literal_type(value: Any) -> str:
    kinds = {bool: BOOLEAN, int: BIGINT, float: DOUBLE, str: VARCHAR}
    return NULL if value is None else kinds[type(value)]


def coerce(expr: Expr, target: str, pos: int | None = None) -> Expr:
    """Add a cast, unless the expression already has the type."""
    if expr.type == target:
        return expr
    if expr.op == "constant" and expr.data is None:
        return constant(None, target, expr.pos)
    pos = expr.pos if pos is None else pos
    if converter(expr.type, target) is None:
        raise SqlError(f"Cannot turn {expr.type} into {target}", pos)
    cast = Expr("cast", target, (expr,), pos=pos)
    if expr.op != "constant":
        return cast
    try:
        return constant(build(cast)(()), target, pos)
    except SqlError as error:
        raise SqlError(error.message, pos) from None


def fold(expr: Expr) -> Expr:
    """Work out an expression that has only constants in it, such as -1 or 10 * 60."""
    if not expr.args or any(arg.op != "constant" for arg in expr.args):
        return expr
    try:
        return constant(build(expr)(()), expr.type, expr.pos)
    except SqlError:
        return expr  # 1 / 0 may sit in a part of a CASE that never runs


class Binder:
    def __init__(self, find_table: Callable[[str, int | None], Table]) -> None:
        self.find_table = find_table
        self.subqueries: list[tuple[tree.Subquery, Scope, Expr]] = []

    # --- queries ---

    def query(
        self,
        query: tree.Query,
        ctes: dict[str, Output],
        parent: Scope | None = None,
        frame: Frame | None = None,
    ) -> Output:
        for name, columns, inner in query.ctes:
            bound = self.query(inner, ctes)
            if columns and len(columns) != len(bound.names):
                raise SqlError(
                    f"{name} lists {len(columns)} columns, but its query has {len(bound.names)}",
                    inner.pos,
                )
            plan = Shared(name, keep_columns(bound.plan, len(bound.names)))
            ctes = {**ctes, name.lower(): Output(plan, columns or bound.names, bound.types)}
        if isinstance(query.body, tree.Select):
            output = self.select(query.body, query.order_by, ctes, parent, frame)
        else:
            output = self.set_operation(query.body, ctes, parent, frame)
            if query.order_by:
                output.plan = self.sort_output(output, query.order_by, ctes)
        if query.limit is not None or query.offset:
            output.plan = Limit(output.plan, query.limit, query.offset)
        width = len(output.names)
        if output.plan.width > width:  # columns that were only there to sort by
            fields = output.fields("")
            output.plan = Project(output.plan, [f.expr() for f in fields])
        return output

    def set_operation(
        self,
        node: tree.SetOperation,
        ctes: dict[str, Output],
        parent: Scope | None,
        frame: Frame | None,
    ) -> Output:
        left = self.query(node.left, ctes, parent, frame)
        right = self.query(node.right, ctes, parent, frame)
        if len(left.names) != len(right.names):
            raise SqlError(
                f"Both sides of {node.op} need the same number of columns,"
                f" but they have {len(left.names)} and {len(right.names)}",
                node.pos,
            )
        types = []
        for i, (a, b) in enumerate(zip(left.types, right.types, strict=True)):
            kind = common_type(a, b)
            if kind is None:
                raise SqlError(f"Column {i + 1} is {a} on one side and {b} on the other", node.pos)
            types.append(kind)
        sides = []
        for side in (left, right):
            if side.types != types:
                values = [
                    coerce(f.expr(node.pos), kind)
                    for f, kind in zip(side.fields(""), types, strict=True)
                ]
                side.plan = Project(side.plan, values)
            sides.append(side.plan)
        plan = SetOperation(node.op, node.all, sides[0], sides[1])
        return Output(plan, left.names, types)

    def sort_output(
        self, output: Output, order_by: list[tree.OrderItem], ctes: dict[str, Output]
    ) -> Node:
        """ORDER BY after a UNION can only use the columns of the result."""
        context = Context(Scope(output.fields("")), ctes, "ORDER BY")
        keys = []
        for item in order_by:
            at = self.position(item.value, len(output.names), "ORDER BY")
            fields = output.fields("")
            key = self.bind(item.value, context) if at is None else fields[at].expr()
            keys.append((key, item.descending, item.nulls_first))
        return Sort(output.plan, keys)

    @staticmethod
    def position(value: tree.Expression, count: int, clause: str) -> int | None:
        """`ORDER BY 2` means the second column of SELECT."""
        if not isinstance(value, tree.Literal) or type(value.value) is not int:
            return None
        if not 1 <= value.value <= count:
            raise SqlError(
                f"{clause} {value.value} is not a column of SELECT, which has {count}", value.pos
            )
        return value.value - 1

    def select(
        self,
        select: tree.Select,
        order_by: list[tree.OrderItem],
        ctes: dict[str, Output],
        parent: Scope | None,
        frame: Frame | None,
    ) -> Output:
        # FROM
        plan: Node = OneRow()
        fields: list[Field] = []
        if select.source is not None:
            plan, fields = self.source(select.source, ctes, parent, frame)
        scope = Scope(fields, parent, frame)
        aliases = {i.alias.lower(): i.value for i in select.items if i.alias}

        def context(clause: str, aggregates: bool = False, windows: bool = False) -> Context:
            return Context(scope, ctes, clause, aggregates, windows, aliases)

        # WHERE
        if select.where is not None:
            plan = push(plan, conjuncts(self.condition(select.where, context("WHERE"))))

        # Check every other part before grouping, because they decide what grouping has to work out.
        names: list[str] = []
        values: list[Expr] = []
        nodes: list[tree.Expression] = []
        for item in select.items:
            if isinstance(item.value, tree.Star):
                for f in self.star(item.value, scope):
                    names.append(f.name)
                    values.append(f.expr(item.pos))
                    nodes.append(tree.Name(f.name, f.table or None, pos=item.pos))
            else:
                value = self.bind(item.value, context("SELECT", True, True))
                plain = item.value.name if isinstance(item.value, tree.Name) else item.text
                names.append(item.alias or plain)
                values.append(value)
                nodes.append(item.value)
        keys = []
        for part in select.group_by:
            at = self.position(part, len(nodes), "GROUP BY")
            keys.append(self.bind(part if at is None else nodes[at], context("GROUP BY")))
        having = qualify = None
        if select.having is not None:
            having = self.condition(select.having, context("HAVING", True))
        if select.qualify is not None:
            qualify = self.condition(select.qualify, context("QUALIFY", True, True))
        order = []
        for wish in order_by:
            order.append(self.order_value(wish, names, values, context("ORDER BY", True, True)))

        parts = [*values, *order] + [e for e in (having, qualify) if e is not None]

        # GROUP BY and HAVING
        if keys or having is not None or any(p.has("aggregate") for p in parts):
            keys = list(dict.fromkeys(keys))
            found = (e for p in parts for e in p.walk() if e.op == "aggregate")
            aggregates = list(dict.fromkeys(found))
            plan = GroupBy(plan, keys, aggregates)
            after = {e: i for i, e in enumerate([*keys, *aggregates])}

            def grouped(expr: Expr) -> Expr:
                return expr.transform(lambda e: self.after_grouping(e, after))

            values = [grouped(v) for v in values]
            order = [grouped(v) for v in order]
            if having is not None:
                plan = push(plan, conjuncts(grouped(having)))
            if qualify is not None:
                qualify = grouped(qualify)

        # Window functions
        parts = [*values, *order] + ([qualify] if qualify is not None else [])
        calls = list(dict.fromkeys(e for p in parts for e in p.walk() if e.op == "window"))
        if calls:
            width = plan.width
            plan = Window(plan, calls)
            places = {e: width + i for i, e in enumerate(calls)}

            def windowed(expr: Expr) -> Expr:
                return expr.transform(
                    lambda e: column(places[e], e.type, e.name) if e in places else None
                )

            values = [windowed(v) for v in values]
            order = [windowed(v) for v in order]
            if qualify is not None:
                qualify = windowed(qualify)
        if qualify is not None:
            plan = push(plan, conjuncts(qualify))

        # SELECT, then DISTINCT, then ORDER BY. A key that is not in SELECT gets an extra column.
        sort_keys = []
        shown = len(values)
        for wish, key in zip(order_by, order, strict=True):
            if key not in values:
                if select.distinct:
                    raise SqlError(
                        "With SELECT DISTINCT, ORDER BY can only use what is in SELECT", wish.pos
                    )
                values.append(key)
            at = values.index(key)
            place = column(at, key.type, names[at] if at < shown else show(key))
            sort_keys.append((place, wish.descending, wish.nulls_first))
        plan = Project(plan, values)
        if select.distinct:
            plan = Distinct(plan)
        if sort_keys:
            plan = Sort(plan, sort_keys)
        return Output(plan, names, [v.type for v in values[:shown]])

    def order_value(
        self, item: tree.OrderItem, names: list[str], values: list[Expr], context: Context
    ) -> Expr:
        at = self.position(item.value, len(names), "ORDER BY")
        if at is not None:
            return values[at]
        if isinstance(item.value, tree.Name) and item.value.table is None:
            low = item.value.name.lower()
            for name, value in zip(names, values, strict=True):
                if name.lower() == low:
                    return value
        return self.bind(item.value, context)

    @staticmethod
    def after_grouping(expr: Expr, after: dict[Expr, int]) -> Expr | None:
        """Point at the grouped rows. A column that is not a key has no single value there."""
        if expr in after:
            return column(after[expr], expr.type, expr.name or show(expr), expr.pos)
        if expr.op == "column":
            raise SqlError(
                f"{expr.name} is not in GROUP BY, so a group can have many values of it."
                f" Add it to GROUP BY, or pick one with max({expr.name})",
                expr.pos,
            )
        return None

    @staticmethod
    def star(node: tree.Star, scope: Scope) -> list[Field]:
        if not scope.fields:
            raise SqlError("* needs a FROM", node.pos)
        if node.table is None:
            return [f for f in scope.fields if not f.hidden]
        found = [f for f in scope.fields if f.table.lower() == node.table.lower()]
        if not found:
            tables = {f.table for f in scope.fields}
            raise SqlError(f"No table {node.table} here.{suggest(node.table, tables)}", node.pos)
        return found

    # --- FROM ---

    def source(
        self,
        node: tree.Source,
        ctes: dict[str, Output],
        parent: Scope | None,
        frame: Frame | None,
    ) -> tuple[Node, list[Field]]:
        if isinstance(node, tree.Join):
            return self.join(node, ctes, parent, frame)
        if isinstance(node, tree.Derived):
            output = self.query(node.query, ctes, parent, frame)
            return output.plan, output.fields(node.alias or "")
        if node.name.lower() in ctes:
            output = ctes[node.name.lower()]
            return output.plan, output.fields(node.alias or node.name)
        table = self.find_table(node.name, node.pos)
        output = Output(Scan(table), table.names, table.types)
        return output.plan, output.fields(node.alias or table.name)

    def join(
        self,
        node: tree.Join,
        ctes: dict[str, Output],
        parent: Scope | None,
        frame: Frame | None,
    ) -> tuple[Node, list[Field]]:
        left, left_fields = self.source(node.left, ctes, parent, frame)
        right, right_fields = self.source(node.right, ctes, parent, frame)
        width = left.width
        right_fields = [replace(f, index=f.index + width) for f in right_fields]
        tables = {f.table.lower() for f in left_fields if f.table}
        for f in right_fields:
            if f.table.lower() in tables:
                raise SqlError(f"{f.table} is here twice. Give each one its own alias", node.pos)
        fields = [replace(f, joined=True) for f in left_fields + right_fields]
        left_fields, right_fields = fields[: len(left_fields)], fields[len(left_fields) :]
        conditions: list[Expr] = []
        if node.on is not None:
            scope = Scope(fields, parent, frame)
            conditions = conjuncts(self.condition(node.on, Context(scope, ctes, "ON")))
        same: list[tuple[Field, Field]] = []
        for name in node.using:
            pair = []
            for side in (left_fields, right_fields):
                found = Scope(side).find(name, None)
                if len(found) != 1:
                    problem = "is not in" if not found else "is in more than one table of"
                    raise SqlError(f"USING column {name} {problem} one side of the join", node.pos)
                pair.append(found[0])
            same.append((pair[0], pair[1]))
            conditions.append(self.compare("=", pair[0].expr(), pair[1].expr(), node.pos))
        plan = make_join("INNER" if node.kind == "CROSS" else node.kind, left, right, conditions)
        if not same:
            return plan, fields
        hidden = {right_field.index for _, right_field in same}
        if node.kind not in ("RIGHT", "FULL"):
            return plan, [replace(f, hidden=f.hidden or f.index in hidden) for f in fields]
        # The left copy can be NULL here, so `name` has to be whichever side has a value.
        merged: list[Field] = []
        values = [f.expr() for f in sorted(fields, key=lambda f: f.index)]
        for f in fields:
            other = next((r for left_field, r in same if left_field.index == f.index), None)
            if other is not None and not f.hidden:
                kind = common_type(f.type, other.type) or f.type
                args = (coerce(f.expr(), kind), coerce(other.expr(), kind))
                merged.append(Field("", f.name, kind, len(values)))
                values.append(Expr("call", kind, args, "coalesce"))
                merged.append(replace(f, hidden=True))
            else:
                merged.append(replace(f, hidden=f.hidden or f.index in hidden))
        return Project(plan, values), merged

    # --- expressions ---

    def condition(self, node: tree.Expression, context: Context) -> Expr:
        expr = self.bind(node, context)
        if expr.type not in (BOOLEAN, NULL):
            raise SqlError(
                f"{context.clause} needs true or false, but this is {expr.type}", node.pos
            )
        return expr

    def bind(self, node: tree.Expression, context: Context) -> Expr:
        match node:
            case tree.Literal():
                return constant(node.value, literal_type(node.value), node.pos)
            case tree.Name():
                return self.name(node, context)
            case tree.Operator():
                return fold(self.operator(node, context))
            case tree.Cast():
                kind = TYPE_NAMES.get(node.type.upper())
                if kind is None:
                    raise SqlError(
                        f"No type {node.type}.{suggest(node.type, TYPE_NAMES)}", node.pos
                    )
                return coerce(self.bind(node.value, context), kind, node.pos)
            case tree.Case():
                return self.case(node, context)
            case tree.InList():
                return self.in_list(node, context)
            case tree.Subquery():
                return self.subquery(node, context)
            case tree.Call():
                return self.call(node, context)
            case tree.Star():
                raise SqlError("* can only be used in SELECT * and count(*)", node.pos)

    def name(self, node: tree.Name, context: Context) -> Expr:
        found = self.look_up(node, context.scope)
        if found is not None:
            return found
        low = node.name.lower()
        if node.table is None and low in context.aliases:
            others = {name: value for name, value in context.aliases.items() if name != low}
            return self.bind(context.aliases[low], replace(context, aliases=others))
        raise self.not_found(node, context)

    @staticmethod
    def not_found(node: tree.Name, context: Context) -> SqlError:
        fields: list[Field] = []
        scope: Scope | None = context.scope
        while scope is not None:
            fields += scope.fields
            scope = scope.parent
        if node.table:
            tables = {f.table for f in fields if f.table}
            fields = [f for f in fields if f.table.lower() == node.table.lower()]
            if not fields:
                return SqlError(
                    f"No table {node.table} here.{suggest(node.table, tables)}", node.pos
                )
            known = [f.name for f in fields]
        else:
            known = [f.name for f in fields] + list(context.aliases)
        full = f"{node.table}.{node.name}" if node.table else node.name
        return SqlError(f"No column {full}.{suggest(node.name, known)}", node.pos)

    def look_up(self, node: tree.Name, scope: Scope) -> Expr | None:
        found = scope.find(node.name, node.table)
        if len(found) > 1:
            tables = " or ".join(f"{f.table}.{f.name}" for f in found if f.table)
            hint = f" Write {tables}" if tables else ""
            raise SqlError(f"{node.name} is in more than one table.{hint}", node.pos)
        if found:
            return found[0].expr(node.pos)
        if scope.parent is None or scope.frame is None:
            return None
        outer = self.look_up(node, scope.parent)
        return None if outer is None else scope.frame.capture(outer)

    def compare(self, op: str, a: Expr, b: Expr, pos: int | None) -> Expr:
        kind = common_type(a.type, b.type)
        if kind is None:
            raise SqlError(f"Cannot compare {a.type} with {b.type}", pos)
        if not (a.type in NUMBERS and b.type in NUMBERS):  # 1 and 1.0 compare as they are
            a, b = coerce(a, kind), coerce(b, kind)
        return Expr(op, BOOLEAN, (a, b), pos=pos)

    def operator(self, node: tree.Operator, context: Context) -> Expr:
        args = [self.bind(arg, context) for arg in node.args]
        op, pos = node.op, node.pos
        if op in ("AND", "OR", "NOT"):
            for arg, part in zip(args, node.args, strict=True):
                if arg.type not in (BOOLEAN, NULL):
                    raise SqlError(f"{op} needs true or false, but this is {arg.type}", part.pos)
            return Expr(op.lower(), BOOLEAN, tuple(args), pos=pos)
        if op in COMPARISONS:
            return self.compare(op, args[0], args[1], pos)
        if op == "IS SAME":
            return replace(self.compare("=", args[0], args[1], pos), op="same")
        if op == "IS NULL":
            return Expr("is null", BOOLEAN, tuple(args), pos=pos)
        if op in ("LIKE", "ILIKE"):
            for arg in args:
                if arg.type not in (VARCHAR, NULL):
                    raise SqlError(f"{op} needs text, but this is {arg.type}", arg.pos)
            return Expr(op.lower(), BOOLEAN, tuple(args), pos=pos)
        if op == "||":
            return Expr("||", VARCHAR, tuple(coerce(a, VARCHAR) for a in args), pos=pos)
        if op == "^":
            return self.function("power", args, pos)
        return self.arithmetic(op, args, pos)

    def arithmetic(self, op: str, args: list[Expr], pos: int) -> Expr:
        kinds = [arg.type for arg in args]
        if op in "+-" and DATE in kinds:
            if op == "+" and kinds[1] == DATE:
                args, kinds = args[::-1], kinds[::-1]
            if kinds[1] == DATE and op == "-" and kinds[0] == DATE:
                return Expr("date - date", BIGINT, tuple(args), pos=pos)
            if kinds[0] == DATE and kinds[1] in (BIGINT, NULL):
                return Expr(f"date {op} days", DATE, tuple(args), pos=pos)
        for arg in args:
            if arg.type not in (*NUMBERS, NULL):
                word = "minus" if op == "NEGATE" else op
                raise SqlError(f"{word} needs numbers, but this is {arg.type}", arg.pos)
        if op == "NEGATE":
            return Expr("negate", args[0].type, tuple(args), pos=pos)
        assert op in ARITHMETIC
        kind = DOUBLE if op == "/" or DOUBLE in kinds else BIGINT
        return Expr(op, kind, tuple(args), pos=pos)

    def same_type(self, args: list[Expr], what: str) -> tuple[list[Expr], str]:
        """Convert the arguments to one type that suits all of them."""
        kind = NULL
        for arg in args:
            both = common_type(kind, arg.type)
            if both is None:
                raise SqlError(f"{what} mixes {kind} and {arg.type}", arg.pos)
            kind = both
        return [coerce(arg, kind) for arg in args], kind

    def case(self, node: tree.Case, context: Context) -> Expr:
        tests = [self.condition(test, replace(context, clause="WHEN")) for test, _ in node.whens]
        values = [self.bind(value, context) for _, value in node.whens]
        values.append(constant(None) if node.default is None else self.bind(node.default, context))
        values, kind = self.same_type(values, "CASE")
        parts = [part for pair in zip(tests, values, strict=False) for part in pair]
        return Expr("case", kind, (*parts, values[-1]), pos=node.pos)

    def in_list(self, node: tree.InList, context: Context) -> Expr:
        args = [self.bind(e, context) for e in (node.value, *node.items)]
        args, _ = self.same_type(args, "IN")
        return Expr("in", BOOLEAN, tuple(args), pos=node.pos)

    def subquery(self, node: tree.Subquery, context: Context) -> Expr:
        """Plan a subquery. The same one twice, as in SELECT and GROUP BY, is planned once."""
        for known, scope, expr in self.subqueries:
            if known == node and scope is context.scope:
                return expr
        expr = self.new_subquery(node, context)
        self.subqueries.append((node, context.scope, expr))
        return expr

    def new_subquery(self, node: tree.Subquery, context: Context) -> Expr:
        frame = Frame()
        output = self.query(node.query, context.ctes, context.scope, frame)
        if node.kind == "exists":
            subplan = Subplan("exists", keep_columns(output.plan, 0), frame)
            return Expr("subquery", BOOLEAN, tuple(frame.captures), subplan, pos=node.pos)
        if len(output.names) != 1:
            raise SqlError(
                f"This subquery has to give one column, but it gives {len(output.names)}",
                node.query.pos,
            )
        if node.kind == "scalar":
            subplan = Subplan("scalar", keep_columns(output.plan, 1), frame)
            return Expr("subquery", output.types[0], tuple(frame.captures), subplan, pos=node.pos)
        assert node.value is not None
        value = self.bind(node.value, context)
        inside = output.fields("")[0].expr(node.query.pos)
        both = self.compare("=", value, inside, node.pos)
        if both.args[1] is not inside:
            output.plan = Project(output.plan, [both.args[1]])
        subplan = Subplan("in", keep_columns(output.plan, 1), frame)
        return Expr("subquery", BOOLEAN, (*frame.captures, both.args[0]), subplan, pos=node.pos)

    # --- function calls ---

    def call(self, node: tree.Call, context: Context) -> Expr:
        name = ALIASES.get(node.name, node.name)
        if node.over is not None:
            return self.window(name, node, context)
        if name in AGGREGATES:
            return self.aggregate(name, node, context)
        if name in RANKINGS or name in VALUE_WINDOWS or name == "ntile":
            raise SqlError(f"{name} needs OVER (...)", node.pos)
        if node.distinct or node.order or node.filter is not None:
            raise SqlError("DISTINCT, ORDER BY and FILTER only work in aggregates", node.pos)
        if name == "if":
            if len(node.args) != 3:
                raise SqlError("if takes a condition and two values", node.pos)
            test, yes, no = node.args
            return self.case(tree.Case([(test, yes)], no, pos=node.pos), context)
        if name not in FUNCTIONS:
            known = [*FUNCTIONS, *ALIASES, *AGGREGATES, *RANKINGS, *VALUE_WINDOWS]
            raise SqlError(f"No function {node.name}.{suggest(node.name, known)}", node.pos)
        return self.function(name, [self.bind(arg, context) for arg in node.args], node.pos)

    def function(self, name: str, args: list[Expr], pos: int) -> Expr:
        function = FUNCTIONS[name]
        takes = list(function.takes)
        fewest, most = len(takes) - function.optional, len(takes)
        if len(args) < fewest or (len(args) > most and not function.repeats):
            wanted = f"{fewest}" if fewest == most else f"{fewest} to {most}"
            wanted += " or more" if function.repeats else ""
            raise SqlError(f"{name} takes {wanted} arguments, not {len(args)}", pos)
        takes += [takes[-1]] * (len(args) - len(takes))
        gives = function.gives
        if SAME in takes:
            args, gives = self.same_type(args, name)
        ready = []
        for arg, wanted in zip(args, takes, strict=False):
            if wanted in (NUMBER, DOUBLE, BIGINT):
                fine = (BIGINT, NULL) if wanted == BIGINT else (*NUMBERS, NULL)
                if arg.type not in fine:
                    kind = "a whole number" if wanted == BIGINT else "a number"
                    raise SqlError(f"{name} needs {kind} here, but this is {arg.type}", arg.pos)
            elif wanted == DATE and arg.type not in (DATE, VARCHAR, NULL):
                raise SqlError(f"{name} needs a date here, but this is {arg.type}", arg.pos)
            elif wanted not in (ANY, SAME):
                arg = coerce(arg, wanted)
            ready.append(arg)
        if gives == NUMBER:
            gives = DOUBLE if any(a.type == DOUBLE for a in ready) else BIGINT
        return fold(Expr("call", gives, tuple(ready), name, pos=pos))

    def aggregate_args(
        self, name: str, node: tree.Call, context: Context
    ) -> tuple[list[Expr], str]:
        """The checked arguments of an aggregate, and the type of its answer."""
        cls, wanted, gives = AGGREGATES[name]
        inside = replace(context, aggregates=False, windows=False, clause=f"{name}(...)")
        if name == "count" and (not node.args or isinstance(node.args[0], tree.Star)):
            if node.distinct:
                raise SqlError("count(DISTINCT ...) needs a column", node.pos)
            return [], BIGINT
        args = [self.bind(arg, inside) for arg in node.args]
        if name == "string_agg":
            if len(args) == 1:
                args.append(constant(",", VARCHAR))
            args = [coerce(arg, VARCHAR) for arg in args]
        if len(args) != cls.takes:
            raise SqlError(f"{name} takes {cls.takes} arguments, not {len(args)}", node.pos)
        kind = args[0].type
        if wanted == "NUMBER" and kind not in (*NUMBERS, NULL):
            raise SqlError(f"{name} needs a number, but this is {kind}", args[0].pos)
        if wanted == BOOLEAN and kind not in (BOOLEAN, NULL):
            raise SqlError(f"{name} needs true or false, but this is {kind}", args[0].pos)
        return args, kind if gives == "SAME" else gives

    def order_keys(
        self, items: list[tree.OrderItem], context: Context
    ) -> tuple[list[Expr], tuple[tuple[bool, bool], ...]]:
        keys = [self.bind(item.value, context) for item in items]
        return keys, tuple((item.descending, item.nulls_first) for item in items)

    def aggregate(self, name: str, node: tree.Call, context: Context) -> Expr:
        if not context.aggregates:
            if context.clause == "WHERE":
                hint = " Use HAVING to filter groups"
            elif context.clause.endswith("(...)"):
                hint = " Work out the inner one in a subquery first"
            else:
                hint = ""
            raise SqlError(f"{name} cannot be used in {context.clause}.{hint}", node.pos)
        args, kind = self.aggregate_args(name, node, context)
        inside = replace(context, aggregates=False, windows=False, clause=f"{name}(...)")
        keys, how = self.order_keys(node.order, inside)
        spec = AggregateSpec(name, len(args), node.distinct, how, node.filter is not None)
        if node.filter is not None:
            keys.append(self.condition(node.filter, replace(inside, clause="FILTER")))
        return Expr("aggregate", kind, (*args, *keys), spec, pos=node.pos)

    def window(self, name: str, node: tree.Call, context: Context) -> Expr:
        over = node.over
        assert over is not None
        if not context.windows:
            hint = " Use QUALIFY, or a subquery" if context.clause in ("WHERE", "HAVING") else ""
            raise SqlError(f"A window function cannot be used in {context.clause}.{hint}", node.pos)
        if node.order:
            raise SqlError("ORDER BY goes inside OVER (...) here", node.pos)
        inside = replace(context, windows=False, clause="OVER")
        kind = BIGINT
        args: list[Expr] = []
        if name in AGGREGATES:
            args, kind = self.window_aggregate_args(name, node, inside)
        elif name in RANKINGS:
            if node.args:
                raise SqlError(f"{name} takes no arguments", node.pos)
            kind = DOUBLE if name in ("percent_rank", "cume_dist") else BIGINT
        elif name in VALUE_WINDOWS or name == "ntile":
            args = [self.bind(arg, inside) for arg in node.args]
            fewest, most = VALUE_WINDOWS.get(name, (1, 1))
            if not fewest <= len(args) <= most:
                raise SqlError(f"{name} takes {fewest} to {most} arguments", node.pos)
            for number in args[:1] if name == "ntile" else args[1:2]:
                if number.type != BIGINT:
                    raise SqlError(f"{name} needs a whole number here", number.pos)
            if name != "ntile":
                kind = args[0].type
            if len(args) == 3:
                args[2] = coerce(args[2], kind)
        else:
            raise SqlError(f"{node.name} is not a window function", node.pos)
        if name not in AGGREGATES and (node.distinct or node.filter is not None):
            raise SqlError(f"DISTINCT and FILTER do not work with {name}", node.pos)
        partition = [self.bind(e, inside) for e in over.partition]
        keys, how = self.order_keys(over.order, inside)
        frame = over.frame and (over.frame.unit, over.frame.start, over.frame.end)
        spec = WindowSpec(
            name,
            len(args),
            node.distinct,
            len(partition),
            how,
            frame or None,
            node.filter is not None,
        )
        rest = [self.condition(node.filter, inside)] if node.filter is not None else []
        return Expr("window", kind, (*args, *partition, *keys, *rest), spec, pos=node.pos)

    def window_aggregate_args(
        self, name: str, node: tree.Call, context: Context
    ) -> tuple[list[Expr], str]:
        """Like `aggregate_args`, but `sum(count(*)) OVER ()` may have an aggregate inside."""
        keep = self.aggregate_args
        if any(isinstance(arg, tree.Call) for arg in node.args) and context.aggregates:
            bound = [self.bind(arg, context) for arg in node.args]
            holder = Scope([Field("", f"#{i}", e.type, i) for i, e in enumerate(bound)])
            names: list[tree.Expression] = [
                tree.Name(f"#{i}", pos=arg.pos) for i, arg in enumerate(node.args)
            ]
            stand_in = replace(node, args=names)
            args, kind = keep(name, stand_in, Context(holder, {}, context.clause))
            return [
                a.transform(lambda e: bound[e.data] if e.op == "column" else None) for a in args
            ], kind
        return keep(name, node, context)
