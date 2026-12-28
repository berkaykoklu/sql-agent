import html
import json
import re
from dataclasses import dataclass, field

from sqlagent import critic
from sqlagent.db import Database
from sqlagent.model import LUNA, ModelConfig

_RULES = """<rules>
- Return exactly the columns the question asks for, in the order the question mentions them.
  No extra columns (no IDs, counts or helper columns unless the question asks for them).
- Use the <hint>'s definitions of columns, values and formulas. Write a formula with its SQL meaning:
  AVG for an average, CAST(numerator AS REAL) * 100 / denominator for a percentage and
  CAST(numerator AS REAL) / denominator for any other ratio, so no division is done on integers.
- The <hint> may use pseudo-functions such as DIVIDE, SUBTRACT or MAX(COUNT(...)).
  Translate them to <DIALECT>: a / b, a - b, ORDER BY COUNT(*) DESC LIMIT 1.
- Return numbers as numbers. For "N decimal places" use ROUND(value, N); never printf, string formatting or a % sign.
- Return names as stored: first name and last name in separate columns, never concatenated.
- When the question asks to rank, include the rank as a column computed with RANK() OVER (...).
- For "the highest/lowest X" use ORDER BY ... LIMIT 1; for "top N" use LIMIT N. Otherwise do not use LIMIT.
  When ordering to find a highest or lowest value, exclude NULL and empty values.
- Do not add filters that neither the question nor the hint asks for.
- When similar columns exist in several tables (for example per-race results and season standings),
  check the candidates with describe_table and pick the one that matches the question's meaning.
- Copy literal values exactly as they are written in the data (spelling and case).
- Use only tables and columns that exist.
</rules>"""

_EXAMPLES = """<examples>
<example>
<question>Which author wrote the most books?</question>
<hint>most books refers to MAX(COUNT(book_id))</hint>
<learned>books(book_id, title, author_id, year, genre); authors(author_id, name, country)</learned>
<sql>SELECT a.name FROM authors AS a JOIN books AS b ON b.author_id = a.author_id
GROUP BY a.author_id ORDER BY COUNT(b.book_id) DESC LIMIT 1</sql>
</example>
<example>
<question>What percentage of books are science fiction?</question>
<hint>percentage = DIVIDE(COUNT(genre = 'Sci-Fi'), COUNT(book_id)) * 100</hint>
<learned>column_values(books, genre) → 'Novel' (310), 'Sci-Fi' (74), 'Poetry' (21)</learned>
<sql>SELECT CAST(SUM(genre = 'Sci-Fi') AS REAL) * 100 / COUNT(book_id) FROM books</sql>
</example>
<example>
<question>List the titles of books by authors from the uk that were loaned in 2023.</question>
<hint>loaned in 2023 refers to loan_date in 2023</hint>
<learned>column_values(authors, country, search="uk") → 'UK' (12); loans(loan_id, book_id, member_id, loan_date)</learned>
<sql>SELECT DISTINCT b.title FROM books AS b JOIN authors AS a ON a.author_id = b.author_id
JOIN loans AS l ON l.book_id = b.book_id
WHERE a.country = 'UK' AND l.loan_date >= '2023-01-01' AND l.loan_date < '2024-01-01'</sql>
</example>
</examples>"""

_NO_ANSWER_EXAMPLE = """<example>
<question>Which publisher sold the most copies?</question>
<hint>none</hint>
<learned>books(book_id, title, author_id, year, genre); no table has publishers or sales</learned>
<no_answer>The database has no publishers and no sales numbers.</no_answer>
</example>
</examples>"""

SYSTEM = f"""<role>You are an expert <DIALECT> analyst.</role>

<task>Write one <DIALECT> SELECT statement that answers the <question>. The <database> block only
lists tables and joins; use the tools to learn the columns and values you need.</task>

<tools_usage>
- describe_table: columns, types, keys and what each column means. Call it for every table you plan to use.
- column_values: how values are actually written. Pass search for any value taken from the question
  (names, places, categories); omit search to see a column's categories.
- run_sql: run your query and check the result before answering.
You may call several tools in one turn.
</tools_usage>

{_RULES}

<output>When you are done, reply with only the final SQL inside <sql></sql> tags.
If no table or column holds what the question asks for, reply with only <no_answer>what is missing, in one sentence</no_answer>.
Do this in place of a query for a different question, an invented column, NULL or 0. First look at each table that could
hold it. A count of 0 or an empty result for data that exists is a normal answer.</output>

{_EXAMPLES.replace("</examples>", _NO_ANSWER_EXAMPLE)}"""

