import json
from types import SimpleNamespace as NS

import pytest

from sqlagent import cli
from sqlagent.agent import TOOLS, _returns_rows, agent, extract_sql, one_shot
from sqlagent.model import LUNA, ModelConfig

LOCAL = ModelConfig("local-7b", usd_per_m_input=1.0, usd_per_m_output=2.0)


def reply(content=None, tool_calls=None, prompt=100, completion=10):
    message = NS(content=content, tool_calls=tool_calls)
    return NS(choices=[NS(message=message)], usage=NS(prompt_tokens=prompt, completion_tokens=completion))


def call(name, args, id="c1", raw=None):
    return NS(id=id, function=NS(name=name, arguments=raw if raw is not None else json.dumps(args)))


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.replies.pop(0)


def test_extract_sql_prefers_sql_tags():
    assert extract_sql("Done.\n<sql>\nSELECT 1\n</sql>") == "SELECT 1"
    assert extract_sql("```sql\nSELECT 2\n```") == "SELECT 2"
    assert extract_sql("  SELECT 3  ") == "SELECT 3"


def test_explorer_routes_each_tool_and_returns_final(database):
    final = "SELECT name FROM regions WHERE name = 'east Bohemia'"
    client = FakeClient([
        reply(tool_calls=[call("describe_table", {"table": "regions"}, "a"),
                          call("column_values", {"table": "regions", "column": "name", "search": "bohemia"}, "b")]),
        reply(tool_calls=[call("run_sql", {"query": final}, "c")]),
        reply(f"<sql>{final}</sql>"),
    ])
    r = agent(client, "q", "", database)
    assert [s["tool"] for s in r.steps] == ["describe_table", "column_values", "run_sql"]
    assert "'east Bohemia' (2)" in r.steps[1]["output"]
    assert r.sql == final and not r.exhausted
    assert [m["tool_call_id"] for m in client.calls[1]["messages"] if m["role"] == "tool"] == ["a", "b"]
    assert {t["function"]["name"] for t in client.calls[0]["tools"]} == {"describe_table", "column_values", "run_sql"}
    assert '<database name="shop"' in client.calls[0]["messages"][1]["content"]


def test_unknown_tool_and_bad_arguments_come_back_as_errors(database):
    client = FakeClient([
        reply(tool_calls=[call("drop_table", {"table": "items"}, "a"), call("run_sql", None, "b", raw="not json")]),
        reply("<sql>SELECT 1</sql>"),
    ])
    r = agent(client, "q", "", database)
    outputs = [m["content"] for m in client.calls[1]["messages"] if m["role"] == "tool"]
    assert outputs[0].startswith("ERROR: unknown tool 'drop_table'")
    assert outputs[1].startswith("ERROR: bad arguments")
    assert r.sql == "SELECT 1"


def _cap_replies(final):
    replies = [reply(tool_calls=[call("run_sql", {"query": f"SELECT {i}"})]) for i in range(14)]
    replies += [reply(tool_calls=[call("describe_table", {"table": "nope"})]),
                reply(tool_calls=[call("run_sql", {"query": "SELECT 99"})]),
                reply(final)]
    return replies


def test_step_cap_asks_for_a_final_answer_without_tools(database):
    client = FakeClient(_cap_replies("<sql>SELECT 42</sql>"))
    r = agent(client, "q", "", database)
    assert r.exhausted and len(r.steps) == 15 and len(client.calls) == 17
    assert client.calls[-1]["tool_choice"] == "none"
    assert client.calls[-1]["messages"][-1]["role"] == "user"
    assert r.sql == "SELECT 42"


def test_step_cap_falls_back_to_last_run_sql_when_final_turn_is_empty(database):
    client = FakeClient(_cap_replies(""))
    r = agent(client, "q", "", database)
    assert r.exhausted and r.sql == "SELECT 13"


def test_extract_sql_unescapes_backslash_quotes_inside_sql_tags():
    assert extract_sql('<sql>SELECT f.\\"District Code\\" FROM frpm AS f</sql>') == 'SELECT f."District Code" FROM frpm AS f'


def test_usage_and_cost_accumulate(database):
    client = FakeClient([reply(tool_calls=[call("run_sql", {"query": "SELECT 1"})]), reply("<sql>SELECT 1</sql>")])
    r = agent(client, "q", "", database)
    assert (r.input_tokens, r.output_tokens) == (200, 20) and r.cost == pytest.approx(0.00003)
    assert client.calls[0]["model"] == "gpt-6-luna"


def test_every_call_of_a_run_uses_the_given_model(database):
    client = FakeClient([
        reply(tool_calls=[call("run_sql", {"query": "SELECT 1"})]),
        reply(tool_calls=[call("run_sql", {"query": "SELECT 2"})]),  # over the step cap: forces the final turn
        reply("<sql>SELECT 1</sql>"),
        reply("<verdict>OK</verdict>"),  # the critic
    ])
    r = agent(client, "q", "", database, max_steps=1, critic_rounds=1, model=LOCAL)
    assert r.exhausted and r.critic[0]["verdict"] == "OK"
    assert [c["model"] for c in client.calls] == ["local-7b"] * 4
    assert r.cost == pytest.approx(0.00048)  # 400 tokens in at $1 and 40 out at $2 per million


