"""Runs against the BIRD PostgreSQL dump (scripts/pg_bird.sh, scripts/pg_roles.sql); skipped without PG_URL."""
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import psycopg
import pytest
from test_agent import FakeClient, call, reply

from sqlagent.agent import agent
from sqlagent.db import Database, QueryError, SafeError
from sqlagent.formulas import expand
from sqlagent.sources import repeats, ties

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


def test_a_search_with_a_typing_error_shows_the_similar_value(pg):
    out = pg.column_values("district", "A3", search="east Bohemja")
    assert out.startswith("no value of district.a3 contains") and "'east Bohemia'" in out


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


OPEN = {"tables": {"staff": {"open": ["id"]}}}


@pytest.fixture
def mistakes(admin):
    """The URL of a login that can read only staff.id."""
    admin.execute("REVOKE SELECT ON ALL TABLES IN SCHEMA public FROM support;"
                  "REVOKE SELECT (client_id, gender) ON public.client FROM support")
    try:
        yield f"{login('PG_URL_SUPPORT')}?options={quote('-csearch_path=mistakes')}"
    finally:
        admin.execute("GRANT SELECT ON public.district, public.account TO support;"
                      "GRANT SELECT (client_id, gender) ON public.client TO support")


def test_a_function_that_reads_with_the_rights_of_its_owner_stops_the_start(admin, mistakes):
    admin.execute("""CREATE FUNCTION mistakes.top_pay() RETURNS int LANGUAGE sql SECURITY DEFINER AS 'SELECT max("Pay") FROM mistakes.staff'""")
    with pytest.raises(QueryError, match=r"SECURITY DEFINER.*top_pay\(\)"):
        Database(mistakes, catalog=OPEN)
    admin.execute("REVOKE EXECUTE ON FUNCTION mistakes.top_pay() FROM PUBLIC")
    assert Database(mistakes, catalog=OPEN).run("SELECT mistakes.top_pay()").startswith("ERROR")


def test_an_open_list_can_name_a_view(admin, mistakes):
    admin.execute('CREATE VIEW mistakes.report AS SELECT count(*) AS n, max("Pay") AS top FROM mistakes.staff;'
                  "GRANT SELECT (n) ON mistakes.report TO support")
    db = Database(mistakes, catalog={"tables": {"staff": {"open": ["id"]}, "report": {"open": ["n"]}}})
    assert db.columns() == {"report": {"n": "BIGINT"}, "staff": {"id": "INTEGER"}} and db.run("SELECT n FROM report") == "(0,)"
    assert "not open" in db.run("SELECT * FROM report")


def test_a_search_that_fails_does_not_repeat_a_hidden_value(admin, mistakes):
    admin.execute("CREATE TABLE mistakes.raw AS SELECT 'Ada' AS code; CREATE VIEW mistakes.clean AS SELECT code::int AS n FROM mistakes.raw;"
                  "GRANT SELECT ON mistakes.clean TO support")
    for shown in ({}, {"values": ["n"]}):
        db = Database(mistakes, catalog={"rows": "hidden", "tables": {"staff": {"open": ["id"]}, "clean": {"open": ["n"]} | shown}})
        out = db.column_values("clean", "n", "5")
        assert out.startswith("ERROR") and "Ada" not in out
    assert "unknown column" in db.column_values("clean", "code", "5")


VIEW = {"tables": {"client": {"open": ["client_id", "gender", "birth_year", "district_id"]}, "district": {"open": ["district_id", "a2", "a3"]}}}


@pytest.fixture
def viewer(admin):
    """The URL of a login that reads a masked view in place of the table client."""
    admin.execute("""CREATE SCHEMA masked;
        CREATE VIEW masked.client WITH (security_barrier) AS
          SELECT client_id, gender, extract(year FROM birth_date)::int AS birth_year, district_id FROM public.client;
        CREATE ROLE viewer LOGIN PASSWORD 'viewer';
        GRANT USAGE ON SCHEMA masked, public TO viewer;
        GRANT SELECT ON masked.client, public.district TO viewer;
        ALTER ROLE viewer SET search_path = masked, public""")
    try:
        yield re.sub("//.*@", "//viewer:viewer@", PG_URL)
    finally:
        admin.execute("DROP OWNED BY viewer; DROP SCHEMA masked CASCADE; DROP ROLE viewer")


