import json
from types import SimpleNamespace as NS
from typing import Any

import pytest
from test_agent import FakeClient, _cap_replies, call, reply

from eval import langgraph_loop
from eval.langgraph_loop import langgraph_agent
from eval.run import evaluate
from sqlagent import agent as agent_module
from sqlagent.agent import agent
from sqlagent.db import ROOT

QUERY = {"query": "SELECT name FROM regions"}
CONVERSATIONS = {
    "answer at once": [reply("<sql>SELECT 1</sql>")],
    "no answer in the data": [reply("<no_answer>no age column</no_answer>")],
    "two tools in one reply": [
        reply("I look first.", [call("describe_table", {"table": "regions"}, "a"),
                                call("column_values", {"table": "regions", "column": "name", "search": "bohemia"}, "b")]),
        reply(tool_calls=[call("run_sql", QUERY, "c")], prompt=300),
        reply("<sql>SELECT 1</sql>")],
    "bad tool calls": [
        reply(tool_calls=[call("drop_table", {"table": "items"}, "a"), call("run_sql", None, "b", raw="not json")]),
        reply("<sql>SELECT 1</sql>")],
    "step limit": _cap_replies("<sql>SELECT 42</sql>"),
    "step limit and an empty last reply": _cap_replies(""),
    "one reply goes over the step limit": [
        reply(tool_calls=[call("run_sql", QUERY, str(i)) for i in range(17)]),
        reply(tool_calls=[call("run_sql", QUERY)]),
        reply("<sql>SELECT 1</sql>")],
}


@pytest.mark.parametrize("replies", CONVERSATIONS.values(), ids=CONVERSATIONS.keys())
def test_both_loops_send_the_same_requests_and_give_the_same_result(database, replies):
    ours, theirs = FakeClient(replies), FakeClient(replies)
    our_steps: list[dict] = []
    their_steps: list[dict] = []
    expected = agent(ours, "q", "a hint", database, on_step=our_steps.append, look_again=False)
    result = langgraph_agent(theirs, "q", "a hint", database, on_step=their_steps.append)
    assert theirs.calls == ours.calls and not theirs.replies
    assert result == expected and their_steps == our_steps


def test_both_loops_replay_the_published_conversations(monkeypatch):
    """The tools give the recorded outputs, so this needs no model and no BIRD database."""
    no_database: Any = NS(overview=str, dialect="SQLite", check_grants=lambda: None)
    count = 0
    for name in ("explorer_no_hint", "explorer_no_answer", "adversarial_no_answer"):
        for row in map(json.loads, (ROOT / f"results_{name}.jsonl").read_text().splitlines()):
            if row["status"] != "ok" or any(s["args"] is None for s in row["steps"]):
                continue
            replies = [reply(tool_calls=[call(s["tool"], s["args"])]) for s in row["steps"]]
            if row["exhausted"]:
                replies.append(reply(tool_calls=[call("run_sql", QUERY)]))
            replies.append(reply(f"<sql>{row['sql']}</sql>"))
            played = []
            for loop in (agent, langgraph_agent):
                outputs = iter([s["output"] for s in row["steps"]])

                def recorded(db, tool, args, outputs=outputs):
                    return json.loads(args), next(outputs)

                monkeypatch.setattr(agent_module, "call_tool", recorded)
                monkeypatch.setattr(langgraph_loop, "call_tool", recorded)
                client = FakeClient(replies)
                played.append((loop(client, "q", "", no_database), client.calls))
            assert played[0] == played[1], row["question_id"]
            count += 1
    assert count == 1160


def test_an_error_in_a_callback_stops_the_graph(database):
    def stop(step):
        raise TimeoutError("the question took too long")

    client = FakeClient([reply(tool_calls=[call("run_sql", QUERY)]), reply("<sql>SELECT 1</sql>")])
    with pytest.raises(TimeoutError, match="too long"):
        langgraph_agent(client, "q", "", database, on_step=stop)
    assert len(client.calls) == 1


def test_the_evaluation_can_run_the_langgraph_loop(database):
    question = {"question_id": 1, "db_id": "shop", "difficulty": "simple", "question": "q", "evidence": "", "SQL": "SELECT 1"}
    row = evaluate(FakeClient([reply("<sql>SELECT 1</sql>")]), question, "explorer_langgraph", database)
    assert (row["status"], row["condition"], row["correct"]) == ("ok", "explorer_langgraph", True)
