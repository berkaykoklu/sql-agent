"""Runs against the BIRD PostgreSQL dump (scripts/pg_bird.sh, scripts/pg_roles.sql); skipped without PG_URL."""
import os
import time
from urllib.parse import quote

import psycopg
import pytest

from sqlagent.db import Database, QueryError

PG_URL = os.environ.get("PG_URL", "")
# in CI a missing PG_URL must fail: skipped tests would leave the check green
pytestmark = pytest.mark.skipif(not PG_URL and "CI" not in os.environ, reason="set PG_URL to run PostgreSQL tests")


def login(name):
    if name not in os.environ and "CI" not in os.environ:
        pytest.skip(f"set {name}")
    return os.environ[name]


@pytest.fixture(scope="module")
def pg():
    return Database(PG_URL, tables=["account", "district"], timeout=1.0)


def test_scope_and_overview(pg):
    assert pg.table_names == ["account", "district"]
    o = pg.overview()
    assert 'dialect="PostgreSQL"' in o and "account (4,500 rows)" in o and "trans" not in o


def test_describe_and_column_values_are_case_insensitive(pg):
    assert pg.describe_table("DISTRICT").splitlines()[0] == "table district:"
    assert "'east Bohemia'" in pg.column_values("District", "A3", search="BOHEMIA")


@pytest.fixture(scope="module")
def support():
    """A role that may read account, district and two columns of client (scripts/pg_roles.sql)."""
    return Database(login("PG_URL_SUPPORT"), timeout=1.0)


def test_a_role_sees_only_its_own_tables(support):
    assert support.table_names == ["account", "client", "district"]
    assert "trans" not in support.overview()
    assert support.describe_table("trans").startswith("ERROR: unknown table")
    assert support.run("SELECT count(*) FROM account") == "(4500,)"


def test_a_role_sees_only_its_own_columns(support):
    described = support.describe_table("client")
    assert "gender" in described and "birth_date" not in described
    assert support.column_values("client", "birth_date").startswith("ERROR: unknown column")
    # the join uses client.district_id, which support may not read
    assert "account.district_id" in support.overview() and "client.district_id" not in support.overview()


@pytest.mark.parametrize("sql", [
    "SELECT * FROM client",
    "SELECT c FROM client c",
    "SELECT row_to_json(c) FROM client c",
    "SELECT c.birth_date AS gender FROM client c",
    "SELECT x FROM (SELECT birth_date AS x FROM client) t",
    "SELECT left(birth_date::text, 4) FROM client",
    "SELECT count(DISTINCT birth_date) FROM client",
    "SELECT client_id FROM client WHERE birth_date < '1950-01-01'",
    "SELECT client_id FROM client ORDER BY birth_date",
    "SELECT count(*) FROM account WHERE date IN (SELECT birth_date FROM client)",
    "SELECT query_to_xml('SELECT * FROM client', true, false, '')",
])
def test_no_query_reads_a_private_column(support, sql):
    assert support.run(sql).startswith("ERROR: permission denied")


def test_the_statistics_do_not_show_a_private_column(pg, support):
    values = "SELECT count(*) FROM pg_stats WHERE tablename = 'client' AND attname = 'birth_date'"
    assert pg.run(values) == "(1,)" and support.run(values) == "(0,)"


def test_a_login_that_can_read_a_private_column_is_refused():
    private = {"tables": {"client": {"private": ["birth_date"]}}}
    assert "client" in Database(login("PG_URL_SUPPORT"), catalog=private).table_names
    # a table list only focuses the agent: its SQL can still read the other tables
    for tables in (None, ["account"]):
        with pytest.raises(QueryError, match="can read private columns: client.birth_date"):
            Database(PG_URL, catalog=private, tables=tables)


@pytest.fixture
def admin():
    with psycopg.connect(login("PG_ADMIN_URL"), autocommit=True) as conn:
        conn.execute("CREATE SCHEMA mistakes; CREATE SCHEMA mistakes_2; CREATE ROLE boss;"
                     "GRANT USAGE ON SCHEMA mistakes, mistakes_2 TO support, boss;"
                     'CREATE TABLE mistakes.staff (id int, "Pay" int) PARTITION BY RANGE (id);'
                     "GRANT SELECT (id) ON mistakes.staff TO support")
        try:
            yield conn
        finally:
            conn.execute("DROP SCHEMA mistakes, mistakes_2 CASCADE; DROP ROLE boss")


