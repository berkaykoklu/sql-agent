"""A person approves each query on a guarded table before it runs. The program can stop and start again while it waits.

    uv run --env-file .env python examples/langgraph_approval.py ask "Who has the highest pay?" --db shop.sqlite --guard salaries
    uv run --env-file .env python examples/langgraph_approval.py answer <id> yes

The database finds the queries that need an approval, not a search in their text: each query runs first on a `Database`
that cannot read the guarded tables. The person approves one query. Its result then goes to the model provider.
"""
import argparse
import json
import sqlite3
from dataclasses import dataclass
from functools import cache
from operator import add
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from sqlagent.agent import FINAL_TURN, TOOLS, _messages, _read, call_tool
from sqlagent.db import Database
from sqlagent.model import LUNA

MAX_STEPS = 15
REFUSED = "ERROR: a person refused this query"


class State(TypedDict, total=False):
    """The saved state. It has only plain values, because it goes to a file."""
    db: str
    guarded: list[str]
    messages: Annotated[list[dict], add]
    steps: int
    calls: list[dict]  # the tool calls of the last reply; `output` is None while a call waits
    approved_before: Annotated[list[list[str]], add]  # tool and arguments
    approved: bool
    final: bool  # the call is the answer
    no_answer: str


@dataclass(frozen=True)
class Context:
    client: Any


@cache
def _databases(path: str, guarded: tuple[str, ...]) -> tuple[Database, Database]:
    """The full database, and the same one without the guarded tables."""
    full = Database.sqlite(path)
    names = {t.lower() for t in full.table_names}
    if unknown := [t for t in guarded if t.lower() not in names]:  # a typing error would leave the real table open
        raise ValueError(f"tables that do not exist: {', '.join(unknown)}")
    lowered = {t.lower() for t in guarded}
    return full, Database.sqlite(path, tables=[t for t in full.table_names if t.lower() not in lowered])


def _of(state: State) -> tuple[Database, Database]:
    return _databases(state["db"], tuple(state["guarded"]))


