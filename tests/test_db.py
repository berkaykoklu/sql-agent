import sqlite3
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from sqlagent.agent import _returns_rows
from sqlagent.db import MAX_LINE, Database, QueryError, keep_cents, same_result

COUNT_TO_25 = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x<25) SELECT x FROM c"
ENDLESS = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT x FROM c"


def test_execute_returns_all_rows(database):
    assert database.execute("SELECT id FROM items ORDER BY id") == [(i,) for i in range(1, 7)]


def test_read_only_rejects_writes(database):
    with pytest.raises(QueryError, match="readonly|not authorized"):
        database.execute("DELETE FROM items")
    assert database.execute("SELECT count(*) FROM items") == [(6,)]


def test_multiple_statements_rejected(database):
    with pytest.raises(QueryError):
        database.execute("SELECT 1; DELETE FROM items")


def test_timeout_interrupts_long_query(db):
    endless = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT count(*) FROM c"
    start = time.monotonic()
    with pytest.raises(QueryError, match="timeout"):
        Database.sqlite(db, timeout=0.2).execute(endless)
    assert time.monotonic() - start < 2


def test_non_utf8_text_is_replaced_not_fatal(database):
    assert database.execute("SELECT note FROM items WHERE id = 5") == [("�",)]


def test_run_formats_rows_errors_and_empty(database):
    assert database.run("SELECT id FROM items WHERE id < 3 ORDER BY id") == "(1,)\n(2,)"
    assert database.run("SELECT nope FROM items").startswith("ERROR: no such column")
    assert database.run("SELECT id FROM items WHERE id > 99") == "(0 rows)"


def test_run_caps_rows_and_line_width(database):
    lines = database.run(COUNT_TO_25).splitlines()
    assert len(lines) == 21 and lines[-1] == "... (25 rows total)"
    assert len(database.run("SELECT note FROM items WHERE id = 6")) <= MAX_LINE + 3


def test_only_the_rows_that_are_shown_stay_in_memory(database):
    _, rows, total = database._query("SELECT value FROM json_each('[1,2,3,4,5]')", limit=4, keep=2)
    assert rows == [(1,), (2,)] and total == 4


def test_only_scoring_reads_every_row(db):
    database = Database.sqlite(db, timeout=1)
    assert database.run(ENDLESS).splitlines()[-1] == "... (more than 10,000 rows)"
    assert database.fetch(ENDLESS, limit=3) == (["x"], [[1], [2], [3]])
    assert _returns_rows(database, ENDLESS)
    with pytest.raises(QueryError, match="timeout"):
        database.execute(ENDLESS)


def test_literals_with_colons_and_percent_reach_the_driver_unchanged(database):
    assert database.run("SELECT '1:23%' AS t") == "('1:23%',)"


def test_same_result_follows_official_set_semantics():
    assert same_result([(1,), (2,)], [(2,), (1,)])
    assert same_result([(1,), (1,)], [(1,)])
    assert same_result([], [])
    assert not same_result([(1,)], [(2,)])


def test_overview_lists_tables_rows_and_joins(database):
    o = database.overview()
    assert o.startswith('<database name="shop" dialect="SQLite">')
    assert "items (6 rows)" in o and "regions (5 rows)" in o
    assert "order lines.item_id → items.id" in o


def test_describe_table_has_types_keys_and_descriptions(database):
    d = database.describe_table("ITEMS")
    assert d.splitlines()[0] == "table items:"
    assert "- id INTEGER PRIMARY KEY" in d
    assert "- name TEXT — name of the fruit" in d
    assert '- note TEXT — values: "x" stands for unknown' in d
    assert "- item_id INTEGER → items.id" in database.describe_table("order lines")


def test_describe_unknown_table_lists_real_ones(database):
    out = database.describe_table("nope")
    assert out.startswith("ERROR: unknown table 'nope'") and "regions" in out


def test_table_scope_hides_other_tables(db):
    scoped = Database.sqlite(db, tables=["ITEMS", "order lines"])
    assert scoped.table_names == ["items", "order lines"]
    assert "regions" not in scoped.overview()
    assert scoped.describe_table("regions").startswith("ERROR: unknown table 'regions'")
    assert scoped.column_values("regions", "name").startswith("ERROR: unknown table")


def test_column_values_search_is_case_insensitive_and_shows_spelling(database):
    out = database.column_values("Regions", "NAME", search="BOHEMIA")
    assert "'east Bohemia' (2)" in out and "'north Bohemia' (1)" in out and "Prague" not in out