def test_a_masked_view_keeps_the_key_and_the_joins_of_its_table(viewer):
    db = Database(viewer, catalog=VIEW)
    assert "- client_id BIGINT PRIMARY KEY" in db.describe_table("client")
    assert "client.district_id → district.district_id" in db.overview()
    assert "birth_date" not in db.overview() + db.describe_table("client")
    assert db.run("SELECT birth_year FROM client WHERE client_id = 1") == "(1970,)"


def test_a_masked_view_without_the_key_does_not_name_it(viewer, admin):
    admin.execute("DROP VIEW masked.client; CREATE VIEW masked.client AS SELECT gender FROM public.client; GRANT SELECT ON masked.client TO viewer")
    db = Database(viewer, catalog={"tables": {"client": {"open": ["gender"]}, "district": VIEW["tables"]["district"]}})
    assert db.primary_key("client") == set() and db.schema_map()["joins"] == []


def test_a_part_of_a_key_is_not_the_key_of_a_view(viewer, admin):
    admin.execute("CREATE TABLE mistakes.lines (bill int, line int, PRIMARY KEY (bill, line)); CREATE VIEW masked.lines AS SELECT bill FROM mistakes.lines;"
                  "GRANT SELECT ON masked.lines TO viewer")
    db = Database(viewer, catalog={"tables": VIEW["tables"] | {"lines": {"open": ["bill"]}}})
    assert db.primary_key("lines") == set()


def test_a_view_that_reads_two_tables_with_its_name_has_no_key(viewer, admin):
    admin.execute("CREATE TABLE mistakes.client (gender text PRIMARY KEY); DROP VIEW masked.client; CREATE VIEW masked.client AS "
                  "SELECT gender FROM public.client UNION ALL SELECT gender FROM mistakes.client; GRANT SELECT ON masked.client TO viewer")
    db = Database(viewer, catalog={"tables": {"client": {"open": ["gender"]}, "district": VIEW["tables"]["district"]}})
    assert db.primary_key("client") == set() and db.schema_map()["joins"] == []


def test_a_table_that_the_view_does_not_read_gives_no_key(viewer, admin):
    admin.execute("CREATE TABLE mistakes.client (gender text PRIMARY KEY); CREATE TABLE mistakes.trades (id int PRIMARY KEY);"
                  "CREATE VIEW masked.trades AS SELECT client_id AS id FROM public.client; GRANT SELECT ON masked.trades TO viewer")
    db = Database(viewer, catalog={"tables": VIEW["tables"] | {"trades": {"open": ["id"]}}})
    assert (db.primary_key("client"), db.primary_key("trades")) == ({"client_id"}, set())


def test_the_schema_behind_a_view_can_have_any_name(viewer, admin):
    admin.execute('CREATE SCHEMA "Sales Data"')
    try:
        admin.execute('CREATE TABLE "Sales Data".deal (id int PRIMARY KEY); CREATE VIEW masked.deal AS SELECT id FROM "Sales Data".deal;'
                      "GRANT SELECT ON masked.deal TO viewer")
        assert Database(viewer, catalog={"tables": VIEW["tables"] | {"deal": {"open": ["id"]}}}).primary_key("deal") == {"id"}
    finally:
        admin.execute('DROP SCHEMA "Sales Data" CASCADE')


@pytest.mark.parametrize("sql", ["SELECT birth_date FROM public.client", "SELECT c FROM public.client c"])
def test_the_table_behind_a_masked_view_stays_closed(viewer, sql):
    assert "not open" in Database(viewer, catalog=VIEW).run(sql)


def test_a_view_that_shows_more_than_the_open_list_is_refused(viewer, admin):
    admin.execute("CREATE VIEW masked.client_2 AS SELECT birth_date FROM public.client; GRANT SELECT ON masked.client_2 TO viewer")
    with pytest.raises(QueryError, match="client_2.birth_date"):
        Database(viewer, catalog=VIEW)


