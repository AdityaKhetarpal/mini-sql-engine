"""Make up queries that are valid but that nobody would think of writing."""

from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path
from random import Random

Columns = dict[str, list[str]]  # kind of value ("number", "whole", "text" or "day"): column names

A: Columns = {
    "number": ["n", "x", "k", "id"],
    "whole": ["n", "k", "id"],
    "text": ["s"],
    "day": ["d"],
}
B: Columns = {"number": ["m", "y", "k"], "whole": ["m", "k"], "text": ["t"], "day": ["e"]}
JOINED: Columns = {
    kind: [f"a.{c}" for c in A[kind]] + [f"b.{c}" for c in B[kind]] for kind in A
}  # fmt: skip
USING: Columns = {
    "number": ["n", "x", "id", "m", "y", "k"],
    "whole": ["n", "id", "m", "k"],
    "text": ["s", "t"],
    "day": ["d", "e"],
}


def write_tables(folder: Path, rnd: Random) -> None:
    """Two small tables with many ties and many NULLs, which is where mistakes hide."""

    def maybe(value: object) -> object:
        return "" if rnd.random() < 0.15 else value

    def day() -> date:
        return date(2023, 1, 1) + timedelta(rnd.randrange(700))

    a = [
        [
            i,
            maybe(rnd.randrange(8)),
            maybe(rnd.randrange(-20, 50)),
            maybe(rnd.randrange(-40, 80) / 4),
            maybe(rnd.choice(["ant", "Bee", "cat", "dog", "a_b", "50%"])),
            maybe(day()),
        ]
        for i in range(40)
    ]
    b = [
        [
            maybe(rnd.randrange(10)),
            maybe(rnd.randrange(-5, 30)),
            maybe(rnd.randrange(0, 40) / 8),
            maybe(rnd.choice(["ant", "cat", "eel", "x"])),
            maybe(day()),
        ]
        for _ in range(25)
    ]
    for name, header, rows in (("a", "id k n x s d", a), ("b", "k m y t e", b)):
        with (folder / f"{name}.csv").open("w", newline="") as file:
            csv.writer(file).writerows([header.split(), *rows])


