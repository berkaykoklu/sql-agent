import sqlite3
import time

import pytest

from sqlagent.db import Database
from sqlagent.similar import similar

CITIES = ["Istanbul", "İzmir", "Şanlıurfa", "Muğla", "Diyarbakır", "New York", "São Paulo", "Köln", "Bergen", "Berlin", "TR060", "2012-08-25", "201208", "EUR", "CZK"]


@pytest.mark.parametrize(("search", "found"), [
    ("ISTANBUL", ["Istanbul"]), ("İstanbul", ["Istanbul"]), ("ıstanbul", ["Istanbul"]), ("istanbul'da", ["Istanbul"]),
    ("izmir", ["İzmir"]), ("IZMIR", ["İzmir"]), ("sanliurfa", ["Şanlıurfa"]), ("SANLI", ["Şanlıurfa"]), ("mugla", ["Muğla"]),
    ("diyarbakir", ["Diyarbakır"]), ("sao paulo", ["São Paulo"]), ("koln", ["Köln"]), ("newyork", ["New York"]), ("New-York", ["New York"]),
    ("Istambul", ["Istanbul"]), ("Istnabul", ["Istanbul"]), ("Istanbull", ["Istanbul"]), ("Berln", ["Berlin"]), ("New Yrok", ["New York"]),
    ("2012-08", ["201208", "2012-08-25"]),  # the same digits
    ("TR061", []), ("2012-08-24", []), ("201209", []),  # a different digit is a different thing
    ("euro", ["EUR"]), ("USD", []), ("Paris", []), ("", []), ("'%_", []),
])
def test_a_value_that_is_written_differently(search, found):
    assert similar(search, [(c, 1) for c in CITIES]) == [(c, 1) for c in found]


def test_the_best_values_come_first_and_not_more_than_five():
    values = [("Marina", 1), ("Martina", 9), ("Mařina", 2), *((f"Marin{c}", 3) for c in "bcdefgh")]
    found = similar("marína", values)
    assert found[:2] == [("Mařina", 2), ("Marina", 1)] and len(found) == 5


def test_a_value_inside_a_long_text():
    assert similar("Hedphones", [("Wireless Headphones, black", 1), ("Desk Lamp", 1)]) == [("Wireless Headphones, black", 1)]


@pytest.fixture
def cities(tmp_path):
    path = tmp_path / "cities.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE city (name TEXT, secret TEXT, size INTEGER)")
        conn.executemany("INSERT INTO city VALUES (?, ?, ?)", [("Istanbul", "Yıldız", 5), ("Istanbul", "x", 5), ("Berlin", "y", None), (None, None, 7)])
    return path


def test_the_tool_says_that_the_value_is_not_the_same(cities):
    db = Database.sqlite(cities)
    out = db.column_values("city", "name", "Istambul")
    assert "no value of city.name contains 'Istambul'" in out and "'Istanbul' (2)" in out and "Berlin" not in out
    assert "almost" not in db.column_values("city", "name", "Istan")  # a normal match does not change
    assert db.column_values("city", "name", "Paris").endswith("(no matching values)")
    assert db.column_values("city", "size", "9").endswith("(no matching values)")


def test_a_private_column_has_no_similar_values(cities):
    db = Database.sqlite(cities, {"tables": {"city": {"private": ["secret"]}}})
    out = db.column_values("city", "secret", "Yildiz")
    assert out.startswith("ERROR: unknown column") and "Yıldız" not in out


def test_a_column_with_many_values_does_not_hold_the_agent(tmp_path):
    path = tmp_path / "many.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE t (name TEXT)")
        conn.executemany("INSERT INTO t VALUES (?)", ((f"some long name of product number {i} with words",) for i in range(200_000)))
    start = time.monotonic()
    assert Database.sqlite(path).column_values("t", "name", "prodduct nummber").startswith("no value of t.name contains")
    assert time.monotonic() - start < 4
