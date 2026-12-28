import pytest

from eval.firma.run import right
from scripts.check_notes import CATALOG, QUESTIONS, make
from sqlagent.db import Database


@pytest.fixture(scope="module")
def cars(tmp_path_factory):
    path = tmp_path_factory.mktemp("cars") / "cars.sqlite"
    make(path)
    return Database.sqlite(path, CATALOG)


def test_each_reference_query_has_an_answer(cars):
    for _, sql in [q for group in QUESTIONS.values() for q in group]:
        rows = cars.execute(sql)
        assert rows and all(rows[0]), sql


def test_a_query_that_ignores_the_note_or_the_rate_is_wrong(cars):
    for _, sql in QUESTIONS["note"][:3] + QUESTIONS["rate"]:
        careless = sql.replace("state <> 'T'", "1 = 1") if sql not in [s for _, s in QUESTIONS["rate"]] else sql.replace(
            "city_tax_rate / 100", "0.2").replace("insurance_rate / 100", "0.2")
        assert careless != sql and not right(cars.execute(careless), cars.execute(sql)), sql
