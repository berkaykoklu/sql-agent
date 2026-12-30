# Architecture

How sql-agent works, from a question to an answer.

- [`architecture.html`](architecture.html) is the same system as an interactive diagram. Download it and open it in a browser.
  Click through each step, and switch between the local and the public way to run it.
- The code names in this file have a test (`tests/test_docs.py`). It fails when a name does not exist.

## The idea

1. The model does not get the data. It gets a **map**: tables, their descriptions, row counts and joins.
2. The model asks for the details that it needs, with three tools.
3. The model writes one `SELECT`. The program runs it.
4. **The prompt is not a defence.** The guard and the grants of the database decide what a query can do.

## The parts

```mermaid
flowchart LR
    person([Person]) --> web[Web server<br/>FastAPI]
    person --> cli[Command line<br/>ask]
    eval[Evaluation<br/>eval/run.py] --> agent
    web --> agent[Explorer agent<br/>agent.py]
    cli --> agent
    agent <-->|map, question,<br/>tool results| llm[(gpt-6-luna<br/>OpenAI API)]
    agent -->|3 tools| guard[Database class<br/>tools + guard<br/>db.py]
    catalog[/Catalog<br/>column meanings/] --> guard
    guard -->|SELECT only| store[(SQLite<br/>PostgreSQL)]
    eval --> results[/results_*.jsonl/]
```

| Part | What it does | Code |
|---|---|---|
| Web server | A page that shows each step of the agent live | `sqlagent/web/__init__.py`: `create_app` |
| Sources of an answer | Reads the tables, columns, joins and filters from the SQL that ran | `sqlagent/sources.py`: `sources` |
| Approved formulas | Puts the formula of the company into the SQL, and refuses a query that counts a row two times | `sqlagent/formulas.py`: `check`, `expand` |
| Scanner | Writes the first catalog of an unknown database. Our code closes the sensitive columns first | `sqlagent/scan.py`: `facts`, `message`, `ask_model`, `catalog` |
| Sentence | Says the answer in the language of the question. A program checks its numbers | `sqlagent/sentence.py`: `sentence` |
| Path of the data | Draws the rows, joins and steps from the tables to the answer | `sqlagent/path.py`: `path` |
| Public mode | For other people: keys, a fixed list of databases, and limits | `sqlagent/web/public.py`: `Public`, `Question` |
| Command line | The same agent in a terminal | `sqlagent/cli.py`: `main` |
| Explorer agent | The loop between the model and the tools | `sqlagent/agent.py`: `agent` |
| Critic | A second model call that reviews the answer. Off by default, because it did not help | `sqlagent/critic.py`: `review` |
| Model settings | Name, price and server of the model | `sqlagent/model.py`: `ModelConfig` |
| Database class | Schema, the three tools, and the read-only guard | `sqlagent/db.py`: `Database` |
| Catalog | What each table and column means, and which columns are open or private. A JSON file, or the BIRD CSV files | `sqlagent/catalog.py`: `load`, `chosen`, `open_columns`, `private_columns`, `from_bird_csv` |
| Evaluation | Runs BIRD questions and compares the rows | `eval/run.py`: `evaluate` |
| Approval example | A person approves each query on a guarded table. Uses LangGraph. The product does not use it | `examples/langgraph_approval.py`: `Approvals` |

## How a question runs

```mermaid
sequenceDiagram
    participant P as Person
    participant W as Web server
    participant A as Agent
    participant M as Model
    participant D as Database class
    P->>W: question, optional hint
    W->>A: start in a new thread
    A->>M: rules, map, question
    loop until the model has the query
        M->>A: tool call
        A->>D: describe_table, column_values or run_sql
        D-->>A: short text, or the error
        A->>M: the text
        A-->>W: the step (live)
    end
    M->>A: final query, or "the data has no answer"
    A->>W: result
    W->>D: run the final query (first 50 rows)
    W-->>P: rows, query, time, cost
```

| Tool | The model learns |
|---|---|
| `describe_table(table)` | Columns, types, keys and the meaning of each column |
| `column_values(table, column, search)` | How a value is written, for example `'east Bohemia'`. If nothing matches, the values that are almost the same |
| `run_sql(query)` | The number of rows (0, 1, more) and the columns, or the error. With `"rows": "visible"`: the first 20 rows |

