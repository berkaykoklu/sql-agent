"""The model writes METRIC(name), and our code puts the formula that the company approved into the SQL."""
import re

import pytest

from demo.make_demo import make
from sqlagent.catalog import load
from sqlagent.db import Database, QueryError, SafeError
from sqlagent.formulas import expand

NET = {"names": ["net ciro", "net satış"], "rows_of": "order_items", "unit": "EUR", "approved_by": "finance", "note": "Without cancelled orders.",
       "sql": "SUM(order_items.quantity * order_items.unit_price) FILTER (WHERE orders.status <> 'X')"}
METRICS = {
    "net_revenue": NET,
    "rise": {"rows_of": "order_items", "note": "n", "sql": "order_items.unit_price - products.price"},
    "buyers": {"rows_of": "orders", "note": "n", "sql": "COUNT(DISTINCT orders.customer_id)"},
    "all_sales": {"rows_of": "order_items", "note": "n", "sql": "total(order_items.quantity * order_items.unit_price)"},
    "best_price": {"rows_of": "order_items", "note": "n", "sql": "MAX(order_items.unit_price)"},
}
SALES = "FROM order_items i JOIN orders o ON o.order_id = i.order_id"
RETURNED = f"{SALES} JOIN returns r ON r.order_id = o.order_id"


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    path = tmp_path_factory.mktemp("formulas") / "shop.sqlite"
    make(path)
    return path


def opened(path, metrics) -> Database:
    return Database.sqlite(path, load("demo/shop.json") | {"metrics": metrics})


@pytest.fixture(scope="module")
def shop(path):
    return opened(path, METRICS)


def rows(db, sql):
    return db.execute(expand(sql, db)[0])


def test_the_formula_gets_the_aliases_of_its_select_and_the_rest_stays(shop):
    sql, used = expand(f"SELECT  METRIC(net_revenue) /* keep */ {SALES}", shop)
    assert used == ["net_revenue"]
    assert sql == f"SELECT  (SUM(i.quantity * i.unit_price) FILTER (WHERE o.status <> 'X')) /* keep */ {SALES}"
    assert shop.execute(sql) == shop.execute(f"SELECT SUM(i.quantity * i.unit_price) {SALES} WHERE o.status <> 'X'")


@pytest.mark.parametrize("sql", [
    "SELECT metric( Net_Revenue ) FROM order_items JOIN orders ON orders.order_id = order_items.order_id",
    'SELECT METRIC(net_revenue) FROM order_items AS "my items" JOIN orders AS "o" ON "o".order_id = "my items".order_id',
    f"WITH x AS (SELECT o.customer_id AS c, METRIC(net_revenue) AS n {SALES} GROUP BY 1) SELECT SUM(n) FROM x",
    f"SELECT SUM(n) FROM (SELECT METRIC(net_revenue) AS n {SALES} WHERE o.channel = 'app' UNION ALL SELECT METRIC(net_revenue) {SALES} WHERE o.channel <> 'app')",
])
def test_each_place_of_a_formula_gives_the_same_total(shop, sql):
    [[total]] = shop.execute(f"SELECT SUM(i.quantity * i.unit_price) {SALES} WHERE o.status <> 'X'")
    assert rows(shop, sql)[0][0] == pytest.approx(total)


def test_a_formula_with_a_minus_keeps_its_meaning(shop):
    source = "FROM order_items i JOIN products p ON p.product_id = i.product_id ORDER BY i.order_id, i.product_id LIMIT 5"
    assert rows(shop, f"SELECT 100 * METRIC(rise) {source}") == shop.execute(f"SELECT 100 * (i.unit_price - p.price) {source}")


@pytest.mark.parametrize("sql", ["SELECT 'METRIC(net_revenue)' AS a", "SELECT 1 -- METRIC(net_revenue)", "SELECT 1", "", "not SQL"])
def test_a_query_without_a_formula_does_not_change(shop, sql):
    assert expand(sql, shop) == (sql, [])


def test_a_catalog_without_formulas_changes_nothing(path):
    plain = Database.sqlite(path, load("demo/shop.json") | {"metrics": {}})
    assert expand("SELECT METRIC(net_revenue) FROM orders", plain) == ("SELECT METRIC(net_revenue) FROM orders", [])


