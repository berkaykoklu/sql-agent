import base64
import hashlib
import inspect
import json
import re
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from test_web import FakeClient, call, events, reply

import sqlagent.web.public as public_mode
from sqlagent.db import Database, QueryError
from sqlagent.web import PAGE, create_app, main
from sqlagent.web.public import MAX_BODY, MAX_OUTPUT_TOKENS, MAX_PARALLEL, MAX_ROLES, MAX_SECONDS, Public, Question

SUPPORT, ANALYST = ("support", "key-1"), ("analyst", "key-2")
ANSWER = reply("<sql>SELECT count(*) FROM items</sql>")
LOOK = reply(tool_calls=[call("describe_table", {"table": "items"})])


@pytest.fixture
def config(db, tmp_path, monkeypatch):
    """Two roles on one SQLite file: support sees one table, analyst sees all but one private column."""
    limits = {"usd_per_day": 1.0, "questions_per_minute": 3}
    for name, value in {"SUPPORT_KEY": "key-1", "ANALYST_KEY": "key-2", "SHOP_URL": f"sqlite:///{db}", "EMPTY": ""}.items():
        monkeypatch.setenv(name, value)
    (tmp_path / "shop.json").write_text(json.dumps({"open": "all", "tables": {"items": {"private": ["note"]}}}))
    (tmp_path / "stock.json").write_text(json.dumps({"tables": {"items": {"open": ["id", "name"]}}}))
    return {"spending_file": "spending.sqlite", "roles": {
        "support": limits | {"key": "$SUPPORT_KEY", "databases": {"stock": {"url": "$SHOP_URL", "tables": ["items"], "catalog": "stock.json"}}},
        "analyst": limits | {"key": "$ANALYST_KEY",
                             "databases": {"shop": {"url": f"sqlite:///{db}", "catalog": "shop.json"}}}}}


@pytest.fixture
def load(config, tmp_path):
    def start(**support):
        """Start with other values for the role `support`."""
        config["roles"]["support"] |= support
        (tmp_path / "public.json").write_text(json.dumps(config))
        return Public(tmp_path / "public.json")
    return start


@pytest.fixture
def serve(load):
    return lambda replies=(), **support: TestClient(create_app(lambda: FakeClient(replies), load(**support)))


def ask(client, auth, database, q="How many items?"):
    return client.post("/api/ask", json={"session": database, "q": q}, auth=auth)


@pytest.mark.parametrize("auth", [None, ("support", "wrong"), ("support", ""), ("nobody", "key-1"), ("support", "key-2")])
@pytest.mark.parametrize(("method", "path"), [("GET", "/"), ("GET", "/api/sources"), ("POST", "/api/connect"), ("POST", "/api/ask")])
def test_nothing_is_open_without_the_key_of_the_role(serve, auth, method, path):
    r = serve().request(method, path, auth=auth, json={"session": "stock", "source": "stock", "q": "q"})
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_the_server_has_no_other_pages(serve, path):
    assert serve().get(path, auth=SUPPORT).status_code == 404


def test_a_role_reaches_only_its_own_databases(serve):
    client = serve([ANSWER])
    assert client.get("/api/sources", auth=SUPPORT).json() == {"sources": [{"id": "stock", "label": "stock"}], "custom": False}
    r = client.post("/api/connect", json={"source": "stock"}, auth=SUPPORT).json()
    assert r["session"] == "stock" and [t["name"] for t in r["schema"]["tables"]] == ["items"]
    assert client.post("/api/connect", json={"source": "shop"}, auth=SUPPORT).status_code == 400
    assert ask(client, SUPPORT, "shop").status_code == 404
    assert events(ask(client, ANALYST, "shop").text)[0][1]["rows"] == [[6]]


def test_a_private_column_stays_hidden(serve):
    client = serve([reply("<sql>SELECT note FROM items</sql>")])
    final = events(ask(client, ANALYST, "shop").text)[0][1]
    assert final["rows"] == [] and "prohibited" in final["error"]


@pytest.mark.parametrize("body", [
    {"url": "sqlite:////tmp/other.sqlite"}, {"source": "stock", "url": "postgresql://10.0.0.1/db"},
    {"source": "stock", "tables": ["regions"]}, {"source": "stock", "catalog": {"tables": {}}}, {"source": "sqlite:shop"}, {},
])
def test_a_visitor_cannot_choose_another_database(serve, body):
    assert serve().post("/api/connect", json=body, auth=SUPPORT).status_code == 400


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded", None])
def test_another_web_site_cannot_ask_with_the_key_that_the_browser_remembers(serve, content_type):
    # a browser sends only these types to another site without asking that site first
    headers = {"content-type": content_type} if content_type else {}
    r = serve([ANSWER]).post("/api/ask", content=b'{"session": "stock", "q": "q"}', headers=headers, auth=SUPPORT)
    assert r.status_code == 422
    assert serve([ANSWER]).get("/api/ask", params={"session": "stock", "q": "q"}, auth=SUPPORT).status_code == 405


