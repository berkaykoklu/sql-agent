import html
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlagent import critic
from sqlagent.db import Database, SafeError, keep_cents
from sqlagent.formulas import expand
from sqlagent.model import LUNA, ModelConfig, token_counts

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
- Do not add filters that neither the question nor the hint asks for. One exception: when a table or column note says that
  some rows do not count, leave these rows out, also in a simple count, unless the question asks for them.
  A note that only explains a code, such as "X = cancelled", does not say this: keep these rows.
- Never write a rate, price or factor that you assume, such as a tax of 20%. Find the column that holds it, also in a table
  that you did not open yet. A number that the question or the hint gives is not an assumption.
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

# added for a person who talks to the agent; the BIRD evaluation does not use it, so its published prompt stays the same
TALK = """

<talk>
The <question> comes from a person in a conversation. <today> is the date of this person.
- <earlier> holds the previous questions and their SQL. When the question continues them ("and the month before?",
  "only in the app"), keep each filter and calculation of the last SQL that the question does not change.
  When the question is complete without them, ignore <earlier>.
- Turn each relative date into fixed dates and write these in the SQL. Do not use the clock of the database.
  "Last month" is the full calendar month before <today>. "The month before" is the month before the one in <earlier>.
- For a relative date, look up the first and the last date in the data with run_sql.
Start your final reply with <language></language>: the name of the language of the <question>, such as English.
After the <sql></sql> or the <no_answer></no_answer>, add <reading></reading>. It tells the person how you read the question.
- Write one statement for each line, 4 lines at most.
- Line 1 says what you calculate, and from which rows. It is a statement, not a copy of the question.
  It is complete without <earlier>, and it has the names and dates that you used. Write each period with its first and its
  last day as YYYY-MM-DD. Example: "Last month" is May 2026: I count all orders from 2026-05-01 to 2026-05-31.
- Then one line for each word that has more than one meaning, such as "best" or "active": the one meaning that you used.
- Then, only when it is true: a line that says that the data covers only a part of the period, with its last date, and a line
  that starts with "Approximate:" (in the language of the question) and says which part of the result is not exact and why.
- Write each line of the <reading> and the <no_answer> in the language that you gave in <language>. The language of the
  examples, of the names in the database and of <earlier> does not matter.
- State what you did. Never write "probably", "maybe", "about" or "I think".
</talk>"""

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
    sql: str = ""  # the query that runs
    written: str = ""  # the query as the model wrote it, with METRIC(name)
    formulas: list[str] = field(default_factory=list)  # the approved formulas in it
    problem: str = ""  # why its last query cannot run: it uses a formula in a wrong way
    reading: list[str] = field(default_factory=list)  # how the agent read the question; only in a conversation
    no_answer: str = ""  # what the data does not have; then there is no query
    first_no_answer: str = ""  # what it said before our code showed it more tables
    steps: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0  # a part of the input
    written_tokens: int = 0  # a part of the input
    exhausted: bool = False
    sql_before_critic: str | None = None
    critic: list[dict] = field(default_factory=list)
    reverted: bool = False

    @property
    def cost(self) -> float:
        return self.model.cost(self.input_tokens, self.output_tokens, self.cached_tokens, self.written_tokens)

    def use(self, db: Database, sql: str) -> None:
        self.written, self.sql, self.formulas, self.problem = sql, "", [], ""
        try:
            self.sql, self.formulas = expand(sql, db)
        except SafeError as e:
            self.problem = str(e)

    def add_usage(self, resp) -> None:
        for name, n in zip(("input_tokens", "output_tokens", "cached_tokens", "written_tokens"), token_counts(resp.usage), strict=True):
            setattr(self, name, getattr(self, name) + n)


def _exact(db: Database, sql: str) -> str:
    return keep_cents(sql) if db.dialect == "PostgreSQL" else sql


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