def test_an_error_does_not_propose_a_closed_column(mistakes):
    db = Database(mistakes, catalog=OPEN)
    out = db.run("SELECT payy, Pay FROM staff")
    assert "does not exist" in out and "HINT" not in out
    assert 'HINT:  Perhaps you meant to reference the column "staff.id"' in db.run("SELECT idd FROM staff")


def test_a_private_mark_with_other_letters_finds_a_wrong_grant(admin, mistakes):
    admin.execute('CREATE TABLE mistakes."ÜRÜN" (id int, "ÜCRET" int); GRANT SELECT ON mistakes."ÜRÜN" TO support')
    with pytest.raises(QueryError, match="can read private columns: .*ücret"):
        Database(mistakes, catalog={"open": "all", "tables": {"ÜRÜN": {"private": ["ÜCRET"]}}})


@pytest.mark.parametrize(("mistake", "found"), [
    ("SELECT 1", None),
    # these are not mistakes: a partition shows the rows of its parent, and nobody can read a table without USAGE on its schema
    ("CREATE TABLE mistakes.staff_1 PARTITION OF mistakes.staff DEFAULT; GRANT SELECT (id) ON mistakes.staff_1 TO support", None),
    ("REVOKE USAGE ON SCHEMA mistakes_2 FROM support; CREATE TABLE mistakes_2.x (y int); GRANT SELECT ON mistakes_2.x TO support", None),
    ("CREATE TABLE mistakes.staff_1 PARTITION OF mistakes.staff DEFAULT; GRANT SELECT ON mistakes.staff_1 TO support", "staff_1.Pay"),
    ("GRANT SELECT ON mistakes.staff TO support", "staff.Pay"),
    ('CREATE TABLE mistakes."Staff" (id int); GRANT SELECT ON mistakes."Staff" TO support', '"Staff".id'),
    ("CREATE TABLE mistakes.lawsuits (title text); GRANT SELECT ON mistakes.lawsuits TO support", "lawsuits.title"),
    # nobody marked this copy: the old check cannot know it
    ('CREATE VIEW mistakes.other AS SELECT "Pay" AS harmless FROM mistakes.staff; GRANT SELECT ON mistakes.other TO support',
     "other.harmless"),
    ("CREATE TABLE mistakes_2.staff AS SELECT * FROM mistakes.staff; GRANT SELECT (id) ON mistakes_2.staff TO support",
     "mistakes_2.staff.id"),
    ("CREATE TABLE mistakes.cases (x int); GRANT SELECT ON mistakes.cases TO boss; GRANT boss TO support WITH INHERIT FALSE",
     "cases.x"),
])
def test_the_start_refuses_a_login_that_can_read_more_than_the_open_columns(admin, mistake, found):
    admin.execute("REVOKE SELECT ON ALL TABLES IN SCHEMA public FROM support;"
                  "REVOKE SELECT (client_id, gender) ON public.client FROM support")
    admin.execute(mistake)
    url = f"{login('PG_URL_SUPPORT')}?options={quote('-csearch_path=mistakes')}"
    try:
        if found is None:
            db = Database(url, catalog=OPEN)
            assert db.columns() == {"staff": {"id": "INTEGER"}}
            admin.execute("CREATE TABLE mistakes.fresh (x int); GRANT SELECT ON mistakes.fresh TO support")
            client = FakeClient([])
            with pytest.raises(QueryError, match="not open: .*fresh.x"):
                agent(client, "q", "", db)  # a new grant closes the database before the model gets anything
            assert client.calls == []
        else:
            with pytest.raises(QueryError, match=f"can read columns that are not open: .*{found}"):
                Database(url, catalog=OPEN)
    finally:
        admin.execute("GRANT SELECT ON public.district, public.account TO support;"
                      "GRANT SELECT (client_id, gender) ON public.client TO support")


