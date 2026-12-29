import sqlite3

import pytest

from demo.make_demo import make
from sqlagent.catalog import load
from sqlagent.db import Database
from sqlagent.sources import assumed_rates, repeats, sources, ties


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


@pytest.fixture(scope="module")
def heroes(tmp_path_factory):
    path = tmp_path_factory.mktemp("ties") / "heroes.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE hero (id INTEGER PRIMARY KEY, name TEXT, team TEXT, speed INTEGER, born TEXT)")
        conn.executemany("INSERT INTO hero VALUES (?, ?, ?, ?, NULL)", [
            (1, "Ada", "red", 100), (2, "Bo", "red", 100), (3, "Cy", "blue", 100), (4, "Di", "blue", 90), (5, "Di", "blue", 90), (6, "Ed", "green", 80)])
        conn.execute("UPDATE hero SET born = '2000-01-0' || id")
    conn.close()
    return Database.sqlite(path)


@pytest.mark.parametrize(("sql", "more"), [
    ("SELECT name FROM hero ORDER BY speed DESC LIMIT 1", 2), ("SELECT name FROM hero ORDER BY speed DESC LIMIT 2", 1),
    ("SELECT * FROM hero AS h ORDER BY h.speed DESC LIMIT 1;", 2), ("SELECT name, speed AS s FROM hero ORDER BY s DESC LIMIT 1", 2),
    ("SELECT name, speed FROM hero ORDER BY 2 DESC LIMIT 1", 2), ("WITH h AS (SELECT * FROM hero) SELECT name FROM h ORDER BY speed DESC LIMIT 1", 2),
    ("SELECT team, max(speed) FROM hero GROUP BY team ORDER BY max(speed) DESC LIMIT 1", 1),
    ("SELECT DISTINCT name, speed FROM hero ORDER BY speed DESC LIMIT 1", 2),
    # a later key such as the name or the id only makes the order stable; a date or a second measure decides
    ("SELECT name FROM hero ORDER BY speed DESC, id LIMIT 1", 2), ("SELECT name FROM hero ORDER BY speed DESC, born LIMIT 1", 0),
    ("SELECT name FROM hero ORDER BY speed DESC, name LIMIT 1", 2), ("SELECT name FROM hero ORDER BY speed DESC, id DESC LIMIT 1", 0),
    # no tie at the end, or the other rows look the same as the row that the person sees
    ("SELECT name FROM hero ORDER BY speed DESC LIMIT 3", 0), ("SELECT name FROM hero ORDER BY speed LIMIT 1", 0), ("SELECT name FROM hero ORDER BY speed DESC LIMIT 4", 0),
    ("SELECT speed FROM hero ORDER BY speed DESC LIMIT 1", 0), ("SELECT name FROM hero ORDER BY speed DESC LIMIT 100", 0),
    # no first rows of an order, or a form that the check does not read
    ("SELECT name FROM hero", 0), ("SELECT name FROM hero LIMIT 1", 0), ("SELECT name FROM hero ORDER BY speed DESC", 0), ("SELECT name FROM hero ORDER BY speed LIMIT 0", 0),
    ("SELECT name FROM hero ORDER BY speed DESC LIMIT 1 OFFSET 1", 0), ("SELECT DISTINCT team FROM hero ORDER BY speed DESC LIMIT 1", 0),
    ("SELECT name FROM hero UNION SELECT team FROM hero ORDER BY 1 LIMIT 1", 0), ("SELECT nothing FROM hero ORDER BY 1 LIMIT 1", 0), ("not sql (", 0), ("", 0)])
def test_rows_that_tie_with_the_last_row(heroes, sql, more):
    assert ties(sql, heroes) == more


def test_the_check_for_a_tie_stays_in_the_open_columns(heroes, tmp_path):
    path = tmp_path / "closed.sqlite"
    with sqlite3.connect(path) as conn:
        conn.executescript("CREATE TABLE pay (name TEXT, salary INTEGER); INSERT INTO pay VALUES ('Ada', 5), ('Bo', 5);")
    conn.close()
    assert ties("SELECT name FROM pay ORDER BY salary DESC LIMIT 1", Database.sqlite(path)) == 1
    closed = Database.sqlite(path, {"tables": {"pay": {"open": ["name"]}}})
    assert list(closed.columns()["pay"]) == ["name"]
    assert ties("SELECT name FROM pay ORDER BY salary DESC LIMIT 1", closed) == 0


