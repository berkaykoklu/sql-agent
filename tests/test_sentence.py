import pytest
from test_agent import FakeClient, reply

from sqlagent.sentence import months_agree, numbers_agree, sentence

ROWS = [["Electronics", 324567.81], ["Shoes", 268749.5]]


@pytest.mark.parametrize(("text", "agree"), [
    ("Electronics brings the most: 324,567.81.", True),
    ("En çok gelir Electronics kategorisinden: 324.567,81.", True),
    ("Electronics brings 324567.81.", True),
    ("Electronics brings 324\u202f567.8.", True),
    ("Electronics brings 324,568, and Shoes brings 268,750.", True),  # rounded
    ("Electronics brings 324,567.", False),  # cut, not rounded
    ("Electronics brings 324,576.81.", False),  # two digits changed places
    ("Electronics brings 0.32 million.", False),
    ("Electronics brings 55818.31 more than Shoes.", False),  # a calculation
    ("The 2 categories are Electronics and Shoes.", True),  # the number of rows
    ("The 3 categories are Electronics and Shoes.", False),
    ("Electronics brings the most.", True),
])
def test_each_number_of_the_sentence_is_in_the_rows(text, agree):
    assert numbers_agree(text, ["category", "revenue"], ROWS) == agree


@pytest.mark.parametrize(("text", "cell", "agree"), [
    ("3 days", 3.4, False),  # a small number loses too much
    ("64%", 63.7, True),
    ("a fall of 12", -12, True),
    ("1 May 2026", "2026-05-01", True),
    ("01.05.2026", "2026-05-01", True),
    ("02.05.2026", "2026-05-01", False),
    ("1.234", 1234, True),
    ("1.234", 1.234, True),
    ("1.234.567,5", 1234567.5, True),
    ("1,234,567", 1234567, True),
    ("0", 0, True),
    ("0", None, False),
    ("5", float("nan"), False),
    ("5", float("inf"), False),
])
def test_the_forms_of_a_number(text, cell, agree):
    assert numbers_agree(text, ["x"], [[cell]]) == agree


def test_a_number_of_the_question_can_be_in_the_sentence():
    assert numbers_agree("Paris had 7 orders above 500.", ["n"], [[7]], ["Orders above 500 in Paris?"])
    assert not numbers_agree("Paris had 7 orders above 900.", ["n"], [[7]], ["Orders above 500 in Paris?"])


def test_a_sentence_with_a_wrong_number_is_not_shown():
    client = FakeClient([reply("Paris had 9 orders."), reply('"Paris had 7 orders."'), reply("word " * 200), reply(None)])
    said = [sentence(client, "Orders in Paris?", [], ["n"], [[7]]) for _ in range(4)]
    assert [text for text, _, _ in said] == ["", "Paris had 7 orders.", "", ""]
    assert all(cost > 0 for _, cost, _ in said)


APRIL = "SELECT count(*) FROM orders WHERE order_date >= '2026-04-01' AND order_date < '2026-05-01'"


@pytest.mark.parametrize(("text", "agree"), [
    ("Mart 2026'da 41 sipariş var.", False),  # the demo said this for a query that counted April
    ("Nisan 2026'da 41 sipariş var.", True),
    ("There were 41 orders in April 2026.", True),
    ("There were 41 orders in May 2026.", False),  # the first day after the period
    ("There may be 41 orders.", True),
    ("41 sipariş var.", True),
])
def test_a_month_in_the_sentence_is_in_the_query(text, agree):
    assert months_agree(text, [[41]], APRIL) == agree


