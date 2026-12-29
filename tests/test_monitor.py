import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from test_public import ANSWER, SUPPORT, ask, config, load, serve  # noqa: F401 - fixtures
from test_web import FakeClient, reply

from sqlagent.web import create_app, monitor
from sqlagent.web.monitor import Monitor, percentile

ADMIN = ("admin", "admin-key")


@pytest.fixture
def with_admin(config, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ADMIN_KEY", "admin-key")
    config["admin_key"] = "$ADMIN_KEY"


def today_of(client):
    return client.app.state.public.monitor.numbers("day", monitor.today(), monitor.today()).get(monitor.today())


@pytest.mark.parametrize("auth", [None, SUPPORT, ("admin", ""), ("admin", "key-1"), ("support", "admin-key")])
def test_only_the_admin_key_opens_the_numbers(with_admin, serve, auth):  # noqa: F811
    assert serve().get("/admin", auth=auth).status_code == 401


@pytest.mark.parametrize("path", ["/", "/api/sources"])
def test_the_admin_key_opens_nothing_else(with_admin, serve, path):  # noqa: F811
    client = serve()
    assert client.get("/admin", auth=ADMIN).status_code == 200
    assert client.get(path, auth=ADMIN).status_code == 401


def test_without_an_admin_key_there_is_no_page(serve):  # noqa: F811
    assert serve().get("/admin", auth=("admin", "")).status_code == 404
    assert TestClient(create_app(lambda: None), base_url="http://localhost").get("/admin").status_code == 404


def test_each_question_is_counted_with_its_outcome_and_cost(with_admin, load):  # noqa: F811
    model = FakeClient([ANSWER, reply("A sentence."), reply("Which question?"), *[reply("<no_answer>no suppliers</no_answer>")] * 2, RuntimeError("down")])
    client = TestClient(create_app(lambda: model, load()))
    for _ in range(4):  # the fourth one is over the limit of 3 in one minute
        ask(client, SUPPORT, "stock")
    numbers = today_of(client)
    assert {k: numbers[k] for k in ("answered", "no_answer", "failed", "refused", "questions")} == {
        "answered": 1, "no_answer": 1, "failed": 1, "refused": 1, "questions": 3}
    assert numbers["usd"] > 0 and numbers["p95"] >= 0


def test_a_query_that_does_not_run_and_the_daily_limit_are_not_answers(with_admin, serve):  # noqa: F811
    client = serve([reply("<sql>SELECT nothing FROM items</sql>")], usd_per_day=1e-9)
    ask(client, SUPPORT, "stock")
    ask(client, SUPPORT, "stock")
    assert (today_of(client)["failed"], today_of(client)["refused"]) == (1, 1)


def test_no_question_query_or_result_is_stored(with_admin, serve, tmp_path):  # noqa: F811
    client = serve([reply("<sql>SELECT 'secret-result' FROM items</sql>")])
    assert "secret-result" in ask(client, SUPPORT, "stock", "secret-question").text
    stored = (tmp_path / "spending.sqlite").read_bytes()
    assert b"secret" not in stored and b"SELECT 'sec" not in stored
    assert "secret" not in client.get("/admin", auth=ADMIN).text


def test_a_monitor_that_does_not_work_does_not_stop_the_answer(serve, tmp_path):  # noqa: F811
    client = serve([ANSWER])
    with closing(sqlite3.connect(tmp_path / "spending.sqlite")) as conn, conn:
        conn.execute("DROP TABLE answers")
    assert "event: final" in ask(client, SUPPORT, "stock").text


def test_old_rows_go_away_and_refused_requests_do_not_fill_the_disk(tmp_path, monkeypatch):
    file = tmp_path / "m.sqlite"
    m = Monitor(file)
    monkeypatch.setattr(monitor, "today", lambda: "2026-01-01")
    m.add("a", "answered", 1)
    monkeypatch.setattr(monitor, "today", lambda: "2026-06-01")
    m.add("a", "answered", 1)
    for _ in range(5):
        m.add("a", "refused", 0)
    with closing(sqlite3.connect(file)) as conn:
        assert conn.execute("SELECT day FROM answers").fetchall() == [("2026-06-01",)]
        assert conn.execute("SELECT n FROM refused").fetchall() == [(5,)]


def test_the_name_of_a_role_cannot_become_html(tmp_path):
    file = tmp_path / "m.sqlite"
    m = Monitor(file)
    with closing(sqlite3.connect(file)) as conn, conn:
        conn.execute("CREATE TABLE spending (day TEXT, role TEXT, usd REAL)")
    assert "<b>x" not in m.page({"<b>x": 1.0}) and "&lt;b&gt;x" in m.page({"<b>x": 1.0})


@pytest.mark.parametrize(("values", "share", "result"), [([], .5, None), ([3], .95, 3), ([4, 1, 3, 2], .5, 2), (list(range(1, 101)), .95, 95)])
def test_percentile_is_a_value_that_a_visitor_waited(values, share, result):
    assert percentile(values, share) == result