# the same rules and examples without the tools, so a comparison with the agent measures the tools
ONE_SHOT_SYSTEM = f"""<role>You are an expert <DIALECT> analyst.</role>

<task>Write one <DIALECT> SELECT statement that answers the <question>. The <database> block lists tables
and joins; the <columns> block describes every column. You cannot run queries.</task>

{_RULES.replace("check the candidates with describe_table and pick", "compare the candidates and pick")}

<output>Reply with only the final SQL inside <sql></sql> tags.</output>

{re.sub("<learned>.*</learned>\n", "", _EXAMPLES)}"""


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }}


TOOLS = [
    _tool("describe_table", "List a table's columns with types, keys and the meaning of each column.",
          {"table": {"type": "string"}}, ["table"]),
    _tool("column_values", "Show how values in a column are written. With search: up to 20 distinct "
          "values containing the text (case-insensitive) and their counts. Without: the 10 most "
          "common values and the number of distinct values.",
          {"table": {"type": "string"}, "column": {"type": "string"}, "search": {"type": "string"}},
          ["table", "column"]),
    _tool("run_sql", "Run a read-only SQL query and see the first 20 rows or the error message.",
          {"query": {"type": "string"}}, ["query"]),
]


@dataclass
class Result:
    model: ModelConfig
    sql: str = ""
    no_answer: str = ""  # what the data does not have; then there is no query
    steps: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    exhausted: bool = False
    sql_before_critic: str | None = None
    critic: list[dict] = field(default_factory=list)
    reverted: bool = False

    @property
    def cost(self) -> float:
        return self.model.cost(self.input_tokens, self.output_tokens)

    def add_usage(self, resp) -> None:
        self.input_tokens += resp.usage.prompt_tokens
        self.output_tokens += resp.usage.completion_tokens


def extract_sql(text: str) -> str:
    match = re.search(r"<sql>(.*?)</sql>", text, re.DOTALL | re.IGNORECASE)
    if match:
        # inside XML tags the model sometimes writes > as &gt; and " as \"
        return html.unescape(match.group(1)).replace('\\"', '"').strip()
    match = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return (match.group(1) if match else text).strip()


def _read(text: str) -> tuple[str, str]:
    """(sql, no_answer): the reply is a query, or it says what the data does not have."""
    if match := re.search(r"<no_answer>(.*?)(?:</no_answer>|\Z)", text, re.DOTALL | re.IGNORECASE):
        return "", match.group(1).strip() or "The data has no answer to this question."
    return extract_sql(text), ""


def call_tool(db: Database, name: str, raw_args: str) -> tuple[dict | None, str]:
    try:
        args = json.loads(raw_args)
        if name == "describe_table":
            return args, db.describe_table(str(args["table"]))
        if name == "column_values":
            search = args.get("search")
            return args, db.column_values(str(args["table"]), str(args["column"]),
                                       str(search) if search else None)
        if name == "run_sql":
            return args, db.run(str(args["query"]))
        return args, f"ERROR: unknown tool '{name}'"
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return None, f"ERROR: bad arguments for {name}: {str(raw_args)[:200]}"


FINAL_TURN = "Step limit reached. Reply now with your final SQL inside <sql></sql> tags, or with <no_answer></no_answer>."


def _messages(question: str, evidence: str, overview: str, dialect: str = "SQLite", system: str = SYSTEM) -> list[dict]:
    user = f"{overview}\n<hint>{evidence or 'none'}</hint>\n<question>{question}</question>"
    return [{"role": "system", "content": system.replace("<DIALECT>", dialect)}, {"role": "user", "content": user}]