@pytest.mark.parametrize(("model", "sent"), [
    (LUNA, {"model": "gpt-6-luna", "reasoning_effort": "none"}),
    (LOCAL, {"model": "local-7b"}),
    (ModelConfig("greedy-7b", 0, 0, temperature=0), {"model": "greedy-7b", "temperature": 0}),
])
def test_only_the_settings_that_a_model_has_are_sent(database, model, sent):
    client = FakeClient([reply("<sql>SELECT 1</sql>")])
    agent(client, "q", "", database, model=model)
    assert {k: v for k, v in client.calls[0].items() if k not in ("messages", "tools")} == sent


def test_one_shot_is_one_call_without_tools(database):
    client = FakeClient([reply("<sql>SELECT 1</sql>")])
    r = one_shot(client, "q", "a hint", database, LOCAL)
    assert (r.sql, r.steps, len(client.calls)) == ("SELECT 1", [], 1)
    assert r.cost == pytest.approx(0.00012)  # 100 tokens in at $1 and 10 out at $2 per million
    assert client.calls[0]["model"] == "local-7b" and "tools" not in client.calls[0]


def test_one_shot_prompt_has_the_rules_and_every_column_but_no_tool(database):
    database.dialect = "PostgreSQL"
    client = FakeClient([reply("<sql>SELECT 1</sql>")])
    one_shot(client, "which fruit?", "a hint", database)
    system, user = (m["content"] for m in client.calls[0]["messages"])
    assert "expert PostgreSQL analyst" in system and "<DIALECT>" not in system
    assert "<rules>" in system and "<examples>" in system
    assert not [t["function"]["name"] for t in TOOLS if t["function"]["name"] in system + user]
    assert all(database.describe_table(t) in user for t in database.table_names)
    assert database.overview() in user and "<hint>a hint</hint>" in user and "<question>which fruit?</question>" in user


def test_extract_sql_unescapes_xml_entities_inside_sql_tags():
    assert extract_sql("<sql>SELECT a FROM t WHERE b &gt; 1 AND c &lt;&gt; 'x &amp; y'</sql>") == \
        "SELECT a FROM t WHERE b > 1 AND c <> 'x & y'"


def test_system_prompt_names_the_dialect_and_has_no_sqlite_only_functions(database):
    client = FakeClient([reply("<sql>SELECT 1</sql>")])
    agent(client, "q", "", database)
    system = client.calls[0]["messages"][0]["content"]
    assert "expert SQLite analyst" in system and "strftime" not in system


def test_on_step_sees_every_tool_call_in_order(database):
    seen: list[dict] = []
    client = FakeClient([
        reply(tool_calls=[call("describe_table", {"table": "regions"}, "a"),
                          call("column_values", {"table": "regions", "column": "name", "search": "x"}, "b")]),
        reply("<sql>SELECT 1</sql>"),
    ])
    agent(client, "q", "", database, on_step=seen.append)
    assert [s["tool"] for s in seen] == ["describe_table", "column_values"]
    assert seen[0]["output"].startswith("table regions:")


def test_a_query_that_fails_after_some_rows_returns_no_rows(database):
    sql = "SELECT abs(CASE WHEN value < 9 THEN value ELSE -9223372036854775808 END) FROM json_each('[1,2,3,9]')"
    assert not _returns_rows(database, sql)


@pytest.mark.parametrize("answer, reason", [
    ("<no_answer>\nNo table has tyre suppliers.\n</no_answer>", "No table has tyre suppliers."),
    ("<sql>SELECT NULL</sql> <no_answer>No table has tyre suppliers.</no_answer>", "No table has tyre suppliers."),
    ("<no_answer></no_answer>", "The data has no answer to this question."),
    ("<no_answer>No table has tyre", "No table has tyre")])
def test_the_agent_can_say_that_the_data_has_no_answer(database, answer, reason):
    r = agent(FakeClient([reply(answer)]), "q", "", database, critic_rounds=1)  # the critic has no query to review
    assert (r.no_answer, r.sql, r.sql_before_critic) == (reason, "", None)


@pytest.mark.parametrize("answer", ["<sql>SELECT 1</sql>", "SELECT 1", "There are 1,200 employees.", ""])
def test_only_the_tag_means_that_the_data_has_no_answer(database, answer):
    # a sentence without the tag can also be an invented answer
    assert agent(FakeClient([reply(answer)]), "q", "", database).no_answer == ""


def test_no_answer_at_the_step_cap_does_not_fall_back_to_the_last_query(database):
    r = agent(FakeClient(_cap_replies("<no_answer>No table has it.</no_answer>")), "q", "", database)
    assert r.exhausted and (r.no_answer, r.sql) == ("No table has it.", "")


@pytest.mark.parametrize("answer, shown", [
    ("<no_answer>No table has it.</no_answer>", "The data that you can see has no answer. No table has it.\n"),
    ("<sql>SELECT name FROM items WHERE id = 1</sql>", "SELECT name FROM items WHERE id = 1\n('apple',)\n")])
def test_the_command_line_shows_the_query_or_the_missing_data(database, monkeypatch, capsys, answer, shown):
    monkeypatch.setattr(ModelConfig, "client", lambda self: FakeClient([reply(answer)]))
    monkeypatch.setattr("sqlagent.cli.Database", lambda *args, **kwargs: database)
    monkeypatch.setattr("sys.argv", ["sqlagent", "--url", "sqlite://", "q"])
    cli.main()
    assert f"=== final\n{shown}" in capsys.readouterr().out