@pytest.mark.parametrize(("sql", "says"), [
    ("SELECT METRIC(profit) FROM order_items", "no formula has the name profit. The names are: all_sales, best_price, buyers, net_revenue, rise"),
    ("SELECT METRIC('net_revenue') FROM order_items", "write METRIC(name)"),
    ("SELECT METRIC(o.net_revenue) FROM orders o", "write METRIC(name)"),
    ("SELECT METRIC() FROM orders o", "write METRIC(name)"),
    ("SELECT METRIC(net_revenue) FROM order_items", "METRIC(net_revenue) needs the table orders in the FROM of its own SELECT"),
    ("WITH orders AS (SELECT 1 AS order_id) SELECT METRIC(net_revenue) FROM order_items JOIN orders USING (order_id)", "needs the table orders"),
    ("SELECT METRIC(net_revenue) FROM order_items i JOIN orders o USING (order_id) JOIN orders b USING (order_id)", "orders is there two times"),
    (f"SELECT METRIC(net_revenue) OVER () {SALES}", "cannot have OVER or FILTER"),
    (f"SELECT METRIC(net_revenue) FILTER (WHERE i.quantity > 1) {SALES}", "cannot have OVER or FILTER"),
    ("SELECT METRIC(net_revenue FROM orders", "cannot read"),
])
def test_a_wrong_use_is_refused_with_a_text_for_the_model(shop, sql, says):
    with pytest.raises(SafeError, match=re.escape(says)):
        expand(sql, shop)


@pytest.mark.parametrize("sql", [
    f"SELECT METRIC(net_revenue) {RETURNED}",
    f"SELECT r.reason, METRIC(net_revenue) {RETURNED} GROUP BY r.reason",
    f"WITH x AS (SELECT METRIC(net_revenue) AS n {RETURNED}) SELECT n FROM x",
    f"WITH back AS (SELECT order_id FROM returns) SELECT METRIC(net_revenue) {SALES} JOIN back b ON b.order_id = o.order_id",
    f"SELECT o.channel, 1 {SALES} JOIN returns r ON r.order_id = o.order_id GROUP BY 1 HAVING METRIC(net_revenue) > 5",
    f"SELECT SUM(METRIC(rise)) {RETURNED} JOIN products p ON p.product_id = i.product_id",
    f"SELECT total(METRIC(rise)) {RETURNED} JOIN products p ON p.product_id = i.product_id",
    f"SELECT METRIC(all_sales) {RETURNED}",
    f"SELECT METRIC(net_revenue), o.channel AS ch {RETURNED} WHERE ch <> 'zz'",
    f"SELECT r.reason AS why, METRIC(net_revenue) {RETURNED} GROUP BY upper(why)",
    f"SELECT o.*, METRIC(net_revenue) {RETURNED} GROUP BY 1",
    f"WITH b AS (SELECT 1 AS why) SELECT r.reason AS why, METRIC(net_revenue) {RETURNED} GROUP BY why",
    f"SELECT r.return_id AS reason, METRIC(net_revenue) {SALES} JOIN (SELECT * FROM returns) r ON r.order_id = o.order_id GROUP BY reason",
    # the rows of a formula that another SELECT adds up
    f"SELECT SUM(x) FROM (SELECT METRIC(rise) AS x {RETURNED} JOIN products p ON p.product_id = i.product_id)",
    f"WITH a AS (SELECT METRIC(rise) AS x {RETURNED} JOIN products p ON p.product_id = i.product_id) SELECT SUM(x) FROM a",
])
def test_a_join_that_repeats_rows_is_refused(shop, sql):
    with pytest.raises(SafeError, match="counts a row of order_items more than one time"):
        expand(sql, shop)


EACH = f"WITH x AS (SELECT o.order_id, METRIC(net_revenue) AS n {SALES} GROUP BY 1)"


