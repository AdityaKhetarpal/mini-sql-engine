"""What DuckDB cannot check: messages, plans, files and the command."""

from __future__ import annotations

from pathlib import Path

import pytest

from minisql import Database, SqlError
from minisql.cli import main
from minisql.functions import ALIASES, FUNCTIONS
from minisql.table import read_csv


@pytest.fixture
def db(tmp_path: Path) -> Database:
    (tmp_path / "runs.csv").write_text(
        "id,team,runs,day,name\n"
        "1,A,10,2024-01-01,Asha\n"
        '2,A,20,2024-01-02,"Bose, B"\n'
        "3,B,,2024-02-01,\n"
        "4,B,7,,Devi\n",
        encoding="utf-8",
    )
    (tmp_path / "teams.csv").write_text("team,city\nA,Pune\nB,Delhi\nC,Goa\n", encoding="utf-8")
    return Database(tmp_path)


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("SELECT nme FROM runs", "No column nme. Did you mean name?"),
        ("SELECT r.nme FROM runs r", "No column r.nme. Did you mean name?"),
        ("SELECT x.id FROM runs r", "No table x here."),
        ("SELECT * FROM run", "No table run: there is no run.csv. Did you mean runs?"),
        ("SELECT team FROM runs JOIN teams ON id = 1", "team is in more than one table."),
        ("SELECT * FROM runs JOIN runs ON TRUE", "runs is here twice."),
        ("SELECT uper(name) FROM runs", "No function uper. Did you mean upper?"),
        ("SELECT team, runs FROM runs GROUP BY team", "runs is not in GROUP BY"),
        ("SELECT team FROM runs WHERE count(*) > 1", "Use HAVING to filter groups"),
        ("SELECT sum(max(runs)) FROM runs", "Work out the inner one in a subquery first"),
        ("SELECT id FROM runs WHERE rank() OVER (ORDER BY id) = 1", "Use QUALIFY"),
        ("SELECT rank() FROM runs", "rank needs OVER"),
        ("SELECT day = 1 FROM runs", "Cannot compare DATE with BIGINT"),
        ("SELECT name + 1 FROM runs", "+ needs numbers, but this is VARCHAR"),
        ("SELECT id FROM runs WHERE runs", "WHERE needs true or false, but this is BIGINT"),
        ("SELECT CASE WHEN TRUE THEN 1 ELSE day END FROM runs", "CASE mixes BIGINT and DATE"),
        ("SELECT CAST(name AS INT) FROM runs", "Cannot read 'Asha' as BIGINT"),
        ("SELECT * FROM runs WHERE day > '2024-13-01'", "Cannot read '2024-13-01' as DATE"),
        ("SELECT (SELECT id FROM runs)", "returned more than one row"),
        ("SELECT id IN (SELECT id, team FROM runs) FROM runs", "has to give one column"),
        ("SELECT 1 UNION SELECT 1, 2", "the same number of columns"),
        ("SELECT id // 0 FROM runs", "Division by zero"),
        ("SELECT DISTINCT team FROM runs ORDER BY id", "ORDER BY can only use what is in SELECT"),
        ("SELECT id FROM runs ORDER BY 2", "ORDER BY 2 is not a column of SELECT, which has 1"),
        ("SELECT round() FROM runs", "round takes 1 to 2 arguments, not 0"),
        ("SELECT id FROM runs LIMIT x", "Expected a whole number after LIMIT, but found 'x'"),
        ("SELECT id FROM", "Expected a table, but the query ends here"),
        ("SELECT id FROM runs WHERE", "Expected a value, but the query ends here"),
        ("SELECT id FROM runs extra words", "Expected the end of the query, but found 'words'"),
        ("SELECT 'open", "is never closed"),
        ("SELECT id ? 2", "Unexpected character '?'"),
        ("DELETE FROM runs", "Expected SELECT, but found 'DELETE'"),
        ("WITH RECURSIVE t AS (SELECT 1) SELECT * FROM t", "WITH RECURSIVE is not supported"),
    ],
)
def test_mistakes_are_explained(db: Database, sql: str, message: str) -> None:
    with pytest.raises(SqlError) as error:
        db.query(sql)
    assert message in error.value.message


