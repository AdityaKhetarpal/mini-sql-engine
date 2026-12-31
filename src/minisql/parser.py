"""Step 2: turn the tokens into a tree.

This is a recursive descent parser: one method for each part of a query. Expressions use precedence
climbing, so that `a + b * c` becomes `a + (b * c)`.
"""

from __future__ import annotations

from .errors import SqlError
from .lexer import Token, tokenize
from .tree import (
    Call,
    Case,
    Cast,
    Derived,
    Expression,
    Frame,
    InList,
    Join,
    Literal,
    Name,
    Operator,
    OrderItem,
    Over,
    Query,
    Select,
    SelectItem,
    SetOperation,
    Source,
    Star,
    Subquery,
    Table,
)

# Words that end a name, so `FROM matches WHERE` does not read WHERE as an alias.
RESERVED = frozenset(
    """
    ALL AND AS ASC BETWEEN BY CASE CAST CROSS DESC DISTINCT ELSE END EXCEPT EXISTS FROM FULL
    GROUP HAVING ILIKE IN INNER INTERSECT IS JOIN LEFT LIKE LIMIT NATURAL NOT NULL NULLS
    OFFSET ON OR ORDER OUTER QUALIFY RIGHT SELECT THEN UNION USING WHEN WHERE WITH
    """.split()  # noqa: SIM905
)

# A higher number holds its two sides together more tightly.
PRECEDENCE = {
    "OR": 1,
    "AND": 2,
    # NOT is 3
    "IS": 4,
    "=": 5, "<>": 5, "!=": 5, "<": 5, "<=": 5, ">": 5, ">=": 5,
    "BETWEEN": 6, "IN": 6, "LIKE": 6, "ILIKE": 6, "NOT": 6,
    "||": 7,
    "+": 8, "-": 8,
    "*": 9, "/": 9, "//": 9, "%": 9,
    "^": 10,
    # a minus sign in front is 11
    "::": 12,
}  # fmt: skip
NOT, SIGN = 3, 11


def parse(sql: str) -> Query:
    parser = Parser(sql)
    query = parser.query()
    parser.take(";")
    if parser.now.kind != "end":
        raise parser.unexpected("the end of the query")
    return query


