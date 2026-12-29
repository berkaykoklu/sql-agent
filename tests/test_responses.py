"""The model of OpenAI gets each request through the Responses API. The rest of the code keeps the format of Chat Completions."""
import json
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from openai import OpenAIError

from sqlagent.agent import TOOLS, agent
from sqlagent.model import LUNA, token_counts

THOUGHT = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "sealed"}


def text(words):
    return {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": words, "annotations": []}]}


def tool(name, args, call_id):
    return {"type": "function_call", "id": f"fc_{call_id}", "call_id": call_id, "name": name, "arguments": json.dumps(args), "status": "completed"}


@pytest.fixture
def openai(monkeypatch):
    """A local server in the place of OpenAI: (the replies that it gives, the requests that it got)."""
    replies: list[dict] = []
    seen: list[tuple[str, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = {"id": "resp_1", "object": "response", "created_at": 0, "model": "m", "status": "completed", "error": None,
                    "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
                    "usage": {"input_tokens": 100, "output_tokens": 30, "total_tokens": 130,
                              "input_tokens_details": {"cached_tokens": 60, "cache_write_tokens": 20},
                              "output_tokens_details": {"reasoning_tokens": 25}}} | replies.pop(0)
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{httpd.server_port}/v1")
    yield replies, seen
    httpd.shutdown()


def test_the_agent_gives_its_thoughts_back_and_openai_stores_nothing(openai, database):
    replies, seen = openai
    replies += [{"output": [THOUGHT, tool("describe_table", {"table": "items"}, "a"), tool("run_sql", {"query": "SELECT 1"}, "b")]},
                {"output": [text("<sql>SELECT name FROM items</sql>")]}]
    model = replace(LUNA, reasoning_effort="low")
    r = agent(model.client(), "Which fruits?", "", database, model=model)
    assert r.sql == "SELECT name FROM items" and [s["tool"] for s in r.steps] == ["describe_table", "run_sql"]
    assert [path for path, _ in seen] == ["/v1/responses"] * 2
    for _, body in seen:
        assert body["store"] is False and body["reasoning"] == {"effort": "low"} and "messages" not in body
        assert [t["name"] for t in body["tools"]] == [t["function"]["name"] for t in TOOLS]
        assert not any(t["strict"] for t in body["tools"])  # `search` can stay out
    first, second = (body["input"] for _, body in seen)
    assert [m["role"] for m in first] == ["system", "user"] and second[:2] == first
    assert [i["type"] for i in second[2:]] == ["reasoning", "function_call", "function_call", "function_call_output", "function_call_output"]
    assert second[2]["encrypted_content"] == "sealed"
    assert [i["call_id"] for i in second[5:]] == ["a", "b"] and "table items" in second[5]["output"]


def test_the_cost_has_the_thoughts_and_the_cache(openai):
    replies, _ = openai
    replies.append({"output": [text("hello")]})
    reply = LUNA.client().chat.completions.create(**LUNA.request, messages=[{"role": "user", "content": "hi"}])
    assert reply.choices[0].message.content == "hello" and not reply.choices[0].message.tool_calls
    assert token_counts(reply.usage) == (100, 30, 60, 20)


def test_the_limit_and_the_json_format_keep_their_meaning(openai):
    replies, seen = openai
    replies.append({"output": [text("{}")], "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}})
    LUNA.client().chat.completions.create(**LUNA.request, messages=[{"role": "user", "content": "hi"}], tool_choice="none",
                                          max_completion_tokens=500, response_format={"type": "json_object"})
    body = seen[0][1]
    assert body["max_output_tokens"] == 500 and body["text"] == {"format": {"type": "json_object"}} and body["tool_choice"] == "none"


def test_a_turn_without_the_items_of_openai_still_works(openai):
    """The critic and the LangGraph loop write such turns."""
    replies, seen = openai
    replies.append({"output": [text("ok")]})
    turn: Any = {"role": "assistant", "content": "I look", "tool_calls": [{"id": "a", "type": "function", "function": {"name": "run_sql", "arguments": "{}"}}]}
    LUNA.client().chat.completions.create(**LUNA.request, messages=[turn, {"role": "tool", "tool_call_id": "a", "content": "1"}])
    assert seen[0][1]["input"] == [{"role": "assistant", "content": "I look"},
                                   {"type": "function_call", "call_id": "a", "name": "run_sql", "arguments": "{}"},
                                   {"type": "function_call_output", "call_id": "a", "output": "1"}]


def test_a_failed_reply_is_an_error_and_not_an_empty_answer(openai):
    replies, _ = openai
    replies.append({"output": [], "status": "failed", "error": {"code": "server_error", "message": "a detail of the account"}})
    with pytest.raises(OpenAIError, match="server_error") as e:
        LUNA.client().chat.completions.create(**LUNA.request, messages=[{"role": "user", "content": "hi"}])
    assert "account" not in str(e.value)


def test_a_setting_that_nobody_translated_is_an_error(openai):
    with pytest.raises(TypeError):
        LUNA.client().chat.completions.create(**LUNA.request, messages=[], seed=1)
