# Mini SQL Engine

A SQL engine written from scratch in plain Python. It reads a query and runs it over CSV files, with
its own parser, joins, grouping, sorting and window functions. It uses no database and no pandas, and
installs nothing else.

**[Try it in your browser](https://mini-sql-engine-ak.vercel.app)** · [The 100 queries](tests/queries)

It gives the same answers as [DuckDB](https://duckdb.org) on 100 queries over three IPL seasons, and
on thousands of random queries that the tests make up.

## Use it

You need Python 3.11 or newer.

```sh
git clone https://github.com/AdityaKhetarpal/mini-sql-engine
cd mini-sql-engine
pip install .
minisql --data data "SELECT season, count(*) AS matches FROM matches GROUP BY season"
```

Every CSV file in the folder is a table. Leave the query out to type several, one after another. From
Python:

```python
from minisql import Database

result = Database("data").query("SELECT DISTINCT city FROM matches ORDER BY city")
print(result.columns, result.rows)
```

## How a query runs

| Step | File | What it does |
|---|---|---|
| 1 | [`lexer.py`](src/minisql/lexer.py) | Cuts the text into words, numbers and symbols |
| 2 | [`parser.py`](src/minisql/parser.py) | Builds a tree from them |
| 3 | [`binder.py`](src/minisql/binder.py) | Checks names and types against the CSV files, and makes a plan |
| 4 | [`optimizer.py`](src/minisql/optimizer.py) | Filters early, and drops columns nobody needs |
| 5 | [`plan.py`](src/minisql/plan.py) | Runs the plan: read, filter, join, group, sort |

Each step of the plan is a Python generator that asks the step below for one row at a time.
`--explain` shows the plan and how many rows came out of each step:

```
$ minisql --data data --explain "SELECT batter, sum(runs_off_bat) AS runs
    FROM deliveries JOIN matches USING (match_id)
    WHERE season = 2026 GROUP BY batter ORDER BY runs DESC LIMIT 3"
batter           runs
---------------  ----
V Suryavanshi     776
Shubman Gill      732
B Sai Sudharsan   722
(3 rows)

LIMIT 3  [3 rows]
  SORT BY runs DESC  [3 rows]
    SELECT deliveries.batter, sum(deliveries.runs_off_bat)  [176 rows]
      GROUP BY deliveries.batter: sum(deliveries.runs_off_bat)  [176 rows]
        HASH JOIN ON deliveries.match_id = matches.match_id  [17,527 rows]
          READ deliveries (3 of 16 columns: match_id, batter, runs_off_bat)  [51,915 rows]
          FILTER matches.season = 2026  [74 rows]
            READ matches (2 of 15 columns: match_id, season)  [219 rows]
```

Read it from the bottom. The filter on `season` runs before the join, although the query asks for it
after, so the join looks up balls in 74 matches and not 219.

- **Join:** the right table goes into a dictionary by its join key, and each left row is looked up in
  it. Without an `=` to use as a key, every pair of rows is tried.
- **Group:** a dictionary from key to running totals. Only the totals are kept, not the rows.
- **Sort:** once for each key, last key first. Python's built-in sort does the comparing, and because
  it keeps ties in order, the earlier sorts decide them.
- **Subqueries:** one that uses the outer row runs once for each different value and remembers it.

## What it understands

- `SELECT`, `DISTINCT`, `WHERE`, `GROUP BY`, `HAVING`, `QUALIFY`, `ORDER BY`, `LIMIT`, `OFFSET`
- `INNER`, `LEFT`, `RIGHT`, `FULL` and `CROSS` joins, with `ON` or `USING`
- Subqueries as a value, in `FROM`, and with `IN` and `EXISTS`; `WITH`
- `UNION`, `INTERSECT` and `EXCEPT`, with or without `ALL`
- `CASE`, `CAST`, `LIKE`, `BETWEEN`, `IN` and three-valued logic for `NULL`
- 14 aggregates, with `DISTINCT` and `FILTER`, and window functions with `ROWS` frames
- Whole numbers, decimals, text, dates, and true or false, worked out from the CSV file

Mistakes point at the place and suggest a fix:

```
No column bater. Did you mean batter?

line 1: SELECT bater FROM deliveries
               ^
```

## How it is checked

`pytest` runs each query here and in DuckDB, and compares every value. If the query has `ORDER BY`, the
order of the rows has to match too.

- **100 written queries** in [`tests/queries`](tests/queries), in ten groups from simple filters to
  points tables and winning streaks.
- **1,000 random queries** over small tables full of ties and NULLs. Set `RANDOM_QUERIES=16000` for a
  longer run. These found a rounding mistake that the 100 did not: `round(1.65, 1)` has to be 1.6,
  because 1.65 is stored as 1.6499999.

## Where it differs from DuckDB

- It is slower: about 6 times on the 100 queries (1.4 seconds against 0.2, once the files are read).
  DuckDB works on whole columns in compiled
  code, and this works on one row at a time in Python.
- It keeps the tables in memory, so it suits files of up to a few hundred thousand rows.
- Dividing by zero is an error. In DuckDB, `1 / 0` is infinity.
- `0.1 + 0.2 = 0.3` is false, because decimals are ordinary Python floats. DuckDB has exact decimals.
- There are no times of day, so `date_trunc` gives a date and not a timestamp.
- It only reads. There is no `INSERT` or `CREATE TABLE`, and no `WITH RECURSIVE` or `LATERAL`.

## The data

`data/` has the Indian Premier League seasons of 2024, 2025 and 2026: 219 matches, 5,241 squad entries
and 51,915 balls. It comes from [Cricsheet](https://cricsheet.org), under the
[Open Data Commons Attribution License](https://opendatacommons.org/licenses/by/1-0/).
`scripts/build_tables.py` makes the three files from Cricsheet's download.

The code is under the MIT licence.