@pytest.mark.parametrize("sql", [
    f"{EACH} SELECT SUM(n) FROM x JOIN returns r ON r.order_id = x.order_id",
    f"{EACH} SELECT r.reason, AVG(a.n) FROM x a JOIN returns r ON r.order_id = a.order_id GROUP BY 1",
    f"{EACH}, y AS (SELECT * FROM x) SELECT SUM(y.n) FROM y JOIN returns r ON r.order_id = y.order_id",
    f"SELECT SUM(x.n) FROM (SELECT o.order_id, METRIC(net_revenue) AS n {SALES} GROUP BY 1) x JOIN returns r ON r.order_id = x.order_id",
    f"{EACH} SELECT DISTINCT SUM(n) OVER () FROM x JOIN returns r ON r.order_id = x.order_id",
])
def test_a_later_join_that_repeats_a_result_is_refused(shop, sql):
    with pytest.raises(SafeError, match="adds up a result of METRIC more than one time"):
        expand(sql, shop)


@pytest.mark.parametrize("sql", [
    f"{EACH} SELECT SUM(n) FROM x",
    f"{EACH} SELECT c.city, SUM(n) FROM x JOIN orders o ON o.order_id = x.order_id JOIN customers c ON c.customer_id = o.customer_id GROUP BY 1",
    f"{EACH} SELECT order_id, 100.0 * n / SUM(n) OVER () FROM x",
    f"{EACH} SELECT x.order_id, 100.0 * n / SUM(n) OVER () FROM x JOIN orders o ON o.order_id = x.order_id",
    f"{EACH} SELECT MAX(n), COUNT(r.return_id) FROM x JOIN returns r ON r.order_id = x.order_id",
    f"{EACH}, back AS (SELECT order_id, count(*) AS b FROM returns GROUP BY 1) SELECT SUM(n), SUM(b) FROM x JOIN back ON back.order_id = x.order_id",
    f"{EACH} SELECT n FROM x JOIN returns r ON r.order_id = x.order_id",
    f"SELECT count(*) FROM orders WHERE order_id IN (SELECT o.order_id {RETURNED} JOIN products p ON p.product_id = i.product_id WHERE METRIC(rise) < 0)",
    f"SELECT substr(o.order_date, 1, 7) AS month, METRIC(net_revenue) {SALES} GROUP BY 1",
    f"SELECT substr(o.order_date, 1, 7) AS month, METRIC(net_revenue) {SALES} GROUP BY month ORDER BY 2 DESC LIMIT 3",
    f"SELECT METRIC(net_revenue) AS n, o.channel {SALES} GROUP BY 2",
    f"SELECT channel, METRIC(net_revenue) {SALES} WHERE quantity > 1 GROUP BY channel",  # columns without a table
    f"SELECT o.channel AS status, METRIC(net_revenue) {SALES} GROUP BY status",  # the column of orders, not the alias
    # an order with two reasons is one time in each of them
    f"SELECT r.reason, METRIC(net_revenue) {SALES} JOIN (SELECT DISTINCT order_id, reason FROM returns) r ON r.order_id = o.order_id GROUP BY 1",
    f"SELECT METRIC(buyers) {RETURNED}",  # different customers: a repeated row changes nothing
    f"SELECT METRIC(best_price) {RETURNED}",
    f"SELECT MAX(METRIC(rise)) {RETURNED} JOIN products p ON p.product_id = i.product_id",
    f"SELECT METRIC(rise) {RETURNED} JOIN products p ON p.product_id = i.product_id",  # a list, not a total
    "SELECT METRIC(net_revenue) FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id AND i.quantity > 3",  # empty keys
])
def test_a_right_query_gives_no_false_alarm(shop, sql):
    assert rows(shop, sql)


def test_a_formula_in_the_filter_works_with_the_check(shop):
    joined = f"{SALES} JOIN products p ON p.product_id = i.product_id WHERE METRIC(rise) < 0"
    assert rows(shop, f"SELECT METRIC(net_revenue) {joined}")[0][0] > 0


@pytest.mark.parametrize("sql", [
    f"SELECT c.city, (SELECT METRIC(net_revenue) {SALES} WHERE o.customer_id = c.customer_id) FROM customers c",
    f"SELECT c.city, (SELECT METRIC(net_revenue) {RETURNED} WHERE o.order_date < signup_date) FROM customers c",
])
def test_a_total_that_we_cannot_check_is_refused(shop, sql):
    with pytest.raises(SafeError, match="in its own WITH, with GROUP BY"):
        expand(sql, shop)