def test_connect_does_not_use_the_database(serve, monkeypatch):
    # it has no question limit, so it must not count the rows of each table again
    client = serve()
    monkeypatch.setattr(Database, "_query", None)
    assert client.post("/api/connect", json={"source": "stock"}, auth=SUPPORT).status_code == 200


def test_too_many_questions_in_a_minute_are_refused(serve, monkeypatch):
    now = [6000.0]
    monkeypatch.setattr(public_mode, "monotonic", lambda: now[0])
    client = serve([ANSWER] * 9)
    assert [ask(client, SUPPORT, "stock").status_code for _ in range(4)] == [200, 200, 200, 429]
    assert ask(client, ANALYST, "shop").status_code == 200  # another role has its own count
    now[0] += 60
    assert ask(client, SUPPORT, "stock").status_code == 200


def test_the_daily_limit_stops_before_the_next_model_call(serve, config, monkeypatch):
    # each fake reply costs $0.000015, so the third call is over the limit
    for role in config["roles"].values():
        role["usd_per_day"] = 0.00002
    kind, data = events(ask(serve([LOOK, LOOK, ANSWER]), SUPPORT, "stock").text)[-1]
    assert kind == "error" and "daily limit" in data["message"]
    restarted = serve([ANSWER])
    assert "daily limit" in events(ask(restarted, SUPPORT, "stock").text)[-1][1]["message"]
    assert events(ask(restarted, ANALYST, "shop").text)[0][0] == "final"  # another role has its own limit
    monkeypatch.setattr(public_mode, "today", lambda: "tomorrow")
    assert events(ask(restarted, SUPPORT, "stock").text)[0][0] == "final"


def test_the_model_gets_no_row_unless_the_catalog_opens_them(load):
    query = "SELECT name FROM items WHERE id = 1"
    client = FakeClient([reply(tool_calls=[call("run_sql", {"query": query})]), reply(f"<sql>{query}</sql>"), reply("Which item is first?")])
    got = dict(events(ask(TestClient(create_app(lambda: client, load())), SUPPORT, "stock").text))
    assert got["final"]["rows"] == [["apple"]] and not got["final"]["sentence"]
    assert "the values are hidden" in str(client.seen) and "apple" not in str(client.seen)


def test_the_daily_limit_also_stops_the_sentence(serve, config, tmp_path):
    (tmp_path / "stock.json").write_text(json.dumps({"rows": "visible", "tables": {"items": {"open": ["id", "name"]}}}))
    config["roles"]["support"]["usd_per_day"] = 0.00001  # the answer costs $0.000015
    got = dict(events(ask(serve([ANSWER, reply("A sentence.")]), SUPPORT, "stock").text))
    assert got["final"]["rows"] and got["sentence"] == {"text": "", "cost": 0.0}


def test_one_model_call_has_a_limit_for_its_output(load):
    def create(**request):
        assert request == {"messages": [], "max_completion_tokens": MAX_OUTPUT_TOKENS}
        return ANSWER

    model = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    assert Question(load(), "support", model).chat.completions.create(messages=[]) is ANSWER


@pytest.mark.parametrize("replies", [
    [LOOK] * 9, [reply(tool_calls=[call("describe_table", {"table": "items"}, id=f"c{i}") for i in range(9)])]])