@pytest.mark.parametrize(("mistake", "repair", "reason"), [
    ("GRANT SELECT ON mistakes.staff TO support", "REVOKE SELECT ON mistakes.staff FROM support", "private columns: staff.pay"),
    ("ALTER ROLE boss SUPERUSER; GRANT boss TO support", "REVOKE boss FROM support", "rights on the server"),
])
def test_a_wrong_grant_after_the_start_closes_the_database_until_it_is_repaired(admin, mistake, repair, reason):
    db = Database(f"{login('PG_URL_SUPPORT')}?options={quote('-csearch_path=mistakes')}",
                  catalog={"tables": {"staff": {"private": ["pay"]}}})
    client = FakeClient([reply("<sql>SELECT 1</sql>")])
    admin.execute(mistake)
    with pytest.raises(QueryError, match=reason):
        agent(client, "q", "", db)
    assert client.calls == []  # the model got nothing
    admin.execute(repair)
    admin.execute("GRANT SELECT (id) ON mistakes.staff TO support")  # REVOKE on the table also removes this one
    assert agent(client, "q", "", db).sql == "SELECT 1"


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


def test_a_question_leaves_nothing_in_the_session(pg):
    # a setting that stays would break the questions of other users
    assert pg.run("SELECT set_config('search_path', 'nowhere', false)") == "('nowhere',)"
    assert pg.run("SELECT count(*) FROM account") == "(4500,)"


PID = "SELECT pg_backend_pid()"


def test_queries_share_a_connection(pg):
    assert pg.run(PID) == pg.run(PID)


def test_a_lock_does_not_stay_in_a_shared_connection(pg, admin):
    # a rollback takes back a setting, but not a lock of the session
    admin.execute("GRANT EXECUTE ON FUNCTION pg_advisory_lock(bigint) TO agent_ro")
    try:
        assert pg.run("SELECT pg_advisory_lock(42)") == "('',)"
        assert admin.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'").fetchone() == (0,)
    finally:
        admin.execute("REVOKE EXECUTE ON FUNCTION pg_advisory_lock(bigint) FROM agent_ro")


def test_two_errors_with_hidden_rows_do_not_meet():
    # the check of an error makes a prepared statement with a fixed name
    db = Database(PG_URL, {"open": "all", "rows": "hidden"})
    for _ in range(2):
        assert "correct SQL" in db.run("SELECT gender::int FROM client")


def test_a_query_that_times_out_does_not_break_the_next_one(pg):
    assert pg.run("SELECT pg_sleep(3)") == "ERROR: timeout"
    assert pg.run("SELECT count(*) FROM account") == "(4500,)"


def test_the_limits_of_the_login_stay_after_a_query(support):
    support.run("SELECT 1")
    assert support.run("SELECT current_setting('track_activities'), current_setting('temp_file_limit')") == "('off', '1GB')"


def test_a_cut_connection_is_replaced(pg, admin):
    pg.run("SELECT 1")
    admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'agent_ro'")
    assert pg.run("SELECT 1") == "(1,)"


def test_more_queries_than_connections_wait_and_leave_one_open(admin):
    db = Database(PG_URL)
    with ThreadPoolExecutor(30) as threads:
        pids = list(threads.map(db.run, ["SELECT pg_backend_pid() FROM pg_sleep(0.05)"] * 30))
    assert not any("ERROR" in p for p in pids)
    time.sleep(0.2)  # the server needs a moment to end the others
    numbers = [int(p.strip("(,)")) for p in pids]
    assert admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = ANY(%s)", [numbers]).fetchone() == (1,)


def test_a_changed_login_reaches_an_old_connection_after_five_minutes(admin, monkeypatch):
    db = Database(PG_URL)
    old, now = db.run(PID), time.time()
    monkeypatch.setattr(time, "time", lambda: now + 200)
    assert db.run(PID) == old
    monkeypatch.setattr(time, "time", lambda: now + 400)
    assert db.run(PID) != old


def test_users_of_one_role_do_not_see_each_others_queries(support):
    with psycopg.connect(login("PG_URL_SUPPORT").replace("+psycopg", "")) as other:
        other.execute("SELECT 'Jane Doe'")
        assert support.run("SELECT count(*) > 1, string_agg(query, '') FROM pg_stat_activity"
                           " WHERE usename = current_user") == "(True, '')"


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


