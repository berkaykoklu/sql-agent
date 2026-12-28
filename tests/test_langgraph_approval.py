import sqlite3
import stat

import pytest
from test_agent import FakeClient, call, reply

from examples.langgraph_approval import Approvals

SALARY = "SELECT max(pay) FROM salaries"
HIDDEN = "SELECT o.id, (SELECT max(pay) FROM salaries) FROM orders o"  # no text rule is needed to find this table


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / "shop.sqlite"
    with sqlite3.connect(path) as conn:
        conn.executescript("CREATE TABLE orders (id INTEGER); INSERT INTO orders VALUES (1), (2);"
                           "CREATE TABLE salaries (name TEXT, pay INTEGER); INSERT INTO salaries VALUES ('Ada', 98765);")
    conn.close()
    return path


@pytest.fixture
def guarded(shop):
    return shop, ["salaries"]


@pytest.fixture
def start(tmp_path):
    """Each call is a new program: a new graph and a new connection to the file with the saved state."""
    def program(*replies):
        client = FakeClient(replies)
        return Approvals(tmp_path / "state.sqlite", client), client
    return program


def sent(client):
    return str([c["messages"] for c in client.calls])


def test_an_open_table_needs_no_approval(start, guarded):
    app, _ = start(reply(tool_calls=[call("run_sql", {"query": "SELECT count(*) FROM orders"})]),
                        reply("<sql>SELECT count(*) FROM orders</sql>"))
    result = app.ask("how many orders?", *guarded)
    assert result.waiting == [] and result.output == "(2,)"


@pytest.mark.parametrize("sql", [SALARY, HIDDEN, "SELECT count(*) FROM salaries", "SELECT * FROM salaries AS orders"])
def test_the_query_waits_and_the_model_gets_nothing(start, guarded, sql):
    app, client = start(reply(tool_calls=[call("run_sql", {"query": sql})]))
    result = app.ask("q", *guarded)
    assert [w["arguments"]["query"] for w in result.waiting] == [sql]
    assert len(client.calls) == 1 and result.output == ""


def test_after_a_restart_an_approval_continues_the_question(start, guarded):
    first, _ = start(reply(tool_calls=[call("run_sql", {"query": SALARY})]))
    question = first.ask("highest pay?", *guarded).id
    first.close()

    second, client = start(reply(f"<sql>{SALARY}</sql>"))
    result = second.answer(question, True)
    assert "highest pay?" in sent(client) and "98765" in sent(client)  # it remembers the question and the approved result
    assert result.waiting == [] and result.output == "(98765,)"  # the final query is the approved one, so nobody is asked again


def test_after_a_refusal_the_model_does_not_get_the_data(start, guarded):
    first, _ = start(reply(tool_calls=[call("run_sql", {"query": SALARY})]))
    question = first.ask("q", *guarded).id
    second, client = start(reply("<no_answer>a person refused the query</no_answer>"))
    result = second.answer(question, False)
    assert "refused" in sent(client) and "98765" not in sent(client)
    assert result.output == "" and result.no_answer == "a person refused the query"


def test_an_approval_is_only_for_that_query(start, guarded):
    first, _ = start(reply(tool_calls=[call("run_sql", {"query": SALARY})]))
    question = first.ask("q", *guarded).id
    second, _ = start(reply("<sql>SELECT * FROM salaries</sql>"))
    result = second.answer(question, True)
    assert result.waiting[0]["arguments"]["query"] == "SELECT * FROM salaries" and result.output == ""
    third, _ = start()
    assert third.answer(question, False).output == "ERROR: a person refused this query"


def test_an_approval_is_only_for_that_tool(start, guarded):
    both = {"query": SALARY, "table": "salaries", "column": "name"}  # each tool ignores the arguments that it does not know
    first, _ = start(reply(tool_calls=[call("run_sql", both)]))
    question = first.ask("q", *guarded).id
    second, client = start(reply(tool_calls=[call("column_values", both)]))
    assert [w["name"] for w in second.answer(question, True).waiting] == ["column_values"]
    assert "Ada" not in sent(client)


def test_values_of_a_guarded_table_wait_but_its_columns_do_not(start, guarded):
    app, _ = start(reply(tool_calls=[call("describe_table", {"table": "salaries"}, "a"),
                                          call("column_values", {"table": "Salaries", "column": "pay"}, "b")]))
    result = app.ask("q", *guarded)
    assert [w["name"] for w in result.waiting] == ["column_values"]


def test_a_second_answer_changes_nothing(start, guarded):
    first, _ = start(reply("<sql>SELECT max(pay) FROM salaries</sql>"))
    question = first.ask("q", *guarded).id
    assert first.answer(question, True).output == "(98765,)"
    with pytest.raises(LookupError, match="does not wait"):
        first.answer(question, True)
    with pytest.raises(LookupError, match="does not wait"):
        first.answer("unknown", True)


@pytest.mark.parametrize("answer", ["no", 1, None])
def test_only_true_is_an_approval(start, guarded, answer):
    app, _ = start(reply("<sql>SELECT max(pay) FROM salaries</sql>"))
    question = app.ask("q", *guarded).id
    assert app.answer(question, answer).output == "ERROR: a person refused this query"


def test_a_typing_error_in_a_guarded_table_is_refused(start, shop):
    app, _ = start()
    with pytest.raises(ValueError, match="salarys"):
        app.ask("q", shop, ["salarys"])


def test_the_step_limit_ends_with_an_answer(start, guarded):
    app, client = start(*[reply(tool_calls=[call("run_sql", {"query": "SELECT 1"})]) for _ in range(15)],
                        reply("<sql>SELECT 7</sql>"))
    assert app.ask("q", *guarded).output == "(7,)"
    assert client.calls[-1]["tool_choice"] == "none"


def test_only_the_owner_can_read_the_saved_state(start, guarded, tmp_path):
    start(reply("<sql>SELECT 1</sql>"))[0].ask("q", *guarded)
    assert stat.S_IMODE((tmp_path / "state.sqlite").stat().st_mode) == 0o600
