import json
import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_agent import FakeClient, reply
from test_web import events

from demo.check import right
from demo.make_demo import make
from sqlagent.catalog import chosen, load, shown_values
from sqlagent.web import create_app
from sqlagent.web.public import Public

DEMO = Path("demo")
QUESTIONS = json.loads((DEMO / "questions.json").read_text())


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    path = tmp_path_factory.mktemp("demo") / "shop.sqlite"
    make(path)
    return path


@pytest.fixture
def page(shop, monkeypatch):
    """The real demo config, with the folders of this test in place of the folders of the container."""
    monkeypatch.setenv("DEMO_KEY", "key")
    monkeypatch.setenv("ADMIN_KEY", "admin-key")
    text = (DEMO / "public.json").read_text().replace("/config/", f"{shop.parent}/").replace("/data/", f"{shop.parent}/")
    (shop.parent / "public.json").write_text(text)
    (shop.parent / "shop.json").write_text((DEMO / "shop.json").read_text())
    replies = [reply("<sql>SELECT email FROM customers</sql>")]
    client = TestClient(create_app(lambda: FakeClient(replies), Public(shop.parent / "public.json")))
    client.auth = ("demo", "key")  # type: ignore[assignment]
    return client


def test_the_page_offers_the_measured_questions(page):
    data = page.post("/api/connect", json={"source": "shop"}).json()
    assert data["examples"] == list(QUESTIONS)
    assert len(data["schema"]["tables"]) == 5 and len(data["schema"]["joins"]) == 5


def test_the_demo_hides_the_email_addresses(page):
    answer = page.post("/api/ask", json={"session": "shop", "q": "emails?"}).text
    assert "is not open" in answer and "@example.com" not in answer


REVENUE = "SELECT p.category, METRIC(net_revenue) FROM order_items i JOIN orders o ON o.order_id = i.order_id JOIN products p ON p.product_id = i.product_id GROUP BY 1"
TWICE = "SELECT METRIC(net_revenue) FROM order_items i JOIN orders o ON o.order_id = i.order_id JOIN returns r ON r.order_id = o.order_id"


def ask(shop, monkeypatch, replies, **body):
    client = FakeClient(replies)
    web = TestClient(create_app(lambda: client), base_url="http://127.0.0.1")
    session = web.post("/api/connect", json={"url": f"sqlite:///{shop}", "catalog": load(DEMO / "shop.json")}).json()["session"]
    return client, dict(events(web.post("/api/ask", json={"session": session, "q": "net ciro?"} | body).text))["final"]


def test_the_person_sees_the_formula_and_who_approved_it(shop, monkeypatch):
    _, final = ask(shop, monkeypatch, [reply(f"<sql>{REVENUE}</sql>")])
    [formula] = final["formulas"]
    assert formula["name"] == "net_revenue" and formula["approved_by"] == "finance" and formula["sql"].startswith("SUM(") and formula["note"]
    assert "METRIC" not in final["sql"] and final["written"] == REVENUE and len(final["rows"]) == 5 and not final["problem"]


def test_a_query_without_a_formula_is_its_own_written_query(shop, monkeypatch):
    _, final = ask(shop, monkeypatch, [reply("<sql>SELECT count(*) FROM orders</sql>")])
    assert final["formulas"] == [] and final["written"] == final["sql"]


def test_a_formula_that_stays_wrong_gives_no_number(shop, monkeypatch):
    _, final = ask(shop, monkeypatch, [reply(f"<sql>{TWICE}</sql>")] * 2)
    assert final["sql"] == "" and final["rows"] == [] and "more than one time" in final["problem"]


def test_the_command_line_shows_the_formula(shop, monkeypatch, capsys):
    from sqlagent import cli
    for replies, text in (([reply(f"<sql>{REVENUE}</sql>")], "Approved formula: net_revenue = SUM("), ([reply(f"<sql>{TWICE}</sql>")] * 2, "There is no safe number")):
        monkeypatch.setattr("sqlagent.model.ModelConfig.client", lambda _, r=replies: FakeClient(r))
        monkeypatch.setattr("sys.argv", ["sqlagent", "--url", f"sqlite:///{shop}", "--catalog", str(DEMO / "shop.json"), "net ciro?"])
        cli.main()
        assert text in capsys.readouterr().out


def test_the_demo_shows_its_invented_rows_to_the_model():
    assert shown_values(chosen(load(DEMO / "shop.json"))) is None  # the sentence above the answer needs them


def test_the_shop_is_the_same_each_time_and_has_only_invented_people(shop, tmp_path):
    make(tmp_path / "again.sqlite")
    with sqlite3.connect(shop) as a, sqlite3.connect(tmp_path / "again.sqlite") as b:
        assert list(a.iterdump()) == list(b.iterdump())
        people = a.execute("SELECT full_name, email FROM customers").fetchall()
    assert all(re.fullmatch(r"Customer \d+", name) and email.endswith("@example.com") for name, email in people)


@pytest.mark.parametrize("sql", [sql for sql in QUESTIONS.values() if sql])
def test_each_reference_query_has_one_clear_answer(shop, sql):
    with sqlite3.connect(shop) as conn:
        rows = conn.execute(sql).fetchall()
        assert rows and None not in rows[0]
        if match := re.search(r" ORDER BY (.+) DESC LIMIT (\d+)$", sql):  # a tie at the end would have two right answers
            scores = conn.execute(re.sub(r"^SELECT .+? FROM", f"SELECT {match[1]} FROM", sql[:match.start()])
                                  + f" ORDER BY 1 DESC LIMIT {int(match[2]) + 1}").fetchall()
            assert scores[int(match[2]) - 1] > scores[int(match[2])]


@pytest.mark.parametrize(("rows", "expected", "ok"), [
    ([("2026-01", 5), ("2026-02", 7)], [(7,), (5,)], True),  # one more column
    ([(6.805,)], [(6.8051,)], True),
    ([(5,), (5,)], [(5,)], False),  # one more row
    ([(5,)], [(5,), (5,)], False),
    ([], [(5,)], False),
])
def test_the_check_of_the_demo_accepts_more_columns_but_not_more_rows(rows, expected, ok):
    assert right(rows, expected) == ok
