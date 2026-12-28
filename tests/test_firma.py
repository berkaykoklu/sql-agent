import re

import pytest

from eval.firma.make_firma import make
from eval.firma.run import FOLDER, questions, right
from sqlagent.catalog import load
from sqlagent.db import Database

ANSWERED = [q for q in questions() if q["SQL"]]


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    path = tmp_path_factory.mktemp("firma") / "reference.sqlite"
    make(path, helpers=True)
    return Database.sqlite(path)


def test_the_questions_have_different_ids_and_texts():
    assert len({q["question_id"] for q in questions()}) == len({q["question"] for q in questions()}) == len(questions()) == 60


@pytest.mark.parametrize("q", ANSWERED, ids=lambda q: q["question_id"])
def test_each_reference_query_has_an_answer_and_refuses_the_usual_mistakes(reference, q):
    rows = reference.execute(q["SQL"])
    assert rows and all(value not in (None, 0) for row in rows for value in row)
    for wrong in q.get("wrong", []):  # no returns, no cancelled invoices, no exchange rate, ...
        assert not right(reference.execute(wrong), rows), wrong


@pytest.mark.parametrize("q", [q for q in ANSWERED if re.search(r"LIMIT \d+$", q["SQL"])], ids=lambda q: q["question_id"])
def test_a_list_does_not_end_in_a_tie(reference, q):
    parts = re.fullmatch(r"SELECT (.+) ORDER BY (.+) DESC LIMIT (\d+)", q["SQL"])
    assert parts
    head, order, n = parts.groups()
    if order != "1":  # else the value is the first column
        head = f"{order}, {head}"
    values = [row[0] for row in reference.execute(f"SELECT {head} ORDER BY 1 DESC LIMIT {int(n) + 1}")]
    assert len(values) == int(n) + 1 and values[-2] > values[-1]


def test_the_agent_sees_no_helper_and_no_salary(tmp_path):
    make(tmp_path / "firma.sqlite")
    firma = Database.sqlite(tmp_path / "firma.sqlite", load(FOLDER / "catalog.json"))
    assert len(firma.table_names) == 8 and not any(t.startswith("v_") for t in firma.table_names)
    assert firma.run("SELECT avg(maas) FROM personel").startswith("ERROR")


def test_the_data_is_the_same_each_time(tmp_path, reference):
    make(tmp_path / "again.sqlite", helpers=True)
    sql = "SELECT count(*), sum(ciro), sum(miktar) FROM v_satir"
    assert Database.sqlite(tmp_path / "again.sqlite").execute(sql) == reference.execute(sql)


def test_right_accepts_more_columns_and_rounding_but_not_more_rows():
    assert right([("b", 2, 10.12), ("a", 1, 7.0)], [("a", 7.0), ("b", 10.1234)])
    assert not right([(3,), (4,)], [(3,)]) and not right([(4,)], [(3,)]) and not right([], [(3,)])
    assert not right([(100.0,)], [(101.0,)])