class Maker:
    def __init__(self, rnd: Random) -> None:
        self.rnd = rnd
        self.c: Columns = A

    def one(self, *choices: str) -> str:
        return self.rnd.choice(choices)

    def col(self, *kinds: str) -> str:
        return self.rnd.choice([c for kind in kinds for c in self.c[kind]])

    def number(self, depth: int = 2) -> str:
        rnd = self.rnd
        if depth == 0 or rnd.random() < 0.5:
            return self.col("number")
        a, b = self.number(depth - 1), self.number(depth - 1)
        return self.one(
            str(rnd.randrange(-9, 20)),
            f"({a} {self.one('+', '-', '*')} {b})",
            f"({a} / nullif({b}, 0))",
            f"({self.col('whole')} {self.one('%', '//')} {self.one('3', '-4', '7')})",
            f"abs({a})",
            f"coalesce({a}, {b})",
            f"CASE WHEN {self.test(depth - 1)} THEN {a} ELSE {b} END",
            f"round({a}, 1)",
            f"{self.one('greatest', 'least')}({a}, {b})",
            f"length({self.col('text')})",
            f"{self.one('year', 'month', 'dayofweek', 'week', 'quarter')}({self.col('day')})",
        )

    def text(self) -> str:
        c = self.col("text")
        return self.one(
            c,
            c,
            f"upper({c})",
            f"({c} || '-' || {self.col('whole')})",
            f"substr({c}, {self.one('1', '2', '-2', '0')}, {self.one('1', '2')})",
            f"replace({c}, 'a', 'zz')",
            f"coalesce({c}, 'none')",
            f"nullif({c}, 'cat')",
        )

    def test(self, depth: int = 2) -> str:
        whole, low, high = self.col("whole"), self.rnd.randrange(-5, 5), self.rnd.randrange(5, 20)
        if depth and self.rnd.random() < 0.3:
            a, b = self.test(depth - 1), self.test(depth - 1)
            return self.one(f"({a} AND {b})", f"({a} OR {b})", f"NOT {a}")
        small = min(depth, 1)
        same = f"SELECT 1 FROM b z WHERE z.k = {whole}"
        return self.one(
            f"{self.number(small)} {self.one('=', '<>', '<=', '>=')} {self.number(small)}",
            f"{self.number(small)} {self.one('<', '>')} {self.number(small)}",
            f"{self.col('text')} {self.one('LIKE', 'ILIKE', 'NOT LIKE')}"
            f" '{self.one('%a%', '_e%', 'ANT', 'c%')}'",
            f"{self.col('number', 'text')} IS {self.one('', 'NOT ')}NULL",
            f"{whole} {self.one('', 'NOT ')}IN ({low}, {high}{self.one('', ', NULL')})",
            f"{self.col('number')} BETWEEN {low} AND {high}",
            f"{self.col('day')} {self.one('<', '>=')} '2024-0{self.rnd.randrange(1, 9)}-01'",
            f"{whole} IS {self.one('', 'NOT ')}DISTINCT FROM {self.col('whole')}",
            f"{whole} {self.one('', 'NOT ')}IN (SELECT {self.one('k', 'm')} FROM b"
            f"{self.one('', ' WHERE m > 5', ' WHERE k IS NOT NULL')})",
            f"{self.one('', 'NOT ')}EXISTS ({same}{self.one('', f' AND z.m > {whole}')})",
            f"{self.col('number')} > (SELECT {self.one('avg', 'min', 'max', 'count')}(m)"
            f" FROM b z WHERE z.k = {whole})",
            f"{self.col('text')} {self.one('=', '<', '>')} {self.col('text')}",
        )

    def source(self) -> str:
        join = self.one("JOIN", "LEFT JOIN", "RIGHT JOIN", "FULL JOIN")
        on = self.one(
            "a.k = b.k",
            "a.s = b.t",
            "a.k = b.k AND a.n > b.m",
            "a.k = b.k AND b.m > 3",
            "a.k = b.k AND a.n > 3",
            "a.n = b.m AND a.k = b.k",
        )
        grouped = (
            "(SELECT k, sum(n) AS n, count(*) AS id, avg(x) AS x, max(s) AS s, min(d) AS d"
            " FROM a GROUP BY k) q"
        )
        source, self.c = self.rnd.choice(
            [
                ("a", A),
                ("a", A),
                (f"a {join} b ON {on}", JOINED),
                (f"a {join} b ON {on}", JOINED),
                ("a, b", JOINED),
                (f"a {join} b USING (k)", USING),
                (grouped, A),
            ]
        )
        return source

    def aggregate(self) -> str:
        c, text = self.col("number"), self.col("text")
        return self.one(
            "count(*)",
            f"count({c})",
            f"count(DISTINCT {text})",
            f"sum({self.number(1)})",
            f"avg({self.number(1)})",
            f"min({self.col('number', 'text', 'day')})",
            f"max({self.text()})",
            f"stddev({self.number(1)})",
            f"median({c})",
            f"sum({c}) FILTER (WHERE {self.test(0)})",
            f"sum(DISTINCT {self.col('whole')})",
            f"string_agg(DISTINCT {text}, '/' ORDER BY {text})",
        )

    def window(self) -> str:
        """Every ORDER BY ends with id, so that the answer does not depend on how ties fall."""
        split = self.one(
            "", f"PARTITION BY {self.col('whole')}", f"PARTITION BY {self.col('text')}"
        )
        loose = f"ORDER BY {self.col('number')} {self.one('', 'DESC', 'NULLS FIRST')}"
        exact = f"{loose}, id"
        frame = self.one(
            "",
            "ROWS BETWEEN 2 PRECEDING AND CURRENT ROW",
            "ROWS UNBOUNDED PRECEDING",
            "ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING",
            "ROWS BETWEEN 1 FOLLOWING AND 3 FOLLOWING",
            "RANGE BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING",
        )
        c = self.col("number")
        plain = self.one("rank()", "dense_rank()", "percent_rank()", "cume_dist()", f"sum({c})")
        strict = self.one("row_number()", "ntile(3)", f"lag({c})", f"lead({c}, 2, 0)")
        framed = f"{self.one('sum', 'avg', 'max', 'count', 'first_value', 'last_value')}({c})"
        return self.one(
            f"{plain} OVER ({split} {loose})",
            f"{strict} OVER ({split} {exact})",
            f"{framed} OVER ({split} {exact} {frame})",
            f"{framed} OVER ({split} {exact} {frame})",
        )

    def query(self) -> tuple[str, bool]:
        """A query, and whether its ORDER BY fixes the order of the rows."""
        kind = self.rnd.choices(["select", "group", "window", "set"], [35, 35, 20, 10])[0]
        if kind == "set":
            self.c = A
            sides = [
                f"SELECT {self.one('k', 'n', 'id')}, s FROM a WHERE {self.test(1)}"
                for _ in range(2)
            ]
            op = self.one("UNION", "INTERSECT", "EXCEPT") + self.one("", " ALL")
            return f"{sides[0]} {op} {sides[1]}", False
        if kind == "window":
            self.c = A
            calls = ", ".join(self.window() for _ in range(self.rnd.randrange(1, 3)))
            return f"SELECT id, {calls} FROM a WHERE {self.test()}", False
        source = self.source()
        where = f" WHERE {self.test()}" if self.rnd.random() < 0.6 else ""
        if kind == "group":
            keys = [
                self.one(self.col("whole"), self.text(), f"year({self.col('day')})")
                for _ in range(self.rnd.randrange(3))
            ]
            values = keys + [self.aggregate() for _ in range(self.rnd.randrange(1, 3))]
            sql = f"SELECT {', '.join(values)} FROM {source}{where}"
            if keys:
                sql += f" GROUP BY {', '.join(keys)}"
            if self.rnd.random() < 0.3:
                sql += f" HAVING count(*) > {self.rnd.randrange(3)}"
                sql += f" AND {keys[0]} IS NOT NULL" if keys and self.rnd.random() < 0.5 else ""
            return sql, False
        values = [
            self.one(self.number(), self.text(), self.test())
            for _ in range(self.rnd.randrange(1, 4))
        ]
        sql = f"SELECT {self.one('', 'DISTINCT ')}{', '.join(values)} FROM {source}{where}"
        if self.rnd.random() < 0.6:
            return sql, False
        keys = [f"{i + 1}{self.one('', ' DESC', ' NULLS FIRST')}" for i in range(len(values))]
        return (
            f"{sql} ORDER BY {', '.join(keys)}{self.one('', ' LIMIT 7', ' LIMIT 5 OFFSET 3')}",
            True,
        )