def test_a_question_that_takes_too_long_stops(serve, monkeypatch, replies):
    clock = iter(range(0, 10 * MAX_SECONDS, MAX_SECONDS // 2 - 1))
    monkeypatch.setattr(public_mode, "monotonic", lambda: next(clock))
    got = events(ask(serve(replies), SUPPORT, "stock").text)
    assert len(got) < 4 and got[-1][0] == "error" and "too long" in got[-1][1]["message"]


def test_a_failed_question_shows_no_details_and_frees_its_place(serve):
    client = serve([RuntimeError("key sk-secret is wrong")] * (MAX_PARALLEL + 1), questions_per_minute=99)
    for _ in range(MAX_PARALLEL + 1):
        r = ask(client, SUPPORT, "stock")
        assert r.status_code == 200 and "sk-secret" not in r.text and events(r.text)[-1][0] == "error"


def test_a_wrong_grant_closes_the_database_and_only_the_log_has_the_reason(serve, monkeypatch, caplog):
    def wrong_grant(self):
        raise QueryError("this login can read private columns: items.note")

    client = serve([ANSWER])
    monkeypatch.setattr(Database, "check_grants", wrong_grant)
    got = ask(client, SUPPORT, "stock").text
    assert [kind for kind, _ in events(got)] == ["error"] and "items.note" not in got
    assert "items.note" in caplog.text


def test_one_role_cannot_take_the_places_of_another_role(load):
    public = load(questions_per_minute=99)
    for _ in range(MAX_PARALLEL):
        public.start("support")
    with pytest.raises(HTTPException, match="429"):
        public.start("support")
    public.start("analyst")
    public.done("support")
    public.start("support")


def test_a_very_long_question_is_refused(serve):
    assert ask(serve(), SUPPORT, "stock", "x" * 2001).status_code == 422


@pytest.mark.parametrize("body", [b"x" * (MAX_BODY + 1), iter([b"x"])])  # the second one does not tell its size
def test_a_big_body_is_refused_before_the_server_reads_it(serve, body):
    # FastAPI reads the full body before it checks the key
    assert serve().post("/api/ask", content=body, headers={"content-type": "application/json"}).status_code == 413


def test_the_longest_question_fits_in_the_body(serve):
    r = serve([ANSWER]).post("/api/ask", json={"session": "stock", "q": "😀" * 2000, "evidence": "😀" * 2000}, auth=SUPPORT)
    assert r.status_code == 200


def test_the_page_runs_only_its_own_script(serve):
    page = PAGE.read_text()
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", page, re.DOTALL)
    policy = serve().get("/", auth=SUPPORT).headers["content-security-policy"]
    assert len(scripts) == 1 and not re.search(r"<[^>]+\son\w+=", page)
    assert f"script-src 'sha256-{base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()}';" in policy
    assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy


@pytest.mark.parametrize("support", [
    {"usd_per_dya": 5}, {"usd_per_day": 0}, {"usd_per_day": float("inf")}, {"questions_per_minute": 0},
    {"key": "written-in-the-file"}, {"password": "written-in-the-file"}, {"key": "$NOT_SET"}, {"key": "$EMPTY"}, {"databases": {}},
    {"databases": {"x": {"url": "sqlite:////no-such-folder/x.sqlite"}}},
    {"databases": {"x": {"url": "$SHOP_URL", "table": ["items"]}}},
    {"databases": {"x": {"url": "$SHOP_URL", "tables": ["item"]}}},
])
def test_a_wrong_config_stops_the_start(load, support):
    with pytest.raises((ValueError, QueryError, SQLAlchemyError)) as error:
        load(**support)
    assert "in-the-file" not in str(error.value)


@pytest.mark.parametrize("url", ["postgresql://user:in-the-file@127.0.0.1:1/db", "postgresql://user@127.0.0.1:1/db?password=in-the-file"])
def test_a_password_in_the_config_stops_the_start(load, url):
    with pytest.raises(ValueError, match="write a key or the URL of a server as ") as error:
        load(databases={"x": {"url": url}})
    assert "in-the-file" not in str(error.value)


def test_a_spending_file_that_does_not_work_stops_the_start(load, tmp_path):
    with sqlite3.connect(tmp_path / "spending.sqlite") as conn:
        conn.execute("CREATE TABLE spending (day TEXT)")
    with pytest.raises(sqlite3.OperationalError):
        load()


def test_more_roles_than_the_load_test_measured_stop_the_start(load, config):
    config["roles"] |= {f"role {i}": config["roles"]["analyst"] for i in range(MAX_ROLES)}
    with pytest.raises(ValueError, match=f"at most {MAX_ROLES}"):
        load()
    assert MAX_ROLES * MAX_PARALLEL <= 72  # measured with scripts/load_test.py; measure again before you raise it


def test_the_cost_limit_comes_from_the_config(load, config):
    source = config["roles"]["support"]["databases"]["stock"]
    assert load().databases["support"]["stock"].max_cost == 10_000_000
    assert load(databases={"stock": source | {"max_cost": 5}}).databases["support"]["stock"].max_cost == 5
    with pytest.raises(ValueError, match="max_cost"):
        load(databases={"stock": source | {"max_cost": 0}})


def test_the_config_of_the_test_is_correct(load):
    load()


def test_a_visitor_waits_for_two_tries_of_the_model_and_not_for_six(load, tmp_path, monkeypatch):
    load()
    made, served = [], []
    monkeypatch.setattr("sqlagent.web.create_app", lambda client, public: made.append(client()))
    monkeypatch.setattr("uvicorn.run", lambda app, host, port: served.append((host, port)))
    monkeypatch.setattr("sys.argv", ["sqlagent-web", "--public", str(tmp_path / "public.json")])
    for name, value in {"OPENAI_API_KEY": "sk-test", "HOST": "127.0.0.1", "PORT": "9"}.items():
        monkeypatch.setenv(name, value)
    main()
    assert (made[0].max_retries, made[0].timeout, served) == (1, 60, [("127.0.0.1", 9)])


def test_a_waiting_question_holds_no_thread_of_the_server():
    """A thread for each answer stopped the page for all visitors when 40 questions ran."""
    ask = next(getattr(r, "endpoint") for r in create_app(lambda: None).routes if getattr(r, "path", "") == "/api/ask")  # noqa: B009
    assert inspect.iscoroutinefunction(ask)