def test_column_values_search_treats_wildcards_and_quotes_literally(database):
    assert "'50%_off' (1)" in database.column_values("regions", "name", search="%_")
    assert "Bohemia" not in database.column_values("regions", "name", search="%_")
    assert "(no matching values)" in database.column_values("regions", "name", search="x' OR '1'='1")


def test_column_values_without_search_lists_top_values_and_distinct_count(database):
    out = database.column_values("regions", "name")
    assert "(4 distinct)" in out and out.splitlines()[1] == "'east Bohemia' (2)"


def test_column_values_handles_names_with_spaces_and_brackets(database):
    out = database.column_values("schools", "free meal (k-12)")
    assert out.splitlines()[0] == "most common values of schools.Free Meal (K-12) (2 distinct):"
    assert out.splitlines()[1] == "10 (2)"


def test_column_values_rejects_unknown_column(database):
    assert database.column_values("regions", "nope").startswith("ERROR: unknown column 'nope'")


def test_execute_cannot_write_files_via_vacuum_into_or_attach(database, tmp_path):
    for sql in (f"VACUUM INTO '{tmp_path / 'copy.db'}'", f"ATTACH DATABASE '{tmp_path / 'new.db'}' AS x"):
        with pytest.raises(QueryError, match="not authorized|authorization denied"):
            database.execute(sql)
    assert not (tmp_path / "copy.db").exists() and not (tmp_path / "new.db").exists()


def test_execute_still_allows_ctes_recursion_and_window_functions(database):
    sql = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x < 3) "
           "SELECT x, ROW_NUMBER() OVER (ORDER BY x DESC) FROM c")
    assert sorted(database.execute(sql)) == [(1, 3), (2, 2), (3, 1)]


@pytest.mark.parametrize("sql", [
    "--x\rEXPLAIN ANALYZE\nSELECT 1", "--x\rSELECT 1\nEXPLAIN SELECT 1",  # a comment ends at \r in PostgreSQL, but not in SQLite
    "/* /* */ SELECT */ EXPLAIN SELECT 1", "/*/**/SELECT*/ SHOW server_version",  # a comment in a comment, only in PostgreSQL
])
def test_a_comment_cannot_hide_the_first_word(sql):
    from sqlagent.db import check_single_select
    with pytest.raises(QueryError, match="only SELECT or WITH"):
        check_single_select(sql)


def test_check_single_select_allows_one_select_or_with():
    from sqlagent.db import check_single_select
    for ok in ("SELECT 1;", "  select 1 ; ", "WITH a AS (SELECT 1) SELECT * FROM a", "/* c */ (SELECT 1)",
               "-- note\nSELECT 2", "-- a\r\n/* b\r */ -- c\nSELECT 2"):
        check_single_select(ok)
    for bad in ("SELECT 1; DROP TABLE x", "SET TRANSACTION READ WRITE", "DELETE FROM t", "",
                "VACUUM INTO 'x'", "SELECT 1;\nSELECT 2",
                "SELECT 'a;b'"):  # conservative: a ';' inside a literal is rejected too; the model can rewrite
        with pytest.raises(QueryError):
            check_single_select(bad)


def test_plain_makes_driver_types_readable():
    from datetime import date, datetime
    from decimal import Decimal

    from sqlagent.db import _plain
    assert _plain(Decimal("2.50")) == 2.5 and _plain(Decimal(10)) == 10
    assert _plain(date(2020, 1, 2)) == "2020-01-02" and _plain(datetime(2020, 1, 2, 3, 4)) == "2020-01-02T03:04:00"
    assert _plain(b"\xffok") == "�ok" and _plain("x") == "x"