def _reading(text: str) -> tuple[str, list[str]]:
    """(the reply without the reading, the lines of the reading)"""
    text = re.sub(r"\s*<language>[^<]*</language>\s*", "", text, flags=re.IGNORECASE)  # it only helps the model to keep one language
    match = re.search(r"<reading>(.*?)(?:</reading>|\Z)", text, re.DOTALL | re.IGNORECASE)
    if not match:
        return text, []
    lines = [html.unescape(line).strip(" -•\t") for line in match[1].splitlines()]
    return text[:match.start()] + text[match.end():], [line for line in lines if line]


def dates_agree(reading: list[str], sql: str) -> bool:
    """Each date in the first sentence of the reading is in the SQL: the day, the day after it, its month or its year.
    A later sentence can name the last date of the data, which is not in the SQL."""
    first = re.split(r"(?<=[.!])\s", reading[0])[0] if reading else ""
    for text in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", first):
        try:
            day = date.fromisoformat(text)
        except ValueError:
            return False
        # BIRD and other databases also write a month as 201305
        forms = (text, str(day + timedelta(1)), text[:7] + "'", text[:7] + "%", f"{day:%Y%m}", f"'{day:%Y}'", f"'{day:%Y}%", f"= {day:%Y}")
        if not any(form in sql for form in forms):
            return False
    return True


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
            return args, db.run(_exact(db, expand(str(args["query"]), db)[0]))
        return args, f"ERROR: unknown tool '{name}'"
    except SafeError as e:  # a formula in a wrong way
        return args, f"ERROR: {e}"
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return None, f"ERROR: bad arguments for {name}: {str(raw_args)[:200]}"


MAX_LOOK_AGAIN = 12_000  # characters of table descriptions
LOOK_AGAIN = """You did not open these tables before you said that the data has no answer:

<tables>
{tables}
</tables>

Does one of them hold what is missing? If yes, continue with the tools and reply with the final SQL. If no, reply with the same
<no_answer></no_answer>. Do not answer a different question, and do not replace what is missing with something similar.
Use the output format of your first instructions."""

FINAL_TURN = "Step limit reached. Reply now with your final SQL inside <sql></sql> tags, or with <no_answer></no_answer>."


def _messages(question: str, evidence: str, overview: str, dialect: str = "SQLite", system: str = SYSTEM,
              today: date | None = None, earlier: Sequence[tuple[str, str]] = ()) -> list[dict]:
    user = f"{overview}\n<hint>{evidence or 'none'}</hint>\n<question>{question}</question>"
    if today:
        system += TALK
        turns = "\n".join(f"<turn>\n<question>{q}</question>\n<sql>{sql or 'no answer in the data'}</sql>\n</turn>" for q, sql in earlier)
        user = f"{overview}\n<today>{today:%A} {today}</today>\n<earlier>\n{turns or 'none'}\n</earlier>{user.removeprefix(overview)}\n"
        user += "Your final reply starts with the <language> of this question. Write the <reading> and the <no_answer> in it."
    return [{"role": "system", "content": system.replace("<DIALECT>", dialect)}, {"role": "user", "content": user}]


def _explore(client, messages: list[dict], db: Database, result: Result, max_steps: int, on_step=None) -> None:
    corrected = False
    for _ in range(max_steps + 1):
        resp = client.chat.completions.create(
            **result.model.request, messages=messages, tools=TOOLS)
        result.add_usage(resp)
        msg = resp.choices[0].message
        if not msg.tool_calls:
            text, result.reading = _reading(msg.content or "")
            sql, result.no_answer = _read(text)
            result.use(db, sql)
            if not result.problem or corrected:
                return
            corrected = True  # one time only
            messages.append({"role": "assistant", "content": msg.content})
            messages.append({"role": "user", "content": critic.ERROR_TURN.format(error=result.problem)})
            continue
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
        } | ({"output": msg.output} if getattr(msg, "output", None) else {}))  # only sqlagent.model.ResponsesClient has it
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
    text, result.reading = _reading(resp.choices[0].message.content or "")
    sql, result.no_answer = _read(text)
    if not sql and not result.no_answer:
        queries = [s["args"]["query"] for s in result.steps
                   if s["tool"] == "run_sql" and isinstance(s["args"], dict) and "query" in s["args"]]
        sql = str(queries[-1]) if queries else ""
    result.use(db, sql)


