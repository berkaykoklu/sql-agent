import sqlite3

import pytest

from demo.make_demo import make
from sqlagent.catalog import load
from sqlagent.db import Database
from sqlagent.sources import assumed_rates, sources


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    path = tmp_path_factory.mktemp("sources") / "shop.sqlite"
    make(path)
    return path


@pytest.fixture(scope="module")
def shop(path):
    return Database.sqlite(path, load("demo/shop.json"))


def read(sql, db) -> dict:
    found = sources(sql, db)
    assert found
    return found


def used(found):
    return {t["name"]: {c["name"] for c in t["columns"]} for t in found["tables"]}


def test_a_join_shows_the_tables_the_columns_the_link_and_the_filter(shop):
    found = read("""SELECT p.category, SUM(i.quantity * i.unit_price) AS revenue FROM order_items i
        JOIN products p ON p.product_id = i.product_id JOIN orders o USING (order_id)
        WHERE o.status <> 'X' AND quantity > 1 GROUP BY 1 ORDER BY revenue DESC""", shop)
    assert used(found) == {"order_items": {"quantity", "unit_price", "product_id", "order_id"},
                           "products": {"category", "product_id"}, "orders": {"order_id", "status"}}
    assert {frozenset((".".join(a), ".".join(b))) for a, b in found["joins"]} == {
        frozenset(("products.product_id", "order_items.product_id")), frozenset(("order_items.order_id", "orders.order_id"))}
    assert found["filters"] == ["orders.status <> 'X'", "order_items.quantity > 1"]
    assert found["calculations"] == ["SUM(order_items.quantity * order_items.unit_price)"]


def test_a_used_column_brings_the_note_of_the_catalog(shop):
    [orders] = read("SELECT count(*) FROM orders WHERE status = 'D'", shop)["tables"]
    assert orders["columns"] == [{"name": "status", "note": "values: D = delivered, S = shipped, P = in preparation, X = cancelled"}]


def test_a_name_from_a_with_clause_is_not_a_table(shop):
    found = read("""WITH buyers AS (SELECT DISTINCT customer_id AS who FROM orders)
        SELECT count(*) FROM customers c WHERE NOT EXISTS (SELECT 1 FROM buyers b WHERE b.who = c.customer_id)""", shop)
    assert used(found) == {"orders": {"customer_id"}, "customers": {"customer_id"}}


def test_the_same_table_two_times_is_one_source(shop):
    found = read("SELECT a.name FROM products a JOIN products b ON a.category = b.category WHERE b.name = 'Desk Lamp'", shop)
    assert used(found) == {"products": {"name", "category"}}


@pytest.mark.parametrize("sql", ["", "SELECT (", "not sql at all ;;"])
def test_sql_that_cannot_be_read_gives_no_sources_and_no_error(shop, sql):
    assert sources(sql, shop) is None


def test_the_sources_are_the_columns_that_sqlite_reads(shop, path):
    """SQLite itself reports each column that a query reads. The parser must find the same ones."""
    sql = """SELECT city, count(DISTINCT o.order_id) FROM customers LEFT JOIN orders o ON o.customer_id = customers.customer_id
        WHERE segment = 'business' AND o.order_id IN (SELECT order_id FROM returns WHERE reason LIKE 'wrong%') GROUP BY city"""
    reads = set()

    def note(action, table, column, *_):
        if action == sqlite3.SQLITE_READ:
            reads.add((table, column))
        return sqlite3.SQLITE_OK

    with sqlite3.connect(path) as conn:
        conn.set_authorizer(note)
        conn.execute(sql)
    assert {(t, c) for t, columns in used(read(sql, shop)).items() for c in columns} == reads


@pytest.mark.parametrize(("sql", "assumed"), [
    ("SELECT sum(price * 1.20) FROM t", ["1.20"]), ("SELECT sum(price) * (1 + 0.18) FROM t", ["0.18"]), ("SELECT price * 118 / 100 FROM t", ["118"]),
    ("SELECT price / 1.18 FROM t", ["1.18"]), ("WITH r AS (SELECT 0.18 AS vat) SELECT price * r.vat FROM t, r", ["0.18"]),
    ("SELECT price * CASE WHEN kind = 8 THEN 1.08 ELSE 1.18 END FROM t", ["1.08", "1.18"]), ("SELECT price * coalesce(rate, 35.5) FROM t", ["35.5"]),
    ("SELECT price * 1.18, cost * 1.18 FROM t", ["1.18"]),
    # no rate: a unit, a filter, a rounding, a position, a year, a text
    ("SELECT 100.0 * count(*) / 12 / 365.25 FROM t WHERE price > 0.18 LIMIT 18", []), ("SELECT round(avg(price), 18), substr(name, 18) FROM t", []),
    ("SELECT CASE WHEN rate = 0.18 THEN 1 ELSE 18 END FROM t", []), ("SELECT '1.18', year + 18 FROM t", []), ("SELECT price * (1 - discount / 100) FROM t", []),
    ("not sql (", []), ("", [])])
def test_a_rate_that_nobody_gave(shop, sql, assumed):
    assert assumed_rates(sql, shop, ["How much with tax?"]) == assumed


@pytest.mark.parametrize("said", ["with 18% tax", "%18 KDV ile", "a rate of 0.18", "0,18 oranla", "multiply by 1.18"])
def test_a_rate_from_the_question_is_not_assumed(shop, said):
    assert assumed_rates("SELECT price * 1.18, price * 0.18, price * (1 + 0.18) FROM t", shop, [said]) == []


def test_a_rate_from_a_rule_or_a_note_is_not_assumed(path):
    db = Database.sqlite(path, {"open": "all", "rules": ["VAT is 18 percent."], "tables": {"orders": {"description": "The shop keeps 7.5% of an order."}}})
    assert assumed_rates("SELECT price * 1.18 * 0.95 * 0.075 FROM t", db, []) == ["0.95"]
