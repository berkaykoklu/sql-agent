import os
import sqlite3

import pytest

from demo.make_demo import make
from sqlagent.catalog import load
from sqlagent.db import Database, QueryError
from sqlagent.path import path


@pytest.fixture(scope="module")
def file(tmp_path_factory):
    file = tmp_path_factory.mktemp("path") / "shop.sqlite"
    make(file)
    return file


@pytest.fixture(scope="module")
def shop(file):
    return Database.sqlite(file, load("demo/shop.json"))


def draw(sql, db) -> list[dict]:
    found = path(sql, db, db.fetch(sql)[1])
    assert found
    return found["blocks"]


def steps(block):
    return [(s["op"], s["rows"]) for s in block["steps"]]


TOP = """SELECT p.name, SUM(r.quantity) AS pieces FROM returns r JOIN products p ON p.product_id = r.product_id
         WHERE p.category = 'Shoes' GROUP BY p.name ORDER BY pieces DESC LIMIT 3"""


def test_each_step_has_the_real_row_count(shop, file):
    [block] = draw(TOP, shop)
    con = sqlite3.connect(file)

    def one(sql):
        return con.execute(sql).fetchone()[0]

    joined = "FROM returns r JOIN products p ON p.product_id = r.product_id"
    assert {t["name"]: t["rows"] for t in block["tables"]} == {"returns": one("SELECT count(*) FROM returns"), "products": 25}
    assert steps(block) == [
        ("join", one(f"SELECT count(*) {joined}")),
        ("filter", one(f"SELECT count(*) {joined} WHERE p.category = 'Shoes'")),
        ("group", one(f"SELECT count(DISTINCT p.name) {joined} WHERE p.category = 'Shoes'")),
        ("sort", None), ("limit", 3)]
    assert block["steps"][1]["text"] == "products.category = 'Shoes'"
    assert block["steps"][2]["calculations"] == ["SUM(returns.quantity)"]
    assert block["columns"] == ["name", "pieces"] and block["rows"] == shop.fetch(TOP)[1]


def test_the_sample_rows_belong_together_and_go_into_the_first_answers(shop):
    [block] = draw(TOP, shop)
    returns, products = block["tables"]
    assert (len(block["links"]), block["removed"], block["to"]) == (6, 2, [0, 0, 1, 1, None, None])
    names = set()
    for r, p in block["links"][:4]:
        left = dict(zip(returns["columns"], returns["sample"][r], strict=True))
        right = dict(zip(products["columns"], products["sample"][p], strict=True))
        assert left["product_id"] == right["product_id"] and right["category"] == "Shoes"
        names.add(right["name"])
    assert names == {row[0] for row in block["rows"][:2]}
    for r, p in block["links"][4:]:  # the filter removed these two, and they are real matches too
        assert returns["sample"][r][returns["columns"].index("product_id")] == products["sample"][p][products["columns"].index("product_id")]
        assert products["sample"][p][products["columns"].index("category")] != "Shoes"
    assert products["sample"].index(products["sample"][block["links"][3][1]]) == 1  # one product, drawn once, with several returns
    join, group = block["steps"][0], block["steps"][2]

    def named(step):
        return {f"{block['tables'][i]['name']}.{block['tables'][i]['columns'][j]}" for i, j in step["uses"]}

    assert named(join) == {"returns.product_id", "products.product_id"} and named(group) == {"products.name", "returns.quantity"}


def test_two_rows_with_the_same_values_stay_two_rows(shop):
    [block] = draw(TOP.replace("p.name, SUM", "p.product_id, SUM").replace("BY p.name", "BY p.product_id"), shop)
    returns, products = block["tables"]
    kept = block["links"][:4]
    assert len({r for r, _ in kept}) == 4 > len({tuple(returns["sample"][r]) for r, _ in kept}) and len({p for _, p in kept}) == 2
    assert len(products["sample"]) <= 4


def test_the_groups_and_their_order_are_real(shop, file):
    [block] = draw(TOP.replace("GROUP BY p.name", "GROUP BY p.name HAVING pieces > 70").replace("LIMIT 3", "LIMIT 2"), shop)
    real = dict(sqlite3.connect(file).execute("""SELECT p.name, SUM(r.quantity) FROM returns r JOIN products p ON p.product_id = r.product_id
                                                 WHERE p.category = 'Shoes' GROUP BY 1"""))
    groups, ordered = block["groups"], block["sorted"]
    assert groups["columns"] == ["products.name", "SUM(returns.quantity)"]
    assert all(real[name] == pieces for name, pieces in groups["rows"] + ordered["rows"])
    kept, removed = groups["rows"][:-groups["removed"]], groups["rows"][-groups["removed"]:]
    assert groups["removed"] and all(p > 70 for _, p in kept) and all(p <= 70 for _, p in removed)
    assert [p for _, p in ordered["rows"]] == sorted((p for p in real.values() if p > 70), reverse=True)[:5]
    names = block["tables"][1]
    for (_, p), group in zip(block["links"], groups["of"], strict=True):  # each joined row goes to its own group
        assert group is None or groups["rows"][group][0] == names["sample"][p][names["columns"].index("name")]
    assert [ordered["rows"][i][0] for i, to in enumerate(ordered["to"]) if to is not None] == [r[0] for r in block["rows"]]