def test_a_message_points_at_the_place(db: Database) -> None:
    sql = "SELECT id,\n  nme\nFROM runs"
    with pytest.raises(SqlError) as error:
        db.query(sql)
    assert error.value.pretty(sql).splitlines()[-2:] == ["line 2:   nme", "          ^"]


def test_filters_move_below_joins_and_unused_columns_are_not_read(db: Database) -> None:
    plan = db.query(
        "SELECT city FROM runs r JOIN teams t ON r.team = t.team WHERE runs > 5 AND city <> 'Goa'"
    ).explain()
    assert plan.splitlines() == [
        "SELECT t.city  [3 rows]",
        "  HASH JOIN ON r.team = t.team  [3 rows]",
        "    FILTER r.runs > 5  [3 rows]",
        "      READ runs (2 of 5 columns: team, runs)  [4 rows]",
        "    FILTER t.city <> 'Goa'  [2 rows]",
        "      READ teams (2 of 2 columns: team, city)  [3 rows]",
    ]


def test_a_comma_and_where_become_a_hash_join(db: Database) -> None:
    plan = db.query("SELECT 1 FROM runs r, teams t WHERE r.team = t.team").explain()
    assert "HASH JOIN ON r.team = t.team" in plan


def test_a_filter_on_a_group_key_runs_before_grouping(db: Database) -> None:
    plan = db.query("SELECT team, count(*) FROM runs GROUP BY team HAVING team = 'A'").explain()
    assert plan.index("GROUP BY") < plan.index("FILTER")


def test_limit_stops_reading_early(db: Database) -> None:
    assert db.query("SELECT id FROM runs LIMIT 1").explain().endswith("[1 row]")


def test_a_subquery_runs_once_for_each_outer_value(db: Database) -> None:
    plan = db.query(
        "SELECT id FROM runs a WHERE runs = (SELECT max(runs) FROM runs b WHERE b.team = a.team)"
    ).explain()
    assert "SUBQUERY, ran 2 times" in plan
    assert "LOOK UP team = outer team" in plan


def test_a_with_query_used_twice_runs_once(db: Database) -> None:
    result = db.query("WITH t AS (SELECT team FROM runs) SELECT * FROM t a JOIN t b USING (team)")
    assert len(result.rows) == 8
    assert "already worked out above" in result.explain()


def test_types_come_from_the_whole_column() -> None:
    lines = ["a,b,c,d,e,f", "1,1,2024-01-01,true,007,1_000", "2,2.5,2024-02-30,FALSE,8,2", ",,,,,"]
    table = read_csv("t", lines)
    assert table.types == ["BIGINT", "DOUBLE", "VARCHAR", "BOOLEAN", "BIGINT", "VARCHAR"]
    assert table.column(1) == [1.0, 2.5, None]
    assert table.column(3) == [True, False, None]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "is empty"),
        ("a,b\n1\n", "line 2: 1 values, but there are 2 columns"),
        ("a,A\n1,2\n", "two columns called"),
    ],
)
def test_broken_files_are_explained(text: str, message: str) -> None:
    with pytest.raises(SqlError, match=message):
        read_csv("t", text.splitlines())


def test_a_table_with_no_rows() -> None:
    db = Database(tables={"t": read_csv("t", ["a,b"])})
    assert db.query("SELECT a, b FROM t").rows == []
    assert db.query("SELECT count(*), max(a) FROM t").rows == [(0, None)]


def test_function_aliases_exist() -> None:
    from minisql.aggregates import AGGREGATES

    assert all(name in FUNCTIONS or name in AGGREGATES for name in ALIASES.values())


def test_the_command_prints_a_table(db: Database, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["SELECT id, name FROM runs ORDER BY id LIMIT 2", "-d", str(db.folder)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "id  name",
        "--  -------",
        " 1  Asha",
        " 2  Bose, B",
        "(2 rows)",
    ]


def test_the_command_prints_csv(db: Database, capsys: pytest.CaptureFixture[str]) -> None:
    sql = "SELECT name, runs FROM runs WHERE id IN (2, 3) ORDER BY id"
    assert main([sql, "-d", str(db.folder), "--csv"]) == 0
    assert capsys.readouterr().out == 'name,runs\n"Bose, B",20\n,\n'


def test_the_command_fails_with_a_message(db: Database, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["SELECT nope FROM runs", "-d", str(db.folder)]) == 1
    assert "No column nope" in capsys.readouterr().err