def ask_model(state: State, runtime: Runtime[Context]) -> dict:
    limit = state["steps"] >= MAX_STEPS
    turn: list[dict] = [{"role": "user", "content": FINAL_TURN}] if limit else []
    response = runtime.context.client.chat.completions.create(
        **LUNA.request, messages=state["messages"] + turn, tools=TOOLS, **({"tool_choice": "none"} if limit else {}))
    reply = response.choices[0].message
    if reply.tool_calls:
        calls = [{"id": c.id, "name": c.function.name, "arguments": c.function.arguments} for c in reply.tool_calls]
        message = {"role": "assistant", "content": reply.content,
                   "tool_calls": [{"id": c["id"], "type": "function",
                                   "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]}
        return {"messages": [message], "calls": calls, "final": False}
    sql, no_answer = _read(reply.content or "")
    calls = [{"id": "answer", "name": "run_sql", "arguments": json.dumps({"query": sql})}] if sql else []
    return {"calls": calls, "final": True, "no_answer": no_answer}


def _waits(full: Database, name: str, args: dict | None, output: str) -> bool:
    """The database without the guarded tables refused the call. Another error goes back to the model."""
    if name == "run_sql":
        return output.startswith("ERROR") and any(text in output for text in ("is prohibited", "not authorized"))
    return (name == "column_values" and output.startswith("ERROR: unknown table")
            and str((args or {}).get("table")).lower() in {t.lower() for t in full.table_names})


def try_without_guarded_tables(state: State) -> dict:
    full, open_ = _of(state)
    calls = []
    for c in state["calls"]:
        # the names and the types of the columns are not guarded; the approved query can run again
        free = c["name"] == "describe_table" or [c["name"], c["arguments"]] in state["approved_before"]
        args, output = call_tool(full if free else open_, c["name"], c["arguments"])
        calls.append(c | {"output": None if not free and _waits(full, c["name"], args, output) else output})
    return {"calls": calls, "approved": False}


def ask_person(state: State) -> dict:
    """Only the question to the person is here: after a pause, LangGraph runs a node again from its first line."""
    answer = interrupt([{"name": c["name"], "arguments": json.loads(c["arguments"])}
                        for c in state["calls"] if c["output"] is None])
    return {"approved": answer is True}


def finish(state: State) -> dict:
    full, _ = _of(state)
    waiting = [c for c in state["calls"] if c["output"] is None]
    calls = [c if c["output"] is not None else
             c | {"output": call_tool(full, c["name"], c["arguments"])[1] if state["approved"] else REFUSED}
             for c in state["calls"]]
    messages = [] if state["final"] else [{"role": "tool", "tool_call_id": c["id"], "content": c["output"]} for c in calls]
    return {"calls": calls, "messages": messages, "steps": state["steps"] + len(calls),
            "approved_before": [[c["name"], c["arguments"]] for c in waiting] if state["approved"] else []}


def after_try(state: State) -> Literal["ask_person", "finish"]:
    return "ask_person" if any(c["output"] is None for c in state["calls"]) else "finish"


def after_finish(state: State) -> Literal["ask_model", "__end__"]:
    return "__end__" if state["final"] else "ask_model"


def _builder() -> StateGraph[State, Context, State, State]:
    builder = StateGraph(State, context_schema=Context)
    for node in (ask_model, try_without_guarded_tables, ask_person, finish):
        builder.add_node(node)
    builder.add_edge(START, "ask_model")
    builder.add_edge("ask_model", "try_without_guarded_tables")
    builder.add_conditional_edges("try_without_guarded_tables", after_try)
    builder.add_edge("ask_person", "finish")
    builder.add_conditional_edges("finish", after_finish)
    return builder


@dataclass(frozen=True)
class Progress:
    id: str
    waiting: list[dict]  # the queries that wait for the person
    sql: str = ""
    output: str = ""
    no_answer: str = ""


class Approvals:
    def __init__(self, state_file: Path | str, client):
        Path(state_file).touch(mode=0o600)  # the file holds the questions and the approved results
        self._conn = sqlite3.connect(state_file, check_same_thread=False)
        self._graph = _builder().compile(checkpointer=SqliteSaver(self._conn))
        self._context = Context(client)

    def close(self) -> None:
        self._conn.close()

    def ask(self, question: str, db: Path | str, guarded: list[str]) -> Progress:
        db = str(Path(db).resolve())  # the program can continue from another folder
        full, _ = _databases(db, tuple(guarded))
        return self._run(uuid4().hex[:8], {
            "db": db, "guarded": guarded, "steps": 0, "approved_before": [],
            "messages": _messages(question, "", full.overview(), full.dialect)})

    def answer(self, id: str, approved: bool) -> Progress:
        if not self._graph.get_state(self._config(id)).interrupts:
            raise LookupError(f"question {id} does not wait for an answer")
        return self._run(id, Command(resume=approved is True))

    @staticmethod
    def _config(id: str) -> Any:
        return {"configurable": {"thread_id": id}}

    def _run(self, id: str, value: Any) -> Progress:
        # "sync": the state is in the file before the next node starts
        end = self._graph.invoke(value, self._config(id), context=self._context, durability="sync")
        if waiting := end.get("__interrupt__"):
            return Progress(id, waiting[0].value)
        if not end["calls"]:
            return Progress(id, [], no_answer=end["no_answer"])
        return Progress(id, [], json.loads(end["calls"][0]["arguments"])["query"], end["calls"][0]["output"])


def main() -> None:
    p = argparse.ArgumentParser(description="Ask a question. A person approves each query on a guarded table.")
    p.add_argument("--state", default="approvals.sqlite", help="file with the saved state")
    commands = p.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("ask")
    ask.add_argument("question")
    ask.add_argument("--db", required=True, help="SQLite file")
    ask.add_argument("--guard", required=True, nargs="+", metavar="TABLE", help="tables that need an approval")
    answer = commands.add_parser("answer")
    answer.add_argument("id")
    answer.add_argument("decision", choices=["yes", "no"])
    a = p.parse_args()
    app = Approvals(a.state, LUNA.client())
    try:
        result = app.ask(a.question, a.db, a.guard) if a.command == "ask" else app.answer(a.id, a.decision == "yes")
    except (LookupError, ValueError) as e:
        raise SystemExit(str(e)) from e
    if result.waiting:
        print("These queries read a guarded table. The result goes to the model provider:")
        for w in result.waiting:
            print(f"  {w['name']}: {json.dumps(w['arguments'], ensure_ascii=False)}")
        print(f"Approve with: answer {result.id} yes")
    else:
        print(result.no_answer or f"{result.sql}\n{result.output}")


if __name__ == "__main__":
    main()