def _explore(client, messages: list[dict], db: Database, result: Result, max_steps: int, on_step=None) -> None:
    for _ in range(max_steps + 1):
        resp = client.chat.completions.create(
            **result.model.request, messages=messages, tools=TOOLS)
        result.add_usage(resp)
        msg = resp.choices[0].message
        if not msg.tool_calls:
            result.sql, result.no_answer = _read(msg.content or "")
            return
        if len(result.steps) >= max_steps:
            break
        messages.append({
            "role": "assistant",
            "content": msg.content,
            "tool_calls": [
                {"id": c.id, "type": "function",
                 "function": {"name": c.function.name, "arguments": c.function.arguments}}
                for c in msg.tool_calls
            ],
        })
        for c in msg.tool_calls:
            args, output = call_tool(db, c.function.name, c.function.arguments)
            result.steps.append({"tool": c.function.name, "args": args, "output": output})
            if on_step:
                on_step(result.steps[-1])
            messages.append({"role": "tool", "tool_call_id": c.id, "content": output})
    result.exhausted = True
    messages.append({"role": "user", "content": FINAL_TURN})
    resp = client.chat.completions.create(
        **result.model.request, messages=messages, tools=TOOLS, tool_choice="none")
    result.add_usage(resp)
    result.sql, result.no_answer = _read(resp.choices[0].message.content or "")
    if not result.sql and not result.no_answer:
        queries = [s["args"]["query"] for s in result.steps
                   if s["tool"] == "run_sql" and isinstance(s["args"], dict) and "query" in s["args"]]
        result.sql = str(queries[-1]) if queries else ""


def one_shot(client, question: str, evidence: str, db: Database, model: ModelConfig = LUNA) -> Result:
    """One call without tools: the prompt holds the map and the description of every column."""
    columns = "\n\n".join(db.describe_table(t) for t in db.table_names)
    schema = f"{db.overview()}\n<columns>\n{columns}\n</columns>"
    resp = client.chat.completions.create(
        **model.request, messages=_messages(question, evidence, schema, db.dialect, ONE_SHOT_SYSTEM))
    result = Result(model=model, sql=extract_sql(resp.choices[0].message.content or ""))
    result.add_usage(resp)
    return result


def _returns_rows(db: Database, sql: str) -> bool:
    return bool(sql.strip()) and not db.run(sql).startswith(("ERROR", "(0 rows)"))


def agent(client, question: str, evidence: str, db: Database,
          max_steps: int = 15, critic_rounds: int = 0, on_step=None, model: ModelConfig = LUNA) -> Result:
    db.check_grants()  # before the model gets anything
    overview = db.overview()
    messages = _messages(question, evidence, overview, db.dialect)
    result = Result(model=model)
    _explore(client, messages, db, result, max_steps, on_step)
    if critic_rounds and not result.no_answer:  # the critic reviews only a query
        result.sql_before_critic = result.sql
    for _ in range(critic_rounds):
        if result.no_answer:
            break
        output = db.run(result.sql)
        if output.startswith("ERROR"):  # a failing query needs no model to notice
            verdict, turn = "ERROR", critic.ERROR_TURN.format(error=output.removeprefix("ERROR: "))
            result.critic.append({"verdict": verdict, "feedback": output})
        else:
            columns = "\n\n".join(dict.fromkeys(s["output"] for s in result.steps if s["tool"] == "describe_table"))
            verdict, feedback, resp = critic.review(
                client, model, question, evidence, overview, columns, result.sql, output)
            result.add_usage(resp)
            result.critic.append({"verdict": verdict, "feedback": feedback})
            if verdict != "REVISE":
                break
            turn = critic.REVISE_TURN.format(feedback=feedback)
        previous = result.sql
        messages.append({"role": "assistant", "content": f"<sql>{previous}</sql>"})
        messages.append({"role": "user", "content": turn})
        _explore(client, messages, db, result, len(result.steps) + 5, on_step)
        if _returns_rows(db, previous) and not _returns_rows(db, result.sql):
            result.sql, result.no_answer, result.reverted = previous, "", True
            break
    return result
