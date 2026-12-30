"""The loop of the agent, written with LangGraph. It is only for a comparison with `_explore` in `sqlagent/agent.py`."""
from collections.abc import Callable
from dataclasses import dataclass
from operator import add
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from sqlagent.agent import FINAL_TURN, TOOLS, Result, _messages, _read, call_tool
from sqlagent.db import Database
from sqlagent.model import LUNA, ModelConfig, token_counts


class State(TypedDict, total=False):
    """What the nodes share. `add` appends the new items; a key without it is replaced."""
    messages: Annotated[list[dict], add]
    steps: Annotated[list[dict], add]
    tokens: Annotated[list[tuple[int, int, int, int]], add]
    reply: Any  # the last message of the model
    exhausted: bool


@dataclass(frozen=True)
class Context:
    """What stays the same during one question."""
    client: Any
    db: Database
    model: ModelConfig
    max_steps: int
    on_step: Callable[[dict], None] | None


def _call(context: Context, messages: list[dict], **options) -> dict:
    response = context.client.chat.completions.create(**context.model.request, messages=messages, tools=TOOLS, **options)
    return {"reply": response.choices[0].message,
            "tokens": [token_counts(response.usage)]}


def ask_model(state: State, runtime: Runtime[Context]) -> dict:
    return _call(runtime.context, state["messages"])


def next_node(state: State, runtime: Runtime[Context]) -> Literal["run_tools", "last_turn", "__end__"]:
    if not state["reply"].tool_calls:
        return "__end__"
    return "run_tools" if len(state["steps"]) < runtime.context.max_steps else "last_turn"


def run_tools(state: State, runtime: Runtime[Context]) -> dict:
    reply, context = state["reply"], runtime.context
    messages: list[dict] = [{
        "role": "assistant",
        "content": reply.content,
        "tool_calls": [{"id": c.id, "type": "function",
                        "function": {"name": c.function.name, "arguments": c.function.arguments}}
                       for c in reply.tool_calls],
    }]
    steps = []
    for c in reply.tool_calls:
        args, output = call_tool(context.db, c.function.name, c.function.arguments)
        steps.append({"tool": c.function.name, "args": args, "output": output})
        if context.on_step:
            context.on_step(steps[-1])
        messages.append({"role": "tool", "tool_call_id": c.id, "content": output})
    return {"messages": messages, "steps": steps}


def last_turn(state: State, runtime: Runtime[Context]) -> dict:
    turn = [{"role": "user", "content": FINAL_TURN}]
    return _call(runtime.context, state["messages"] + turn, tool_choice="none") | {"messages": turn, "exhausted": True}


_builder = StateGraph(State, context_schema=Context)
_builder.add_node(ask_model)
_builder.add_node(run_tools)
_builder.add_node(last_turn)
_builder.add_edge(START, "ask_model")
_builder.add_conditional_edges("ask_model", next_node)
_builder.add_edge("run_tools", "ask_model")
_builder.add_edge("last_turn", END)
GRAPH = _builder.compile()


def langgraph_agent(client, question: str, evidence: str, db: Database,
                    max_steps: int = 15, on_step=None, model: ModelConfig = LUNA) -> Result:
    db.check_grants()
    end = GRAPH.invoke({"messages": _messages(question, evidence, db.overview(), db.dialect), "steps": [], "tokens": []},
                       context=Context(client, db, model, max_steps, on_step))
    sql, no_answer = _read(end["reply"].content or "")
    exhausted = end.get("exhausted", False)
    if exhausted and not sql and not no_answer:
        queries = [s["args"]["query"] for s in end["steps"]
                   if s["tool"] == "run_sql" and isinstance(s["args"], dict) and "query" in s["args"]]
        sql = str(queries[-1]) if queries else ""
    total = [sum(counts) for counts in zip(*end["tokens"], strict=True)]
    result = Result(no_answer=no_answer, steps=end["steps"], exhausted=exhausted, model=model,
                    input_tokens=total[0], output_tokens=total[1], cached_tokens=total[2], written_tokens=total[3])
    result.use(db, sql)
    return result