@pytest.mark.parametrize(("mistake", "found"), [
    ("SELECT 1", None),
    ("GRANT SELECT ON mistakes.staff TO support", "staff.pay"),
    ("CREATE TABLE mistakes.staff_1 PARTITION OF mistakes.staff DEFAULT; GRANT SELECT ON mistakes.staff_1 TO support",
     "staff_1.pay"),
    ("CREATE VIEW mistakes.people AS SELECT * FROM mistakes.staff; GRANT SELECT ON mistakes.people TO support", "people.pay"),
    ("CREATE TABLE mistakes_2.staff AS SELECT * FROM mistakes.staff; GRANT SELECT ON mistakes_2.staff TO support",
     "mistakes_2.staff.pay"),
    ("GRANT SELECT ON mistakes.staff TO boss; GRANT boss TO support WITH INHERIT FALSE", "staff.pay"),
])
def test_the_start_finds_a_wrong_grant_on_a_private_column(admin, mistake, found):
    admin.execute(mistake)
    url = f"{login('PG_URL_SUPPORT')}?options={quote('-csearch_path=mistakes')}"
    private = {"tables": {"Staff": {"private": ["pay"]}}}
    if found is None:
        assert Database(url, catalog=private).table_names == ["staff"]
    else:
        with pytest.raises(QueryError, match=f"can read private columns: {found}$"):
            Database(url, catalog=private)


def test_every_schema_in_the_search_path_is_listed():
    url = f"{PG_URL}?options={quote('-csearch_path=public,information_schema')}"
    assert {"account", "sql_features"} <= set(Database(url).table_names)


@pytest.mark.parametrize("sql", [
    "SELECT * FROM trans",
    "SELECT count(*) FROM trans",
    "SELECT birth_date FROM client",
    "SELECT a.date FROM account a WHERE EXISTS (SELECT 1 FROM trans t WHERE t.account_id = a.account_id)",
    "SELECT set_config('role', 'analyst', false)",
    "SELECT set_config('session_authorization', 'analyst', false)",
])
def test_a_role_cannot_leave_its_grants(support, sql):
    assert support.run(sql).startswith("ERROR: permission denied")


def test_a_question_leaves_nothing_in_the_session(pg, support):
    # a setting or a lock that stays would break or block the questions of other users
    pg.run("SELECT set_config('search_path', 'nowhere', false), pg_advisory_lock(42)")
    assert pg.run("SELECT count(*) FROM account") == "(4500,)"
    assert support.run("SELECT pg_advisory_lock(42)") == "('',)"


def test_a_question_sends_no_message_to_other_programs(pg):
    with psycopg.connect(PG_URL.replace("+psycopg", ""), autocommit=True) as other:
        other.execute("LISTEN jobs")
        assert pg.run("SELECT pg_notify('jobs', 'delete everything')") == "('',)"
        assert list(other.notifies(timeout=0.3)) == []


def test_writes_and_extra_statements_never_run(pg):
    for sql in ("DELETE FROM account", "SELECT 1; DELETE FROM account", "SET TRANSACTION READ WRITE",
                "WITH x AS (DELETE FROM account RETURNING 1) SELECT * FROM x"):
        with pytest.raises(QueryError):
            pg.execute(sql)
    assert pg.execute("SELECT COUNT(*) FROM account") == [(4500,)]


def test_server_side_timeout(pg):
    with pytest.raises(QueryError, match="timeout"):
        pg.execute("SELECT pg_sleep(3)")


def test_a_huge_result_is_not_loaded(pg):
    endless = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT x FROM c"
    assert pg.run(endless).splitlines()[-1] == "... (more than 10,000 rows)"
    assert pg.fetch(endless, limit=2) == (["x"], [[1], [2]])


def test_an_error_shows_only_the_query_of_the_model(pg):
    assert pg.run("SELECT nothing FROM account") == (
        'ERROR: column "nothing" does not exist\nLINE 1: SELECT nothing FROM account\n               ^')


def test_the_time_limit_covers_all_rows_together(pg):
    start = time.monotonic()
    assert pg.run("SELECT pg_sleep(0.7) FROM generate_series(1, 5)") == "ERROR: timeout"
    assert time.monotonic() - start < 1.5


def test_literals_reach_the_server_unchanged(pg):
    assert pg.run("SELECT '1:23%' AS t") == "('1:23%',)"
    assert pg.execute("SELECT '1:23%' AS t") == [("1:23%",)]


def test_tool_output_shows_plain_values(pg):
    assert pg.run("SELECT CAST(2.50 AS NUMERIC), DATE '2020-01-02'") == "(2.5, '2020-01-02')"