- An error is not the end. The model gets it as text and tries again.
- After 15 tool calls, the model gets one last turn without tools. One turn can hold many calls, so the number can be a
  little higher.
- The model can also say that the data has no answer. Then no query runs.
- A typical question takes about 5 seconds and costs about $0.001.

**Before the first question**, the person connects a database. The `Database` class reads the schema one time and counts the
rows. The tools use this copy. A table name from the model is used only if it matches a name in this copy.
On PostgreSQL, the map shows only what the login can read. The queries share a few connections, and the program cleans each one after a query.

## Two ways to run it

| | Local | Public (`--public`) |
|---|---|---|
| For | You, on your computer | Other people |
| Who can open it | Only this computer (`127.0.0.1`) | A person with the key of a role |
| Databases | Any URL that you enter | A fixed list for each role |
| Limits | None | Questions for each minute, 8 at the same time, 120 seconds, a daily budget |
| Docker | No | Yes, see the [README](../README.md#run-it-in-docker) |

```mermaid
flowchart LR
    visitor([Visitor + key]) --> web[Web server<br/>--public]
    web --> limits{Key, rate}
    limits -->|refused| visitor
    limits -->|ok| agent[Explorer agent]
    agent --> budget{Time and<br/>daily budget left?}
    budget -->|yes| llm[(gpt-6-luna)]
    agent --> db[Database class] --> pg[(Login of<br/>this role)]
```

## What stops a bad query

We assume that the model can write any query. The cause can be a mistake, or an instruction hidden in the data.

| Layer | SQLite | PostgreSQL |
|---|---|---|
| One statement only | the driver | `check_single_select` |
| No writes | `mode=ro` and an authorizer | read-only transaction |
| Time limit of 10 seconds | progress handler | `statement_timeout` |
| Forbidden tables | the authorizer, if you give a table list | **the grants of the login** |
| Private columns | the authorizer. It also refuses views, `NATURAL JOIN` and `USING` | **the grants of the login**. The program checks them at the start and before each question |

- On PostgreSQL, a table list only focuses the agent. It does not protect data. Give each role its own login.
- The program refuses a login with superuser rights, and a login that can change a table.
- The program refuses other databases, because it has no read-only guard for them.
- The program reads at most 10,000 rows of one agent query. The model sees 20 of them, and none when the rows are hidden (the default for your own database).

[`SECURITY.md`](SECURITY.md) has each attack, its test and the known limits.

## Where data goes

| Data | Where it goes | How long |
|---|---|---|
| Question, map, tool results | OpenAI | See the terms of OpenAI |
| Open databases | Memory of the web server | Until the server stops |
| Spending of each role and day (public mode) | The spending file | Until you delete it |
| Answers of the evaluation | `results_*.jsonl` in the repository | Permanent. They are published evidence |
| API key and database URLs | Environment variables, usually from `.env` | Not in the repository |

**For your own database, the tool results hold no rows, unless the catalog says `"rows": "visible"`.** The values in its `values` lists go to
OpenAI in both cases. For the public BIRD databases, the tool results hold real values.

## How we measure it

The evaluation uses the same agent code as the product. An answer is correct if its rows equal the rows of the reference query.

| 300 held-out BIRD questions | Correct |
|---|---|
| One model call, no tools | 57.7% |
| Explorer agent | **65.0%** |

These runs use the BIRD hint. See the [README](../README.md#results) for the runs without it and for the limits of the numbers.
They are from before the agent could say that the data has no answer.

On each pull request, CI runs:
- lint, types and all tests, with a small PostgreSQL database;
- the Docker image with a fake model, checked from outside;
- 50 questions with the real model, if the agent changed. More than 5 wrong answers fail the pull request.

## What comes later

The [roadmap](ROADMAP.md) plans these parts. No code exists for them yet. First: monitoring and a deployment to one cloud.
Later: a fine-tuned small model, and a router that sends easy questions to it.

## Limits of this document

- It does not include the application design of 26 December 2026. That file was not in the repository.
- The links in the diagram go to one fixed commit. The commit is in the panel of each step.
- We made the diagram with [architecture-diagram-skill](https://github.com/konraddzbik/architecture-diagram-skill) (MIT license).
