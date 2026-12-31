"""The main promise: the same answers as DuckDB."""

from __future__ import annotations

import json
import os
from pathlib import Path
from random import Random

import duckdb
import pytest

from compare import DATA, Question, connect, difference, questions
from minisql import Database
from random_queries import Maker, write_tables

ALL = list(questions())
RANDOM_QUERIES = int(os.environ.get("RANDOM_QUERIES", "1000"))


@pytest.fixture(scope="module")
def cricket() -> tuple[Database, duckdb.DuckDBPyConnection]:
    return Database(DATA), connect()


def test_there_are_100_different_queries() -> None:
    assert len(ALL) == 100
    assert len({q.sql for q in ALL}) == 100
    assert len({q.title for q in ALL}) == 100


@pytest.mark.parametrize("question", ALL, ids=lambda q: q.title)
def test_same_answer(
    cricket: tuple[Database, duckdb.DuckDBPyConnection], question: Question
) -> None:
    assert difference(*cricket, question.sql, question.ordered) is None


@pytest.mark.parametrize("seed", range(8))
def test_same_answer_to_random_queries(tmp_path: Path, seed: int) -> None:
    rnd = Random(seed)
    write_tables(tmp_path, rnd)
    db, con, maker = Database(tmp_path), connect(tmp_path), Maker(rnd)
    for _ in range(RANDOM_QUERIES // 8):
        sql, ordered = maker.query()
        assert difference(db, con, sql, ordered) is None, sql


def test_the_website_has_the_same_100_queries() -> None:
    """If this fails, run scripts/save_answers.py."""
    saved = json.loads((DATA.parent / "site" / "answers.json").read_text(encoding="utf-8"))
    assert [(q["title"], q["sql"]) for q in saved] == [(q.title, q.sql) for q in ALL]