def test_a_query_inside_a_query_is_its_own_block(shop):
    sql = """WITH spent AS (SELECT o.customer_id, SUM(i.quantity * i.unit_price) AS total FROM orders o
             JOIN order_items i ON i.order_id = o.order_id GROUP BY o.customer_id)
             SELECT c.city, COUNT(*) AS n FROM spent s JOIN customers c ON c.customer_id = s.customer_id
             WHERE s.total > (SELECT AVG(total) FROM spent) GROUP BY c.city ORDER BY n DESC"""
    spent, average, main = draw(sql, shop)
    assert (spent["name"], spent["kind"]) == ("spent", "select") and average["tables"][0]["part"] == spent["id"]
    assert [t["part"] for t in main["tables"]] == [spent["id"], 0]
    assert f"spent.total > [part {average['id']}]" in main["steps"][1]["text"]
    assert average["count"] == 1 and spent["count"] == steps(spent)[-1][1]


def test_a_block_that_runs_for_each_row_has_no_numbers(shop):
    sql = "SELECT count(*) FROM customers c WHERE NOT EXISTS (SELECT 1 FROM orders o WHERE o.customer_id = c.customer_id)"
    inner, main = draw(sql, shop)
    assert inner["steps"][0]["text"] == "orders.customer_id = customers.customer_id"
    assert inner["each_row"] and inner["count"] is None and inner["rows"] == []
    assert not main["each_row"] and main["rows"] == shop.fetch(sql)[1]


def test_a_union_shows_its_parts(shop):
    sql = "SELECT city FROM customers WHERE segment = 'business' UNION SELECT city FROM customers WHERE segment = 'private'"
    first, second, main = draw(sql, shop)
    assert main["kind"] == "union" and main["parts"] == [first["id"], second["id"]]
    assert steps(main) == [("union", main["count"])]


def test_no_row_in_the_answer_still_shows_the_tables(shop):
    [block] = draw("SELECT order_id FROM orders WHERE status = 'lost'", shop)
    assert steps(block) == [("filter", 0)] and len(block["tables"][0]["sample"]) == block["removed"] == 2


def test_no_picture_when_the_result_is_different(shop):
    assert path("SELECT count(*) FROM orders", shop, [[1]]) is None
    assert path("not a query", shop) is None
    assert path("DELETE FROM orders", shop) is None


def test_a_private_column_is_never_read(file):
    db = Database.sqlite(file, load("demo/shop.json"))
    seen = []
    fetch = db.fetch

    def spy(sql, *args, **more):
        seen.append(sql)
        return fetch(sql, *args, **more)

    db.fetch = spy  # type: ignore[method-assign]
    sql = "SELECT city, count(*) FROM customers GROUP BY city"
    assert path(sql, db)
    with pytest.raises(QueryError):
        db.fetch("SELECT email FROM customers")
    assert not [q for q in seen[:-1] if "email" in q or "*" in q.replace("COUNT(*)", "")]


def test_the_time_limit_gives_a_picture_with_fewer_numbers(shop, monkeypatch):
    clock = iter([0.0, 0.0, 0.0, *[99.0] * 99])
    monkeypatch.setattr("sqlagent.path.time.monotonic", lambda: next(clock))
    found = path(TOP, shop)
    assert found and found["blocks"][0]["rows"] and found["blocks"][0]["steps"][0]["rows"] is None


@pytest.mark.skipif("PG_URL" not in os.environ, reason="PG_URL is not set")
def test_the_same_picture_on_postgresql():
    db = Database(os.environ["PG_URL"])
    ctes = """WITH "returns" AS (SELECT 1 AS id, 4 AS product_id, 2 AS quantity, DATE '2026-01-02' AS "Return Day"
              UNION ALL SELECT 2, 4, 2, DATE '2026-01-02' UNION ALL SELECT 3, 9, 1, NULL),
              products AS (SELECT 4 AS product_id, 'Shoe 100%' AS name UNION ALL SELECT 9, 'Pot' UNION ALL SELECT 7, 'Lamp')"""
    sql = ctes + """ SELECT p.name, r."Return Day", SUM(r.quantity) AS pieces FROM "returns" r JOIN products p USING (product_id)
              WHERE p.name NOT LIKE 'x%' GROUP BY p.name, r."Return Day" ORDER BY pieces DESC LIMIT 1"""
    main = draw(sql, db)[-1]
    assert steps(main) == [("join", 3), ("filter", 3), ("group", 2), ("sort", None), ("limit", 1)]
    assert main["rows"] == [["Shoe 100%", "2026-01-02", 4]] and len(main["links"]) == 2
