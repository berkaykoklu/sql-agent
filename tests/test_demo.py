import json
import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_agent import FakeClient, reply

from demo.check import right
from demo.make_demo import make
from demo.serve import demo_app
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
    assert "prohibited" in answer and "@example.com" not in answer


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


def test_the_demo_for_one_person_needs_no_login_but_refuses_other_host_names(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_KEY", "")
    client = TestClient(demo_app(lambda: FakeClient([reply("<sql>SELECT count(*) FROM orders</sql>")]), tmp_path / "data" / "demo"))
    for host, status in (("127.0.0.1:8000", 200), ("name-8000.app.github.dev", 200), ("evil.example", 400)):
        assert client.get("/api/sources", headers={"host": host}).status_code == status
    answer = client.post("/api/ask", json={"session": "shop", "q": "How many?"}, headers={"host": "localhost"})
    assert "6000" in answer.text
