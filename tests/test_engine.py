"""Checks for the read-only guards and the repair loop. Run with: pytest -q"""

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import engine  # noqa: E402
from data import build_database  # noqa: E402


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    path = build_database(tmp_path_factory.mktemp("db") / "sample.db")
    c = engine.open_readonly(path)
    yield c
    c.close()


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders",
    "DROP TABLE orders",
    "UPDATE products SET unit_price = 0",
    "SELECT 1; DROP TABLE orders",
    "PRAGMA table_info(orders)",
    "ATTACH DATABASE 'x.db' AS x",
])
def test_check_sql_rejects_non_select(sql):
    with pytest.raises(engine.UnsafeSQL):
        engine.check_sql(sql)


def test_check_sql_accepts_select_and_cte():
    assert engine.check_sql("SELECT 1;") == "SELECT 1"
    assert engine.check_sql("-- note\nWITH t AS (SELECT 1 AS x) SELECT x FROM t").startswith("WITH")


def test_authorizer_blocks_writes_even_inside_a_select(conn):
    # A write hidden in a CTE gets past the keyword check but not the database.
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("WITH x AS (SELECT 1) INSERT INTO regions VALUES (9, 'Nowhere')")


def test_database_is_read_only(conn):
    conn.set_authorizer(None)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO regions VALUES (9, 'Nowhere')")
    finally:
        conn.set_authorizer(engine._reader_authorizer)


def test_run_sql_caps_rows(conn):
    cols, rows, truncated = engine.run_sql(conn, "SELECT * FROM order_items", max_rows=10)
    assert len(rows) == 10 and truncated and cols[0] == "order_id"


def test_run_sql_times_out(conn):
    slow = ("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) "
            "SELECT COUNT(*) FROM n")
    with pytest.raises(sqlite3.OperationalError, match="stopped"):
        engine.run_sql(conn, slow, timeout_s=0.3)


def test_extract_sql():
    assert engine.extract_sql("Here:\n```sql\nSELECT 1\n```") == "SELECT 1"
    assert engine.extract_sql("SELECT 2") == "SELECT 2"


def test_repair_loop(conn, monkeypatch):
    replies = iter([
        "```sql\nSELECT region FROM regions\n```",          # wrong column
        "```sql\nSELECT region_name FROM regions\n```",     # fixed
        "There are four regions: East, North, South and West.",
    ])
    monkeypatch.setattr(engine, "chat", lambda *a, **k: next(replies))
    res = engine.ask("List the regions", conn, "schema", engine.Settings("k", "m"))
    assert res.repairs == 1 and len(res.rows) == 4 and not res.error
    assert [s.title for s in res.steps] == ["Write the SQL", "Fix the query", "Run the fixed query", "Write the answer"]


def test_blocked_query_stops(conn, monkeypatch):
    monkeypatch.setattr(engine, "chat", lambda *a, **k: "```sql\nDELETE FROM orders\n```")
    res = engine.ask("Delete everything", conn, "schema", engine.Settings("k", "m"))
    assert "blocked" in res.error and not res.rows


def test_cannot_answer(conn, monkeypatch):
    monkeypatch.setattr(engine, "chat", lambda *a, **k: "CANNOT_ANSWER: there is no weather data")
    res = engine.ask("Was it raining?", conn, "schema", engine.Settings("k", "m"))
    assert res.cannot_answer == "there is no weather data" and not res.sql


def test_results_match_rules(conn):
    import evaluation
    ref = [("East", 10.0), ("West", 20.0)]
    assert evaluation.results_match(ref, [(20.4, "West", 1), (10.0, "east", 2)])   # column order, case, rounding, extra column
    assert not evaluation.results_match(ref, [("East", 10.0)])                       # missing row
    assert not evaluation.results_match(ref, [("East", 11.5), ("West", 20.0)])       # wrong value
    assert not evaluation.results_match(ref, list(reversed(ref)), ordered=True)      # ranking order matters
    assert evaluation.results_match([], [])


def test_reference_queries_run(conn):
    import evaluation
    for q in evaluation.load_questions():
        cols, rows, _ = engine.run_sql(conn, q["sql"])
        assert rows, q["id"]


def test_why_different():
    import evaluation
    ref = [("East", 10.0), ("West", 20.0)]
    assert evaluation.why_different(ref, [("East", 10.0)]) == "returned 1 rows, expected 2"
    assert evaluation.why_different(ref, [("East", 12.0), ("West", 20.0)]) == "values differ from the reference"
    assert evaluation.why_different(ref, list(reversed(ref))) == "right values, wrong order"