@pytest.mark.parametrize("sql", [
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT pg_ls_dir('/')",
    "SELECT lo_import('/etc/passwd')",
    "SELECT lo_export(1, '/tmp/copy')",
    "SELECT lo_from_bytea(0, 'x')",
    "SELECT rolpassword FROM pg_authid",
    "SELECT pg_reload_conf()",
    "SELECT pg_terminate_backend(pg_backend_pid())",
    "SELECT pg_cancel_backend(pg_backend_pid())",
    "SELECT pg_advisory_lock(g) FROM generate_series(1, 100000) g",  # without locks, no session can read a table
    "SELECT pg_try_advisory_xact_lock_shared(1, 2)",
    "SELECT pg_logical_emit_message(false, 'x', 'y')",  # writes to the disk of the server
    "SELECT pg_create_physical_replication_slot('x', true)",
    "SELECT set_config('transaction_read_only', 'off', true)",
    "SELECT query_to_xml('DELETE FROM account', true, false, '')",
    "SELECT 1 INTO TEMP copied",
    "SELECT * FROM account FOR UPDATE",
])
def test_no_function_reaches_outside_the_tables(support, sql):
    assert re.match(r"ERROR: (permission denied|cannot execute|.* is not allowed|.* must be set before)", support.run(sql))


def test_a_role_cannot_fill_the_disk_with_temporary_files(support):
    assert support.run("SELECT current_setting('temp_file_limit')") == "('1GB',)"
    assert "permission denied" in support.run("SELECT set_config('temp_file_limit', '-1', true)")


def test_a_superuser_is_refused():
    # no grant limits a superuser: one SELECT can read the files of the server and the password hashes
    with pytest.raises(QueryError, match="has rights on the server"):
        Database(login("PG_ADMIN_URL"))


@pytest.mark.parametrize("right", ["SUPERUSER", "REPLICATION"])  # replication reads the changes of every table
def test_a_login_that_can_switch_to_such_a_role_is_refused(admin, right):
    admin.execute(f"ALTER ROLE boss {right}; GRANT boss TO support WITH INHERIT FALSE")
    with pytest.raises(QueryError, match="has rights on the server"):
        Database(login("PG_URL_SUPPORT"))


@pytest.mark.parametrize("grant", [
    "GRANT INSERT ON mistakes.staff TO support",
    "GRANT UPDATE (id) ON mistakes.staff TO support",
    "GRANT DELETE ON mistakes.staff TO boss; GRANT boss TO support WITH INHERIT FALSE",
])
def test_a_login_that_can_change_data_is_refused(admin, grant):
    db = Database(login("PG_URL_SUPPORT"))
    admin.execute(grant)
    with pytest.raises(QueryError, match="can change data: mistakes.staff"):
        db.check_grants()  # also before each question, not only at the start


@pytest.fixture(scope="module")
def cheap():
    return Database(PG_URL, tables=["account"], timeout=1.0, max_cost=100_000)


EXPENSIVE = "SELECT count(*) FROM account a, account b, account c"


def test_an_expensive_query_does_not_start(cheap):
    start = time.monotonic()
    assert cheap.run(EXPENSIVE).startswith("ERROR: this query is too expensive for the database")
    assert time.monotonic() - start < 0.5


@pytest.mark.parametrize("sql", ["SELECT * FROM client", "SELECT count(*) FROM client WHERE birth_date > '1970-01-01'", "SELECT count(*) FROM trans"])
def test_with_hidden_rows_the_model_learns_that_something_is_closed(sql):
    db = Database(login("PG_URL_SUPPORT"), {"open": "all", "rows": "hidden"})
    assert "is not open; use only what describe_table shows" in db.run(sql)


def test_a_query_without_an_estimate_does_not_start(cheap, monkeypatch):
    monkeypatch.setattr("sqlagent.db.check_single_select", lambda sql: None)  # as if a statement passed this check by a mistake
    assert cheap.run("SHOW server_version").startswith("ERROR: syntax error")


def test_the_model_learns_the_reason_also_with_hidden_rows():
    db = Database(PG_URL, {"open": "all", "rows": "hidden"}, timeout=1.0, max_cost=100_000)
    assert db.run(EXPENSIVE).startswith("ERROR: this query is too expensive for the database")


@pytest.mark.parametrize("sql", ["SELECT count(*) FROM account;", "(SELECT count(*) FROM account)",
                                 "-- note\nSELECT count(*) FROM account WHERE frequency LIKE '%m%'"])