def test_a_check_that_is_too_slow_refuses_the_query(shop, monkeypatch):
    monkeypatch.setattr(shop, "fetch", lambda *_, **__: (_ for _ in ()).throw(QueryError("timeout")))
    with pytest.raises(SafeError, match="cannot check"):
        expand(f"SELECT METRIC(net_revenue) {SALES}", shop)


def test_a_query_with_another_error_goes_to_the_database(shop):
    """The database says what is wrong, so the model can correct it."""
    assert "no such column" in shop.run(expand(f"SELECT METRIC(net_revenue) {SALES} WHERE o.missing = 1", shop)[0])


def test_a_very_deep_query_is_an_error_for_the_model(shop):
    for depth in (30, 44, 200, 2000):
        try:
            expand(f"SELECT {'(' * depth}METRIC(net_revenue){')' * depth} {SALES}", shop)
        except SafeError as e:
            assert "cannot read" in str(e)


def test_a_table_list_leaves_out_the_formulas_of_other_tables(path):
    db = Database.sqlite(path, load("demo/shop.json") | {"metrics": METRICS}, tables=["orders", "customers"])
    assert expand("SELECT METRIC(buyers) FROM orders", db)[1] == ["buyers"]
    with pytest.raises(SafeError, match="no formula has the name net_revenue. The names are: buyers"):
        expand(f"SELECT METRIC(net_revenue) {SALES}", db)


@pytest.mark.parametrize(("change", "says"), [
    ({"sql": "SUM(order_items.nothing)"}, "order_items.nothing"),
    ({"sql": "SUM(quantity)"}, "write the table before the column quantity"),
    ({"sql": "SUM(customers.email)"}, "customers.email"),  # closed
    ({"sql": "(SELECT 1)"}, "one expression"),
    ({"sql": "SELECT 1"}, "one expression"),
    ({"sql": "1; DROP TABLE orders"}, "one expression"),
    ({"sql": "1 FROM orders"}, "one expression"),
    ({"sql": "1, 2"}, "one expression"),
    ({"sql": "SUM(order_items.quantity) AS n"}, "one expression"),
    ({"sql": "SUM(order_items.quantity) -- all"}, "one expression"),
    ({"sql": "SUM(order_items.quantity) OVER ()"}, "one expression"),
    ({"sql": "METRIC(buyers)"}, "one expression"),
    ({"sql": "SUM(order_items.quantity"}, "one expression"),
    ({"sql": "NO_SUCH_FUNCTION(order_items.quantity)"}, "NO_SUCH_FUNCTION"),
    ({"rows_of": "sales"}, "sales"),
    ({"rows_of": None}, "rows_of"),
    ({"note": ""}, "note"),
    ({"names": "net ciro"}, "names"),
    ({"filter": "x"}, "filter"),
])
def test_a_wrong_formula_stops_the_program_at_the_start(path, change, says):
    with pytest.raises((ValueError, QueryError), match=re.escape(says)) as e:
        opened(path, {"net_revenue": NET | change})
    assert "net_revenue" in str(e.value)


@pytest.mark.parametrize("name", ["net revenue", "1st", "", "select", "current_date", "true", "null", "case", "from", "not"])
def test_a_name_that_sql_cannot_read_is_refused(path, name):
    with pytest.raises(ValueError, match="name"):
        opened(path, {name: NET})


def test_the_table_of_the_rows_needs_an_open_key(tmp_path):
    import sqlite3
    with sqlite3.connect(tmp_path / "x.sqlite") as conn:
        conn.executescript("CREATE TABLE a (id INTEGER PRIMARY KEY, n INTEGER); CREATE TABLE b (n INTEGER);")
    for table, catalog in (("b", {"open": "all"}), ("a", {"tables": {"a": {"open": ["n"]}}})):
        with pytest.raises(QueryError, match=f"key of {table}"):
            Database.sqlite(tmp_path / "x.sqlite", catalog | {"metrics": {"total": {"rows_of": table, "note": "n", "sql": f"SUM({table}.n)"}}})
