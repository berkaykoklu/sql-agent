import json
import sqlite3

import pytest
from test_agent import FakeClient, call, reply
from test_postgres import PG_URL
from test_postgres import pytestmark as postgres_only

from sqlagent.agent import agent
from sqlagent.catalog import shown_values
from sqlagent.db import Database

CATALOG = {"open": "all", "rows": "hidden", "tables": {"staff": {"description": "one row per person", "values": ["state"]}}}
QUERIES = [
    "SELECT * FROM staff", "SELECT name FROM staff WHERE pay > 9000", "SELECT max(pay) AS top FROM staff", "SELECT group_concat(name) FROM staff",
    # errors that repeat a value
    "SELECT json_extract('{}', name) FROM staff", "SELECT json_extract(name, '$.x') FROM staff", "SELECT CAST(name AS integer) FROM staff",
    "SELECT abs(-9223372036854775807 - length(name)) FROM staff",
    # an exact number of rows is a value too
    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < (SELECT max(pay) FROM staff)) SELECT i FROM n",
    "SELECT * FROM staff WHERE name = 'x", "SELECT missing FROM staff"]
SECRETS = ["Ada", "Lovelace", "Grace", "9107", "9,107", "4203"]


@pytest.fixture
def db(tmp_path):
    with sqlite3.connect(tmp_path / "s.sqlite") as conn:
        conn.execute("CREATE TABLE staff (id INTEGER PRIMARY KEY, name TEXT, pay INTEGER, state TEXT, gone TEXT)")
        conn.executemany("INSERT INTO staff VALUES (?,?,?,?,NULL)", [(1, "Ada Lovelace", 9107, "A"), (2, "Grace", 4203, "L"), (3, "Grace", 4203, "A")])
    conn.close()
    return Database.sqlite(tmp_path / "s.sqlite", CATALOG)


def test_no_message_to_the_model_holds_a_value(db):
    calls = [call("run_sql", {"query": q}, id=f"q{i}") for i, q in enumerate(QUERIES)]
    calls += [call("column_values", {"table": "staff", "column": c} | s, id=f"{c}{len(s)}") for c in ("name", "pay") for s in ({}, {"search": "a"}, {"search": "0"})]
    calls += [call("describe_table", {"table": "staff"}, id="d")]
    client = FakeClient([reply(tool_calls=calls), reply("<sql>SELECT name FROM staff</sql>")])
    assert agent(client, "Who earns the most?", "", db).sql == "SELECT name FROM staff"
    sent = json.dumps([c["messages"] for c in client.calls], default=str)
    assert "The values of the rows are hidden" in sent and "more than 20 rows" in sent
    assert [s for s in SECRETS if s in sent] == []
    assert db.fetch("SELECT name FROM staff WHERE id = 1")[1] == [["Ada Lovelace"]]  # the person sees the result


def test_the_model_learns_the_shape_and_its_own_errors(db):
    assert db.run("SELECT name, pay, gone FROM staff") == "2 to 20 rows, the values are hidden. Columns: name; pay; gone"
    assert db.run("SELECT 1 FROM staff WHERE id = 9") == "(0 rows)"
    assert db.run("SELECT count(*) AS n FROM staff").startswith("1 row, ")
    assert "no such column: missing" in db.run("SELECT missing FROM staff")
    assert "correct SQL" in db.run("SELECT json_extract('{}', name) FROM staff")


def test_a_search_only_says_yes_or_no(db):
    assert "written exactly" in db.column_values("staff", "name", "Grace")
    assert "some values contain it" in db.column_values("staff", "name", "love")
    assert "no value of staff.name contains 'Lovelase'" in db.column_values("staff", "name", "Lovelase")
    assert "hidden" in db.column_values("staff", "name")
    assert "'A' (2)" in db.column_values("staff", "state")  # the company allows the values of this column


def test_a_wrong_setting_is_an_error():
    assert shown_values({}) is None
    with pytest.raises(ValueError, match='only "hidden" or "visible"'):
        shown_values({"rows": "hiden"})
    with pytest.raises(ValueError, match="unknown catalog key"):
        shown_values({"row": "hidden"})


@postgres_only
@pytest.mark.parametrize("query", [
    "SELECT gender::int FROM client", "SELECT ('x' || gender)::regclass FROM client", "SELECT query_to_xml('SELECT secret_' || gender, true, true, '') FROM client",
    "SELECT * FROM client",
    # the planner runs these functions, also for an EXPLAIN
    "SELECT 1 FROM client WHERE client_id = (table_to_xml('client'::regclass, true, false, '')::text)::int",
    "SELECT 1 FROM client WHERE client_id = nullif(1, (table_to_xml('client'::regclass, true, false, '')::text)::regtype::oid::int)"])
def test_an_error_of_postgresql_holds_no_value(query):
    db = Database(PG_URL, {"open": "all", "rows": "hidden"})
    assert db.fetch("SELECT gender FROM client")[1]
    text = db.run(query)
    assert "hidden" in text or "correct SQL" in text, text


def test_the_shape_is_the_same_for_each_value(db):
    def shape(least):
        return db.run(f"SELECT CASE WHEN max(pay) > {least} THEN 1 END AS a, CASE WHEN max(pay) > {least} THEN 1 ELSE 'x' END AS b FROM staff")
    assert shape(9000) == shape(10000)


def test_the_model_sees_only_the_agreed_values(db, tmp_path):
    agreed = Database.sqlite(tmp_path / "s.sqlite", CATALOG | {"tables": {"staff": {"values": {"state": ["A"], "name": ["Zoe"]}}}})
    assert "'A' (2)" in agreed.column_values("staff", "state") and "'L'" not in agreed.column_values("staff", "state")
    assert "hidden" in agreed.column_values("staff", "name") and "has the value 'Grace'" in agreed.column_values("staff", "name", "Grace")
    assert "'L'" not in agreed.column_values("staff", "state", "l").replace("has the value 'L'", "")


def test_a_list_of_values_needs_hidden_rows():
    for rows in ({}, {"rows": "visible"}):
        with pytest.raises(ValueError, match='needs "rows": "hidden"'):
            shown_values(rows | {"tables": {"staff": {"values": ["state"]}}})


def test_two_names_that_differ_only_in_capitals(tmp_path):
    with sqlite3.connect(tmp_path / "c.sqlite") as conn:  # SQLite ignores capitals only for the letters A to Z
        conn.execute('CREATE TABLE t (id INTEGER PRIMARY KEY, "ücret" TEXT, "Ücret" TEXT)')
        conn.executemany("INSERT INTO t VALUES (?, 'S', 'secret')", [(i,) for i in range(5)])
    conn.close()
    db = Database.sqlite(tmp_path / "c.sqlite", {"open": "all", "rows": "hidden", "tables": {"t": {"values": ["ücret"]}}})
    assert "'S' (5)" in db.column_values("t", "ücret") and "hidden" in db.column_values("t", "Ücret")
