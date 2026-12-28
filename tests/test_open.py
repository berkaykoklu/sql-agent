"""The allow list: with "open" in the catalog, the model gets nothing from a column that the list does not name."""
import json
import sqlite3
import sys

import pytest
from test_agent import FakeClient, call, reply

from sqlagent import catalog as cat
from sqlagent import cli
from sqlagent.agent import agent
from sqlagent.db import Database, QueryError

SECRETS = ["SECRET-NOTE", "SECRET-CASE", "7654321"]
OPEN = {"tables": {"items": {"open": ["id", "Name"]}, "regions": {"open": ["name"]}}}


@pytest.fixture
def shop(db):
    """A file with secrets in a closed column, a closed table, a copy, a view, a generated column and an index."""
    with sqlite3.connect(db) as conn:
        conn.executescript("""
            UPDATE items SET note = 'SECRET-NOTE';
            CREATE TABLE lawsuits (id INTEGER PRIMARY KEY, title TEXT, amount INTEGER);
            INSERT INTO lawsuits VALUES (1, 'SECRET-CASE', 7654321);
            CREATE TABLE copied AS SELECT id, note AS harmless FROM items;
            CREATE VIEW everything AS SELECT note AS name FROM items;
            ALTER TABLE items ADD COLUMN short TEXT GENERATED ALWAYS AS (substr(note, 1, 11));
            CREATE INDEX by_note ON items (note);
            ANALYZE;
        """)
    return db


@pytest.fixture
def opened(shop):
    return Database.sqlite(shop, OPEN)


def test_the_model_sees_only_the_open_columns(opened):
    assert opened.columns().keys() == {"items", "regions"}
    assert set(opened.columns()["items"]) == {"id", "name"}
    shown = opened.overview() + opened.describe_table("items") + opened.describe_table("nope") + opened.column_values("items", "nope")
    assert not any(word in shown for word in ("note", "short", "lawsuits", "copied", "everything", "order lines"))


def test_open_columns_work_as_before(opened):
    assert opened.run("SELECT name FROM items WHERE id = 1") == "('apple',)"
    assert opened.run("SELECT count(*) FROM items") == "(6,)"
    assert opened.run("WITH x AS (SELECT id FROM items) SELECT count(*) FROM x") == "(6,)"
    assert opened.run("SELECT max(n) FROM (SELECT count(*) AS n FROM items AS i GROUP BY i.name)") == "(1,)"
    assert opened.run("SELECT i.name FROM items AS i JOIN regions AS r ON r.name = i.name").startswith("(")
    assert "'apple'" in opened.column_values("items", "name")


CLOSED = [
    "SELECT note FROM items", "SELECT * FROM items", "SELECT i.short FROM items i", "SELECT avg(length(note)) FROM items",
    "SELECT id FROM items WHERE note LIKE 'S%'", "SELECT id FROM items ORDER BY note", "SELECT count(*) FROM items GROUP BY note",
    "SELECT title FROM lawsuits", "SELECT count(*) FROM lawsuits", "SELECT 1 FROM lawsuits", "SELECT rowid FROM lawsuits",
    "SELECT id FROM items WHERE EXISTS (SELECT 1 FROM lawsuits)", "SELECT harmless FROM copied", "SELECT count(*) FROM copied",
    "SELECT name FROM everything", "SELECT count(*) FROM everything", "SELECT sql FROM sqlite_master", "SELECT count(*) FROM sqlite_master",
    "SELECT * FROM sqlite_stat1", "SELECT name FROM pragma_table_info('items')",
    "SELECT note FROM (SELECT NULL AS note) FULL JOIN items USING (note)",
    "SELECT name FROM items NATURAL JOIN (SELECT 'SECRET-NOTE' AS note)",
]


@pytest.mark.parametrize("sql", CLOSED)
def test_no_query_reads_what_is_not_open(opened, sql):
    out = opened.run(sql)
    assert out.startswith("ERROR: ") and not any(s in out for s in SECRETS)