def test_a_normal_query_passes_the_cost_limit(cheap, sql):
    assert cheap.run(sql) == "(4500,)"


def test_the_cost_limit_changes_only_the_line_number_of_an_error(cheap, pg):
    assert cheap.run("SELECT nothing FROM account").replace("LINE 2:", "LINE 1:") == pg.run("SELECT nothing FROM account")
    assert cheap.run("SELECT pg_sleep(3)") == "ERROR: timeout"


def test_big_rows_cannot_fill_the_memory(pg):
    assert pg.run("SELECT repeat('a', 1000000) FROM generate_series(1, 20)").startswith("ERROR: the result is too big")


def test_rows_that_tie_with_the_last_row(pg):
    sql = "SELECT account_id FROM account ORDER BY {} LIMIT 1"
    assert ties(sql.format("frequency"), pg) > 1000 and ties(sql.format("account_id"), pg) == 0
    grouped = "SELECT district_id, count(*) AS n FROM account GROUP BY district_id ORDER BY n DESC, district_id LIMIT {}"
    counts = [r[1] for r in pg.execute(grouped.format(1000))]
    n = next(i for i in range(1, len(counts)) if counts[i - 1] == counts[i])
    assert ties(grouped.format(n), pg) == counts[n:].count(counts[n])


def test_a_count_of_rows_that_is_not_a_count_of_things(pg):
    found = repeats("How many districts have an account?", "SELECT count(*) FROM account AS A", pg)
    assert found and found["table"] == "district" and found["different"] <= 77 < found["rows"]


MONEY = "SELECT SUM(CAST(x AS REAL)) FROM (VALUES ('26276.56'), ('1000000.01'), ('0.02')) AS t(x)"


def test_a_sum_of_money_keeps_its_cents_and_the_person_sees_the_same_query(pg):
    result = agent(FakeClient([reply(tool_calls=[call("run_sql", {"query": MONEY})]), reply(f"<sql>{MONEY}</sql>")]), "q", "", pg)
    assert "1026276.59" in result.steps[0]["output"]
    assert "DOUBLE PRECISION" in result.sql
    assert round(pg.execute(result.sql)[0][0], 6) == 1026276.59


def test_a_formula_works_on_postgresql():
    metrics = {"clients": {"rows_of": "client", "note": "n", "sql": "COUNT(client.client_id) FILTER (WHERE district.a3 <> 'Prague')"}}
    db = Database(PG_URL, {"metrics": metrics}, tables=["account", "client", "district"], timeout=5.0)
    sql, used = expand('SELECT d.a2 AS "Town", METRIC(clients) FROM client c JOIN district AS d USING (district_id) GROUP BY 1 ORDER BY "Town"', db)
    assert used == ["clients"] and db.execute(sql) == [("Town 1", 0), ("Town 2", 1)]
    with pytest.raises(SafeError, match="counts a row of client more than one time"):
        expand("SELECT METRIC(clients) FROM client c JOIN district d USING (district_id) JOIN account a USING (district_id)", db)
    each = "WITH Towns AS (SELECT d.district_id, METRIC(clients) AS n FROM client c JOIN district d USING (district_id) GROUP BY 1)"
    assert db.execute(expand(f"{each} SELECT SUM(T.n) FROM Towns AS T JOIN district d USING (district_id)", db)[0]) == [(1,)]
    share = f"{each} SELECT d.a2, n / SUM(n) OVER () FROM Towns JOIN district d USING (district_id) ORDER BY 1"
    assert [float(n) for _, n in db.execute(expand(share, db)[0])] == [0, 1]
    with pytest.raises(SafeError, match="adds up a result of METRIC more than one time"):
        expand(f"{each} SELECT SUM(T.n) FROM Towns AS T JOIN account a USING (district_id)", db)
    rollup = "SELECT d.a2, METRIC(clients) FROM client c JOIN district d USING (district_id) GROUP BY ROLLUP (d.a2)"
    assert len(db.execute(expand(rollup, db)[0])) == 3
    with pytest.raises(QueryError, match="clients"):  # the server reads the formula at the start, also its types
        Database(PG_URL, {"metrics": {"clients": metrics["clients"] | {"sql": "SUM(client.gender)"}}}, timeout=5.0)