def test_urls_always_name_their_driver():
    from sqlagent.db import _normalize
    assert _normalize("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert _normalize("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert _normalize("postgresql+psycopg2://u@h/db") == "postgresql+psycopg2://u@h/db"
    assert _normalize("sqlite:///x.db") == "sqlite:///x.db"


@pytest.mark.parametrize("url", ["mysql://u:pw@h/db", "mariadb+pymysql://u:pw@h/db", "mssql+pyodbc://u:pw@h/db"])
def test_a_database_without_a_guard_is_refused(url):
    with pytest.raises(QueryError, match="only SQLite and PostgreSQL") as e:
        Database(url)
    assert "pw" not in str(e.value)


def test_schema_map_feeds_the_graph(database):
    m = database.schema_map()
    assert m["name"] == "shop" and m["dialect"] == "SQLite"
    assert {"name": "items", "rows": 6} in m["tables"]
    assert m["joins"] == [{"from": ["order lines", "item_id"], "to": ["items", "id"]}]


def test_the_map_has_no_join_to_a_table_outside_the_scope(db):
    assert "items" not in Database.sqlite(db, tables=["order lines"]).overview()


def test_fetch_returns_column_names_and_plain_rows(database):
    columns, rows = database.fetch("SELECT id, name FROM items WHERE id < 3 ORDER BY id")
    assert columns == ["id", "name"] and rows == [[1, "apple"], [2, "pear"]]
    assert len(database.fetch("SELECT id FROM items", limit=2)[1]) == 2


def test_a_table_that_cannot_be_counted_does_not_break_the_map(database, monkeypatch):
    def slow(statement):
        raise QueryError("timeout")
    monkeypatch.setattr(database, "_rows", slow)
    m = database.schema_map()
    assert {"name": "items", "rows": None} in m["tables"]
    assert "items (? rows)" in database.overview()


def test_sqlite_table_scope_is_enforced_for_model_sql(db):
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE VIEW matched AS SELECT 1 FROM items JOIN regions USING (name)")
    scoped = Database.sqlite(db, tables=["items"])
    assert scoped.run("SELECT name FROM items WHERE id = 1") == "('apple',)"
    assert scoped.run("SELECT * FROM regions").startswith("ERROR: access to regions")
    full = "SELECT name FROM (SELECT NULL AS name) FULL JOIN regions USING (name)"
    assert scoped.run(full).startswith("ERROR: NATURAL JOIN and USING")
    assert scoped.run("SELECT count(*) FROM matched") == "ERROR: not authorized"
    assert Database.sqlite(db).run(full).startswith("(None,)")
    assert scoped.run("SELECT name FROM sqlite_master").startswith("ERROR: access to sqlite_master")
    assert Database.sqlite(db).run("SELECT COUNT(*) FROM regions") == "(5,)"


def test_big_values_cannot_fill_the_memory(database):
    assert database.run("SELECT hex(zeroblob(1000000))") == "ERROR: string or blob too big"
    wide = "SELECT " + ", ".join(["zeroblob(900000)"] * 12)
    assert database.run(wide) == "ERROR: the result is too big; select fewer or shorter values"
    with pytest.raises(QueryError, match="the result is too big"):
        database.fetch(wide)
    assert len(database.execute(wide)[0]) == 12  # scoring reads the full result


def test_a_long_like_pattern_is_refused(database):
    # the time limit cannot stop a function call, and LIKE with a long pattern on a long text takes 40 seconds
    assert database.run(f"SELECT 'a' LIKE '{'a' * 1001}'") == "ERROR: LIKE or GLOB pattern too complex"


def private(table, column):
    return {"tables": {table: {"private": [column]}}}


def test_the_tools_do_not_show_a_private_column(db):
    hidden = Database.sqlite(db, catalog=private("Items", "NOTE"))
    assert "name" in hidden.describe_table("items") and "note" not in hidden.describe_table("items")
    assert hidden.column_values("items", "note").startswith("ERROR: unknown column")
    assert hidden.run("SELECT count(*), max(name) FROM items") == "(6, 'pear')"
    assert "items.id" not in Database.sqlite(db, catalog=private("items", "id")).overview()
    assert "item_id" not in Database.sqlite(db, catalog=private("order lines", "item_id")).overview()


@pytest.mark.parametrize("sql", [
    "SELECT note FROM items",
    "SELECT * FROM items",
    "SELECT i.NOTE AS name FROM items i",
    "SELECT x FROM (SELECT note AS x FROM items)",
    "WITH i AS (SELECT * FROM items) SELECT id FROM i",
    "SELECT substr(note, 1, 1) || '' FROM items",
    "SELECT count(DISTINCT note) FROM items",
    "SELECT id FROM items WHERE note LIKE 'r%'",  # one letter for each question
    "SELECT id FROM items ORDER BY note",
    "SELECT row_number() OVER (ORDER BY note) FROM items",
    "SELECT name FROM regions WHERE name IN (SELECT note FROM items)",
    "SELECT sql FROM sqlite_master",
    # SQLite does not report the columns of these joins to the authorizer
    "SELECT note FROM (SELECT NULL AS note) FULL JOIN items USING (note)",
    "SELECT name FROM items NATURAL JOIN (SELECT 'red' AS note)",
    "SELECT * FROM copied",
    "SELECT * FROM matched",
    "SELECT count(*) FROM matched",
])
def test_no_query_reads_a_private_column(db, sql):
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE VIEW copied AS SELECT note AS other FROM items")
        conn.execute("CREATE VIEW Matched AS SELECT name FROM items NATURAL JOIN (SELECT 'red' AS note)")
    refused = ("ERROR: access to ", "ERROR: NATURAL JOIN and USING", "ERROR: not authorized")
    assert Database.sqlite(db, catalog=private("items", "note")).run(sql).startswith(refused)


def test_a_private_mark_ignores_upper_case(db):
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE Staff (id INTEGER, Pay INTEGER)")
    hidden = Database.sqlite(db, catalog=private("staff", "pay"))
    assert hidden.run("SELECT Pay FROM Staff").startswith("ERROR: access to ")
    assert "Pay" not in hidden.describe_table("Staff")


@pytest.mark.parametrize("catalog", [{"Tables": {}}, {"tables": {"items": {"Private": ["note"]}}}])
def test_a_misspelled_catalog_key_is_refused(db, catalog):
    with pytest.raises(ValueError, match="unknown catalog key"):
        Database.sqlite(db, catalog=catalog)


@pytest.mark.parametrize("mark", [private("items", "notes"), private("item", "note")])
def test_a_private_mark_with_a_typing_error_is_refused(db, mark):
    with pytest.raises(QueryError, match="private columns that do not exist: item"):
        Database.sqlite(db, catalog=mark)


def test_bird_databases_on_a_server_keep_their_bird_name(db, tmp_path, monkeypatch):
    import shutil

    import sqlagent.db as dbmod
    (tmp_path / "shop").mkdir()
    shutil.copy(db, tmp_path / "shop" / "shop.sqlite")
    monkeypatch.setattr(dbmod, "DB_DIR", tmp_path)
    server = dbmod.bird("shop", url=f"sqlite:///{tmp_path / 'shop' / 'shop.sqlite'}")
    assert server.name == "shop" and server.schema_map()["name"] == "shop"


def test_a_sqlite_url_opens_the_file_read_only(db, tmp_path):
    database = Database(f"sqlite:///{db}")
    assert database.name == "shop" and database.run("SELECT count(*) FROM items") == "(6,)"
    with database.engine.connect() as conn, pytest.raises(OperationalError, match="readonly"):
        conn.exec_driver_sql("DELETE FROM items")
    with pytest.raises(OperationalError, match="unable to open"):
        Database(f"sqlite:///{tmp_path}/typing-error.sqlite")
    assert not (tmp_path / "typing-error.sqlite").exists()


def test_a_table_list_with_a_typing_error_is_refused(db):
    with pytest.raises(QueryError, match="tables that do not exist: itemz"):
        Database.sqlite(db, tables=["items", "itemz"])


def test_a_lost_connection_does_not_show_the_address_of_the_server(database):
    # the web UI shows each tool output to the visitor; nothing listens on port 1
    database.kind, database.engine = "postgresql", create_engine("postgresql+psycopg://admin:pw@127.0.0.1:1/x")
    assert database.run("SELECT 1") == "ERROR: no connection to the database"


def test_a_column_that_does_not_exist_is_an_error_also_in_double_quotes(database):
    # by default SQLite reads "average salary" as a text, and AVG of a text is 0.0
    assert database.run('SELECT AVG("average salary") FROM items').startswith("ERROR: no such column")
    assert database.run('SELECT "name" FROM items WHERE id = 1') == "('apple',)"


@pytest.mark.parametrize(("sql", "changed"), [
    ("SELECT SUM(x::REAL) FROM t", "SELECT SUM(x::DOUBLE PRECISION) FROM t"),
    ("SELECT CAST(a->>'fee' AS real) * 100 / 3", "SELECT CAST(a->>'fee' AS DOUBLE PRECISION) * 100 / 3"),
    ("SELECT CAST(COALESCE(a, (b)) AS FLOAT4)", "SELECT CAST(COALESCE(a, (b)) AS DOUBLE PRECISION)"),
    ("SELECT x :: real[] , 'é', y::REAL", "SELECT x :: DOUBLE PRECISION[] , 'é', y::DOUBLE PRECISION"),
])
def test_a_cast_to_real_keeps_the_cents(sql, changed):
    assert keep_cents(sql) == changed


@pytest.mark.parametrize("sql", [
    "SELECT 'x::REAL', 'CAST(a AS REAL)' -- y::REAL",
    "SELECT * FROM (SELECT a AS real) AS s",
    'SELECT real, "REAL", t.real FROM t',
    "SELECT x::numeric, CAST(x AS DOUBLE PRECISION)",
    "SELECT 'not closed",
    "",
])
def test_nothing_else_in_a_query_changes(sql):
    assert keep_cents(sql) == sql