@pytest.fixture(scope="module")
def club(tmp_path_factory):
    path = tmp_path_factory.mktemp("repeats") / "club.sqlite"
    with sqlite3.connect(path) as conn:
        conn.executescript("""CREATE TABLE players (id INTEGER PRIMARY KEY, name TEXT, coach_id INTEGER REFERENCES players(id));
            CREATE TABLE Ratings (rating_id INTEGER PRIMARY KEY, player INTEGER REFERENCES players(id), foot TEXT);
            CREATE TABLE siparis_kalemi (id INTEGER PRIMARY KEY, player_id INTEGER REFERENCES players(id));
            INSERT INTO players VALUES (1, 'Ada', NULL), (2, 'Bo', 1), (3, 'Cy', 1);
            INSERT INTO Ratings VALUES (1, 1, 'left'), (2, 1, 'left'), (3, 1, 'left'), (4, 2, 'left'), (5, 3, 'right');
            INSERT INTO siparis_kalemi VALUES (1, 1), (2, 1);""")
    conn.close()
    return Database.sqlite(path)


LEFT = "SELECT count(*) FROM Ratings WHERE foot = 'left'"
FOUND = {"table": "players", "rows": 4, "different": 2}


@pytest.mark.parametrize(("question", "sql", "found"), [
    ("How many players prefer the left foot?", LEFT, FOUND), ("What is the number of left-footed players?", LEFT, None),  # the third word: too far
    ("Kaç players sol ayaklı?", LEFT, FOUND), ("HOW MANY good players are there?", LEFT, FOUND),
    ("How many players?", "SELECT count(R.rating_id) AS n FROM Ratings AS R JOIN players AS p ON p.id = R.player WHERE R.foot = 'left'", FOUND),
    ("What percentage of players prefer the left foot?", "SELECT 100.0 * sum(foot = 'left') / count(*) FROM Ratings", FOUND | {"rows": 5, "different": 3}),
    ("How many players for each foot?", "SELECT foot, sum(CASE WHEN foot = 'left' THEN 1 ELSE 0 END) FROM Ratings GROUP BY foot", FOUND | {"rows": 5, "different": 3}),
    # the SQL counts players, or the question asks for another thing
    ("How many players prefer the left foot?", "SELECT count(DISTINCT player) FROM Ratings WHERE foot = 'left'", None),
    ("How many players are there?", "SELECT count(*) FROM players", None), ("How many players have a coach?", "SELECT count(*) FROM players AS p JOIN players AS c ON c.id = p.coach_id", None),
    ("How many players prefer the right foot?", "SELECT count(*) FROM Ratings WHERE foot = 'right'", None),
    ("How many ratings do the players have?", LEFT, None), ("How many times did players get a rating?", LEFT, None), ("Which players are left-footed?", LEFT, None),
    ("How many ratings has each of the players?", "SELECT player, count(*) FROM Ratings GROUP BY player", None),
    ("How many players have 2 ratings?", "SELECT count(*) FROM (SELECT player FROM Ratings GROUP BY player HAVING count(*) > 1)", None),
    ("How many players are there?", "SELECT sum(rating_id) FROM Ratings", None),
    # the check cannot read it
    ("How many players?", "SELECT count(*) FROM nothing", None), ("How many players?", "SELECT 1", None), ("How many players?", "not sql (", None), ("How many players?", "", None)])
def test_a_count_of_rows_that_is_not_a_count_of_things(club, question, sql, found):
    assert repeats(question, sql, club) == found


def test_a_table_name_of_two_words_and_a_turkish_question(club):
    sql = "SELECT count(*) FROM siparis_kalemi AS s JOIN players AS p JOIN Ratings AS r ON r.player = p.id AND s.player_id = p.id"
    assert repeats("Kaç sipariş kalemi var?", sql, club) == {"table": "siparis_kalemi", "rows": 6, "different": 2}