@pytest.mark.parametrize(("text", "sql", "agree"), [
    ("Şubat 9 ile birinci.", "WHERE d BETWEEN '2026-01-01' AND '2026-03-31'", True),  # inside the period
    ("Nisan 9 ile birinci.", "WHERE d BETWEEN '2026-01-01' AND '2026-03-31'", False),
    ("Mayıs'ta 9 var.", "WHERE d >= DATE '2026-05-01' AND d < DATE '2026-05-16'", True),
    ("Mayıs'ta 9 var.", "WHERE d LIKE '2026-05%'", True),
    ("Haziran'da 9 var.", "WHERE d LIKE '2026-05%'", False),
    ("Mayıs'ta 9 var.", "WHERE month = '202605'", True),
    ("Ocak ile Aralık arasında 9 var.", "WHERE d LIKE '2026%'", True),
    ("Mayıs'ta 9 var.", "WHERE strftime('%m', d) = '05'", True),  # we cannot check it
    ("Mayıs'ta 9 var.", "SELECT count(*) FROM t", False),
])
def test_the_forms_of_a_period(text, sql, agree):
    assert months_agree(text, [[9]], sql) == agree


def test_a_month_of_the_rows_or_of_the_question_is_good():
    assert months_agree("En iyi ay Kasım 2026.", [["2026-11", 9]], "SELECT 1")
    assert months_agree("Mart 41 ile birinci.", [["Mart", 41]], "SELECT ay, adet FROM t")
    assert months_agree("Mart kampanyası 9 sipariş getirdi.", [[9]], "SELECT 1", ["mart kampanyası kaç sipariş getirdi?"])


def test_a_sentence_with_a_wrong_month_is_not_shown():
    client = FakeClient([reply("Mart 2026'da 41 sipariş var."), reply("Nisan 2026'da 41 sipariş var.")])
    texts = [sentence(client, "Peki ya önceki ay?", ["2026-04-01"], ["n"], [[41]], sql=APRIL)[0] for _ in range(2)]
    assert texts == ["", "Nisan 2026'da 41 sipariş var."]


def said(rows, columns=("month", "orders"), text="It is so."):
    client = FakeClient([reply(text)])
    return sentence(client, "Orders in each month?", [], columns, rows)[0], client.calls[0]["messages"][1]["content"] if client.calls else ""


def test_the_program_finds_the_ends_of_a_long_result():
    rows = [[f"2026-{m:02}", n] for m, n in enumerate([240, 234, 268, 300, 551, 308, 383], 1)]
    text, seen = said(rows, text="2026-05 is the highest of 7 months with 551, and 2026-02 the lowest with 234.")
    assert text and 'highest: ["2026-05", 551]' in seen and 'lowest: ["2026-02", 234]' in seen and "268" not in seen
    assert said(rows, text="2026-03 has 268.")[0] == ""  # the model did not see it


@pytest.mark.parametrize(("columns", "rows"), [
    (["name"], [[f"row {i}"] for i in range(6)]),  # a list of names
    (["age", "height"], [[i, i] for i in range(6)]),  # which one is the number?
    (["sex", "ID"], [["F", i] for i in range(6)]),  # the highest ID says nothing
    (["name", "customer_id"], [[f"row {i}", i] for i in range(6)]),
    (["name", "CustomerID"], [[f"row {i}", i] for i in range(6)]),
    (["name", "n"], [["a", 1], ["b", 1], ["c", 1], ["d", 1], ["e", 1], ["f", 1]]),  # all are the highest
    (["name", "n"], [["a", None], ["b", 1], ["c", 2], ["d", 3], ["e", 4], ["f", 5]]),
    (["name", "n"], [[f"row {i}", i] for i in range(50)]),  # there can be more rows
    (["name", "n"], []),
])
def test_no_sentence_and_no_cost_for_a_result_that_needs_a_table(columns, rows):
    assert said(rows, columns) == ("", "")


def test_a_long_value_is_cut():
    assert len(said([["x" * 5000]], ["name"])[1]) < 1000


def test_the_model_gets_short_numbers_and_quotation_marks_stay_in_pairs():
    assert "[89.66, 0.196, 2.76083, 7]" in said([[89.6595448448538, 0.19569471624, 2.76083, 7]], ["a", "b", "c", "d"])[1]
    assert said([["Rome"]], ["city"], "The city is “Rome”")[0] == "The city is “Rome”"