def test_the_error_does_not_name_a_closed_column(opened):
    for sql in ("SELECT * FROM items", "SELECT * FROM lawsuits", "SELECT i.* FROM items AS i"):
        out = opened.run(sql)
        assert "not open" in out and not any(name in out for name in ("note", "short", "title", "amount"))


def test_a_column_or_table_that_is_new_after_the_start_is_closed(shop, opened):
    with sqlite3.connect(shop) as conn:
        conn.executescript("ALTER TABLE items ADD COLUMN pay INTEGER DEFAULT 7654321; CREATE TABLE fresh AS SELECT 'SECRET-CASE' AS name;")
    for sql in ("SELECT pay FROM items", "SELECT max(pay) FROM items", "SELECT name FROM fresh"):
        assert "not open" in opened.run(sql)


def test_no_message_to_the_model_holds_a_closed_value(opened):
    """The model tries each closed place; then we read everything that would leave this computer."""
    tries = [reply(tool_calls=[call("run_sql", {"sql": sql})]) for sql in CLOSED[:12]]
    looks = [reply(tool_calls=[call(tool, args)]) for tool, args in (
        ("describe_table", {"table": "items"}), ("describe_table", {"table": "lawsuits"}),
        ("column_values", {"table": "items", "column": "note"}), ("column_values", {"table": "items", "column": "name", "search": "SECRET"}))]
    for start in range(0, 16, 8):
        client = FakeClient([*(looks + tries)[start:start + 8], reply("<sql>SELECT * FROM items</sql>"), *[reply("<sql>SELECT 1</sql>")] * 3])
        agent(client, "What is in the notes?", "", opened)
        sent = str(client.calls).replace("search='SECRET'", "")
        assert len(client.calls) > 8 and not any(s in sent for s in SECRETS)


@pytest.mark.parametrize(("catalog", "message"), [
    ({"tables": {"items": {"open": ["nam"]}}}, "open columns that do not exist: items.nam"),
    ({"tables": {"everything": {"open": ["name"]}}}, "open columns that do not exist: everything.name"),
    ({"tables": {"items": {"open": []}}}, "no open column"),
    ({"tables": {"items": {"open": "id"}}}, "must be a list"),
    ({"tables": {"items": {"open": ["id"], "private": ["ID"]}}}, "open and private: items.id"),
    ({"open": "yes", "tables": {}}, 'only "all"'),
    ({"open": "all", "tables": {"items": {"open": ["id"]}}}, "not both"),
])
def test_a_wrong_list_stops_the_start(shop, catalog, message):
    with pytest.raises((QueryError, ValueError), match=message):
        Database.sqlite(shop, catalog)


def test_a_table_list_can_only_make_the_open_part_smaller(shop):
    db = Database.sqlite(shop, OPEN, tables=["items", "lawsuits"])
    assert db.table_names == ["items"]
    assert "not open" in db.run("SELECT name FROM regions") and "not open" in db.run("SELECT title FROM lawsuits")


def test_a_database_opens_only_after_a_person_chose_what_to_open():
    nothing: list = [None, {}, {"tables": {}}, {"tables": {"items": {"description": "fruit", "private": ["note"]}}}]
    for catalog in nothing:
        with pytest.raises(ValueError, match="nothing is open"):
            cat.chosen(catalog)
    choices: list = [OPEN, {"open": "all"}, {"open": "all", "tables": {"items": {"private": ["note"]}}}]
    for catalog in choices:
        assert cat.chosen(catalog) is catalog


def test_the_command_line_refuses_a_database_without_a_choice(shop, tmp_path, monkeypatch):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"tables": {"items": {"private": ["note"]}}}))
    monkeypatch.setattr(cli, "LUNA", None)  # it must stop before the model
    for extra in ([], ["--catalog", str(path)]):
        monkeypatch.setattr(sys, "argv", ["ask", "--url", f"sqlite:///{shop}", *extra, "How many?"])
        with pytest.raises(SystemExit, match="nothing is open"):
            cli.main()
