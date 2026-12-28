import sqlite3

import pytest
from test_agent import FakeClient, reply

from sqlagent.agent import agent, assumed_rates
from sqlagent.db import Database


@pytest.mark.parametrize("sql, found", [
    ("SELECT sum(price) * 1.20 FROM t", ["1.20"]), ("SELECT sum(price * (1.18)) FROM t", ["1.18"]), ("SELECT 0.2 * sum(price) FROM t", ["0.2"]),
    ("SELECT sum(price) * 100.0 / 7 FROM t", []), ("SELECT price * 1.0 FROM t", []), ("SELECT * FROM t WHERE price > 1.2", []),
    ("SELECT price * (1 + vat / 100.0) FROM t", []), ("SELECT 'x * 1.2' FROM t", []), ("SELECT t1.2 * 3", [])])
def test_only_a_factor_that_no_text_explains(sql, found):
    assert assumed_rates(sql, "What is the total?", "") == found


def test_the_question_or_a_note_can_give_the_factor():
    sql = "SELECT sum(price) * 0.9, sum(price) * 1.2 FROM t"
    assert assumed_rates(sql, "The total with a discount of 10%, and with 20% tax?", "") == []
    assert assumed_rates(sql, "With a discount of 10%?", "price: multiply by 1,2 for the tax") == []
    assert assumed_rates(sql, "With a discount of 10%?", "vat: percent, 1, 10 or 20") == ["1.2"]  # a list of rates does not say which one


@pytest.fixture
def shop(tmp_path):
    with sqlite3.connect(tmp_path / "s.sqlite") as conn:
        conn.executescript("CREATE TABLE sales (price REAL, vat INTEGER); INSERT INTO sales VALUES (100, 1), (100, 20);")
    conn.close()
    return Database.sqlite(tmp_path / "s.sqlite")


WRONG, RIGHT = "SELECT sum(price) * 1.2 FROM sales", "SELECT sum(price * (1 + vat / 100.0)) FROM sales"


def test_the_agent_must_look_again_once(shop):
    client = FakeClient([reply(f"<sql>{WRONG}</sql>"), reply(f"<sql>{RIGHT}</sql>")])
    assert agent(client, "Total with VAT?", "", shop).sql == RIGHT
    assert "1.2" in client.calls[1]["messages"][-1]["content"]


def test_the_agent_can_keep_a_unit_factor(shop):
    client = FakeClient([reply(f"<sql>{WRONG}</sql>"), reply(f"<sql>{WRONG}</sql>")])
    assert agent(client, "Total with VAT?", "", shop).sql == WRONG


def test_no_second_look_without_a_reason(shop):
    client = FakeClient([reply(f"<sql>{WRONG}</sql>")])
    assert agent(client, "Total with 20% VAT?", "", shop).sql == WRONG
