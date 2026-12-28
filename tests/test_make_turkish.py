import pytest

from eval.make_turkish import literals, turkish


def item(i, db, question, sql):
    return {"question_id": i, "db_id": db, "question": question, "evidence": "hint", "SQL": sql, "difficulty": "simple"}


MINIDEV = [item(1, "financial", "How many in Prague?", "SELECT count(*) FROM client WHERE city = 'Prague' LIMIT 3"),
           item(4, "financial", "How many?", "SELECT count(*) FROM loan")]
TURKISH = [item(1, "finansal", "Prague'da kaç tane?", "SELECT count(*) FROM musteri WHERE sehir = 'Prague' LIMIT 3"),
           item(2, "finansal", "Gizli soru", "SELECT 1"),
           item(4, "finansal", "Kaç tane?", "SELECT count(*) FROM kredi")]


def test_only_the_question_changes():
    questions, changed = turkish(MINIDEV, TURKISH)
    assert questions == [MINIDEV[0] | {"question": "Prague'da kaç tane?", "evidence": ""}, MINIDEV[1] | {"question": "Kaç tane?", "evidence": ""}]
    assert changed == []  # and question 2, which is not in mini-dev, is not in the result


def test_a_question_that_mini_dev_changed_is_left_out():
    questions, _ = turkish([*MINIDEV, item(1135, "financial", "The first four?", "SELECT 4")], TURKISH)
    assert [q["question_id"] for q in questions] == [1, 4]


def test_a_query_with_other_values_is_reported():
    other = [TURKISH[0] | {"SQL": "SELECT count(*) FROM musteri WHERE sehir = 'Brno' LIMIT 3"}, *TURKISH[1:]]
    questions, changed = turkish(MINIDEV, other)
    assert changed == [1] and len(questions) == 2


def test_a_different_numbering_stops():
    with pytest.raises(SystemExit, match="database"):
        turkish([*MINIDEV, item(5, "superhero", "Who?", "SELECT 1")], [*TURKISH, item(5, "finansal", "Kim?", "SELECT 1")])
    with pytest.raises(SystemExit, match="no translation"):
        turkish([*MINIDEV, item(9, "financial", "Who?", "SELECT 1")], TURKISH)


def test_literals_are_values_and_not_names():
    assert literals("SELECT `a 5-17`, \"b 9\", T1.A2 FROM x WHERE y = 'O''Neil' AND z > 1.50") == {"o''neil", "1.5"}