def _unopened(db: Database, steps: list[dict]) -> list[str]:
    """The tables that the agent did not open. The neighbors of the opened ones come first, because they are more likely to help."""
    opened = {str(s["args"].get("table", "")).lower() for s in steps if s["tool"] == "describe_table" and isinstance(s["args"], dict)}
    near = {end[0].lower() for j in db.schema_map()["joins"] if {j["from"][0].lower(), j["to"][0].lower()} & opened
            for end in (j["from"], j["to"])}
    return sorted((t for t in db.table_names if t.lower() not in opened), key=lambda t: t.lower() not in near)


def _look_again(client, messages: list[dict], db: Database, result: Result, on_step=None) -> None:
    """The agent says that the data has no answer. Our code shows it the tables that it did not open, one time only."""
    shown: list[str] = []
    size = 0
    for t in _unopened(db, result.steps):
        text = db.describe_table(t)
        if shown and size + len(text) > MAX_LOOK_AGAIN:
            break
        shown.append(text)
        size += len(text)
        result.steps.append({"tool": "describe_table", "args": {"table": t}, "output": text})
        if on_step:
            on_step(result.steps[-1])
    if not shown:
        return
    before = result.first_no_answer, _ = result.no_answer, result.reading
    messages.append({"role": "assistant", "content": f"<no_answer>{result.no_answer}</no_answer>"})
    messages.append({"role": "user", "content": LOOK_AGAIN.format(tables="\n\n".join(shown))})
    _explore(client, messages, db, result, len(result.steps) + 5, on_step)
    if not result.no_answer and db.run(result.sql).startswith("ERROR"):
        result.use(db, "")
        result.no_answer, result.reading = before


def one_shot(client, question: str, evidence: str, db: Database, model: ModelConfig = LUNA) -> Result:
    """One call without tools: the prompt holds the map and the description of every column."""
    columns = "\n\n".join(db.describe_table(t) for t in db.table_names)
    schema = f"{db.overview()}\n<columns>\n{columns}\n</columns>"
    resp = client.chat.completions.create(
        **model.request, messages=_messages(question, evidence, schema, db.dialect, ONE_SHOT_SYSTEM))
    result = Result(model=model, sql=_exact(db, extract_sql(resp.choices[0].message.content or "")))
    result.add_usage(resp)
    return result


def _returns_rows(db: Database, sql: str) -> bool:
    return bool(sql.strip()) and not db.run(sql).startswith(("ERROR", "(0 rows)"))


def agent(client, question: str, evidence: str, db: Database,
          max_steps: int = 15, critic_rounds: int = 0, on_step=None, model: ModelConfig = LUNA,
          today: date | None = None, earlier: Sequence[tuple[str, str]] = (), look_again: bool = True) -> Result:
    """With `today`, a person talks to the agent: it can use the `earlier` questions with their SQL, and it says how it read
    the question."""
    db.check_grants()  # before the model gets anything
    overview = db.overview()
    messages = _messages(question, evidence, overview, db.dialect, today=today, earlier=earlier)
    result = Result(model=model)
    _explore(client, messages, db, result, max_steps, on_step)
    if look_again and result.no_answer and not result.exhausted:
        _look_again(client, messages, db, result, on_step)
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
        previous, written = result.sql, result.written
        messages.append({"role": "assistant", "content": f"<sql>{written}</sql>"})
        messages.append({"role": "user", "content": turn})
        _explore(client, messages, db, result, len(result.steps) + 5, on_step)
        if _returns_rows(db, previous) and not _returns_rows(db, result.sql):
            result.use(db, written)
            result.no_answer, result.reverted = "", True
            break
    result.sql = _exact(db, result.sql)  # the person sees the query that ran
    return result