class Parser:
    def __init__(self, sql: str) -> None:
        self.sql = sql
        self.tokens = tokenize(sql)
        self.at = 0

    # --- moving through the tokens ---

    @property
    def now(self) -> Token:
        return self.tokens[self.at]

    def peek(self, ahead: int = 1) -> Token:
        return self.tokens[min(self.at + ahead, len(self.tokens) - 1)]

    def is_next(self, *wanted: str) -> bool:
        """Is the next token one of these keywords or symbols?"""
        token = self.now
        return token.upper in wanted or (token.kind == "symbol" and token.text in wanted)

    def take(self, *wanted: str) -> bool:
        """Move past these tokens if they all come next, in order."""
        for i, want in enumerate(wanted):
            token = self.peek(i)
            if token.upper != want and not (token.kind == "symbol" and token.text == want):
                return False
        self.at += len(wanted)
        return True

    def expect(self, *wanted: str) -> None:
        for want in wanted:
            if not self.take(want):
                raise self.unexpected(want)

    def unexpected(self, wanted: str) -> SqlError:
        token = self.now
        found = "the query ends here" if token.kind == "end" else f"found {token.text!r}"
        return SqlError(f"Expected {wanted}, but {found}", token.pos)

    def name(self, what: str = "a name") -> str:
        token = self.now
        if token.kind == "name" or (token.kind == "word" and token.upper not in RESERVED):
            self.at += 1
            return token.text
        raise self.unexpected(what)

    def alias(self) -> str | None:
        if self.take("AS"):
            return self.name("a name after AS")
        token = self.now
        if token.kind == "name" or (token.kind == "word" and token.upper not in RESERVED):
            return self.name()
        return None

    def whole_number(self, what: str) -> int:
        token = self.now
        if token.kind != "number" or not token.text.isdigit():
            raise self.unexpected(f"a whole number after {what}")
        self.at += 1
        return int(token.text)

    # --- queries ---

    def query(self) -> Query:
        pos = self.now.pos
        ctes: list[tuple[str, list[str], Query]] = []
        if self.take("WITH"):
            if self.now.upper == "RECURSIVE":
                raise SqlError("WITH RECURSIVE is not supported", self.now.pos)
            while True:
                name = self.name("a name after WITH")
                columns = self.name_list() if self.is_next("(") else []
                self.expect("AS", "(")
                ctes.append((name, columns, self.query()))
                self.expect(")")
                if not self.take(","):
                    break
        query = Query(self.set_operations(), ctes, pos=pos)
        if self.take("ORDER", "BY"):
            query.order_by = self.order_items()
        while self.is_next("LIMIT", "OFFSET"):
            if self.take("LIMIT"):
                query.limit = self.whole_number("LIMIT")
            else:
                self.expect("OFFSET")
                query.offset = self.whole_number("OFFSET")
        return query

    def set_operations(self) -> Select | SetOperation:
        """UNION and EXCEPT run left to right. INTERSECT goes first."""
        left = self.intersections()
        while self.is_next("UNION", "EXCEPT"):
            left = self.set_operation(left, self.intersections)
        return left

    def intersections(self) -> Select | SetOperation:
        left = self.query_term()
        while self.is_next("INTERSECT"):
            left = self.set_operation(left, self.query_term)
        return left

    def set_operation(self, left: Select | SetOperation, operand: object) -> SetOperation:
        token = self.now
        self.at += 1
        every = self.take("ALL")
        if not every:
            self.take("DISTINCT")
        assert callable(operand)
        right = operand()
        return SetOperation(token.upper, every, Query(left), Query(right), pos=token.pos)

    def query_term(self) -> Select | SetOperation:
        if self.is_next("("):
            pos = self.now.pos
            self.at += 1
            inner = self.query()
            self.expect(")")
            if not (inner.ctes or inner.order_by or inner.limit is not None or inner.offset):
                return inner.body
            star = SelectItem(Star(pos=pos), pos=pos)
            return Select([star], source=Derived(inner, pos=pos), pos=pos)
        return self.select()

    def select(self) -> Select:
        pos = self.now.pos
        self.expect("SELECT")
        distinct = self.take("DISTINCT")
        if not distinct:
            self.take("ALL")
        items = [self.select_item()]
        while self.take(","):
            items.append(self.select_item())
        select = Select(items, distinct, pos=pos)
        if self.take("FROM"):
            select.source = self.sources()
        if self.take("WHERE"):
            select.where = self.expression()
        if self.take("GROUP", "BY"):
            select.group_by = self.expressions()
        if self.take("HAVING"):
            select.having = self.expression()
        if self.take("QUALIFY"):
            select.qualify = self.expression()
        return select

    def select_item(self) -> SelectItem:
        pos = self.now.pos
        if self.take("*"):
            return SelectItem(Star(pos=pos), pos=pos)
        if self.peek().text == "." and self.peek(2).text == "*" and self.peek(2).kind == "symbol":
            table = self.name()
            self.expect(".", "*")
            return SelectItem(Star(table, pos=pos), pos=pos)
        value = self.expression()
        text = " ".join(self.sql[pos : self.now.pos].split())
        return SelectItem(value, self.alias(), text, pos=pos)

    # --- FROM ---

    def sources(self) -> Source:
        left = self.joins()
        while self.is_next(","):
            pos = self.now.pos
            self.at += 1
            left = Join("CROSS", left, self.joins(), pos=pos)
        return left

    def joins(self) -> Source:
        left = self.source()
        while True:
            pos = self.now.pos
            if self.is_next("NATURAL"):
                raise SqlError("NATURAL JOIN is not supported. Use JOIN ... USING (column)", pos)
            if self.take("CROSS", "JOIN"):
                left = Join("CROSS", left, self.source(), pos=pos)
                continue
            kind = "INNER"
            if self.is_next("LEFT", "RIGHT", "FULL"):
                kind = self.now.upper
                self.at += 1
                self.take("OUTER")
                self.expect("JOIN")
            elif self.take("INNER"):
                self.expect("JOIN")
            elif not self.take("JOIN"):
                return left
            join = Join(kind, left, self.source(), pos=pos)
            if self.take("ON"):
                join.on = self.expression()
            elif self.take("USING"):
                join.using = self.name_list()
            else:
                raise self.unexpected("ON or USING after the joined table")
            left = join

    def source(self) -> Source:
        pos = self.now.pos
        if self.take("("):
            if self.is_next("SELECT", "WITH", "("):
                query = self.query()
                self.expect(")")
                return Derived(query, self.alias(), pos=pos)
            inner = self.sources()
            self.expect(")")
            return inner
        if self.now.kind == "string":  # FROM 'some/file.csv'
            self.at += 1
            return Table(self.tokens[self.at - 1].text, self.alias(), pos=pos)
        name = self.name("a table")
        return Table(name, self.alias(), pos=pos)

    def name_list(self) -> list[str]:
        self.expect("(")
        names = [self.name("a column")]
        while self.take(","):
            names.append(self.name("a column"))
        self.expect(")")
        return names

    def order_items(self) -> list[OrderItem]:
        items = []
        while True:
            item = OrderItem(self.expression(), pos=self.now.pos)
            item.pos = item.value.pos
            if self.take("DESC"):
                item.descending = True
            else:
                self.take("ASC")
            if self.take("NULLS", "FIRST"):
                item.nulls_first = True
            else:
                self.take("NULLS", "LAST")
            items.append(item)
            if not self.take(","):
                return items

    # --- expressions ---

    def expressions(self) -> list[Expression]:
        values = [self.expression()]
        while self.take(","):
            values.append(self.expression())
        return values

    def expression(self, lowest: int = 0) -> Expression:
        """Read a value, then keep taking operators that hold tighter than `lowest`."""
        left = self.prefix()
        while True:
            token = self.now
            op = token.upper or (token.text if token.kind == "symbol" else "")
            level = PRECEDENCE.get(op, 0)
            if op == "NOT" and self.peek().upper not in ("IN", "LIKE", "ILIKE", "BETWEEN"):
                level = 0
            if level <= lowest:
                return left
            self.at += 1
            left = self.infix(left, op, level, token.pos)

    def infix(self, left: Expression, op: str, level: int, pos: int) -> Expression:
        if op == "NOT":
            token = self.now
            self.at += 1
            positive = self.infix(left, token.upper, level, pos)
            return Operator("NOT", [positive], pos=pos)
        if op == "::":
            return Cast(left, self.type_name(), pos=pos)
        if op == "IS":
            negated = self.take("NOT")
            result: Expression
            if self.take("NULL"):
                result = Operator("IS NULL", [left], pos=pos)
            elif self.take("DISTINCT", "FROM"):
                result = Operator("IS SAME", [left, self.expression(level)], pos=pos)
                negated = not negated
            elif self.is_next("TRUE", "FALSE"):
                wanted = Literal(self.now.upper == "TRUE", pos=self.now.pos)
                self.at += 1
                result = Operator("IS SAME", [left, wanted], pos=pos)
            else:
                raise self.unexpected("NULL, TRUE, FALSE or DISTINCT FROM after IS")
            return Operator("NOT", [result], pos=pos) if negated else result
        if op == "BETWEEN":
            low = self.expression(level)
            self.expect("AND")
            high = self.expression(level)
            sides: list[Expression] = [
                Operator(">=", [left, low], pos=pos),
                Operator("<=", [left, high], pos=pos),
            ]
            return Operator("AND", sides, pos=pos)
        if op == "IN":
            self.expect("(")
            if self.is_next("SELECT", "WITH"):
                query = self.query()
                self.expect(")")
                return Subquery("in", query, left, pos=pos)
            items = self.expressions()
            self.expect(")")
            return InList(left, items, pos=pos)
        if op == "!=":
            op = "<>"
        return Operator(op, [left, self.expression(level)], pos=pos)

    def prefix(self) -> Expression:
        token = self.now
        pos = token.pos
        self.at += 1
        if token.kind == "number":
            whole = token.text.isdigit()
            return Literal(int(token.text) if whole else float(token.text), pos=pos)
        if token.kind == "string":
            return Literal(token.text, pos=pos)
        if token.kind == "symbol":
            if token.text == "(":
                if self.is_next("SELECT", "WITH"):
                    query = self.query()
                    self.expect(")")
                    return Subquery("scalar", query, pos=pos)
                inner = self.expression()
                self.expect(")")
                return inner
            if token.text == "-":
                return Operator("NEGATE", [self.expression(SIGN)], pos=pos)
            if token.text == "+":
                return self.expression(SIGN)
        word = token.upper
        if word in ("NULL", "TRUE", "FALSE"):
            return Literal({"NULL": None, "TRUE": True, "FALSE": False}[word], pos=pos)
        if word == "NOT":
            return Operator("NOT", [self.expression(NOT)], pos=pos)
        if word == "CASE":
            return self.case(pos)
        if word == "CAST":
            self.expect("(")
            value = self.expression()
            self.expect("AS")
            kind = self.type_name()
            self.expect(")")
            return Cast(value, kind, pos=pos)
        if word == "EXISTS":
            self.expect("(")
            query = self.query()
            self.expect(")")
            return Subquery("exists", query, pos=pos)
        if word == "DATE" and self.now.kind == "string":
            self.at += 1
            return Cast(Literal(self.tokens[self.at - 1].text, pos=pos), "DATE", pos=pos)
        # LEFT and RIGHT are joins, but also functions.
        if word in ("LEFT", "RIGHT") and self.is_next("("):
            return self.call(token)
        self.at -= 1
        name = self.name("a value")
        if self.is_next("(") and token.kind == "word":
            return self.call(token)
        if self.take("."):
            return Name(self.name("a column"), name, pos=pos)
        return Name(name, pos=pos)

    def case(self, pos: int) -> Case:
        subject = None if self.is_next("WHEN") else self.expression()
        whens = []
        while self.take("WHEN"):
            test = self.expression()
            if subject is not None:  # CASE x WHEN 1 is short for CASE WHEN x = 1
                test = Operator("=", [subject, test], pos=test.pos)
            self.expect("THEN")
            whens.append((test, self.expression()))
        if not whens:
            raise self.unexpected("WHEN")
        default = self.expression() if self.take("ELSE") else None
        self.expect("END")
        return Case(whens, default, pos=pos)

    def type_name(self) -> str:
        name = self.name("a type")
        if name.upper() == "DOUBLE":
            self.take("PRECISION")
        if self.take("("):  # VARCHAR(20): the length is accepted and ignored, as in DuckDB
            if name.upper() in ("DECIMAL", "NUMERIC"):
                raise SqlError("DECIMAL(p, s) is not supported. Use DOUBLE", self.now.pos)
            self.whole_number("(")
            self.expect(")")
        return name

    def call(self, token: Token) -> Expression:
        self.expect("(")
        call = Call(token.text.lower(), [], pos=token.pos)
        if call.name == "extract":  # EXTRACT(YEAR FROM day) is the same as year(day)
            call.name = self.name("a part of a date").lower()
            self.expect("FROM")
            call.args = [self.expression()]
            self.expect(")")
            return call
        if self.is_next("*"):
            call.args = [Star(pos=self.now.pos)]
            self.at += 1
        elif not self.is_next(")"):
            call.distinct = self.take("DISTINCT")
            call.args = self.expressions()
            if self.take("ORDER", "BY"):
                call.order = self.order_items()
        self.expect(")")
        if self.take("FILTER", "("):
            self.expect("WHERE")
            call.filter = self.expression()
            self.expect(")")
        if self.is_next("OVER") and self.peek().text == "(":
            call.over = self.over()
        return call

    def over(self) -> Over:
        pos = self.now.pos
        self.expect("OVER", "(")
        over = Over([], [], None, pos=pos)
        if self.take("PARTITION", "BY"):
            over.partition = self.expressions()
        if self.take("ORDER", "BY"):
            over.order = self.order_items()
        if self.is_next("ROWS", "RANGE"):
            unit = self.now.upper
            self.at += 1
            if self.take("BETWEEN"):
                start = self.frame_edge(unit, "start")
                self.expect("AND")
                end = self.frame_edge(unit, "end")
            else:
                start, end = self.frame_edge(unit, "start"), 0
            over.frame = Frame(unit, start, end)
        self.expect(")")
        return over

    def frame_edge(self, unit: str, side: str) -> int | None:
        if self.take("UNBOUNDED"):
            self.expect("PRECEDING" if side == "start" else "FOLLOWING")
            return None
        if self.take("CURRENT", "ROW"):
            return 0
        if unit == "RANGE":
            raise SqlError("RANGE with a number is not supported. Use ROWS", self.now.pos)
        count = self.whole_number(unit)
        if self.take("PRECEDING"):
            return -count
        self.expect("FOLLOWING")
        return count
