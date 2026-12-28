# Architecture

How sql-agent works, from a question to an answer.

- This file describes `main` at commit `d7aff6a` (25 December 2026). [Open pull requests](#what-the-open-pull-requests-change)
  has the parts that are not merged.
- [`architecture.html`](architecture.html) is the same system as an interactive diagram. Download it and open it in a browser.
  Click through each step, and switch between `main` and the open pull requests.

## The idea

1. The model does not get the data. It gets a **map**: tables, row counts and joins.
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
    guard -->|SELECT only| store[(SQLite<br/>PostgreSQL<br/>MySQL)]
    eval --> results[/results_*.jsonl/]
```

| Part | What it does | Code |
|---|---|---|
| Web server | Local page. Streams each step of the agent. Listens on `127.0.0.1` only | `sqlagent/web/__init__.py:52-114` |
| Command line | The same agent in a terminal | `sqlagent/cli.py:10-39` |
| Explorer agent | The loop between the model and the tools | `sqlagent/agent.py:160-242` |
| Critic | A second model call that reviews the answer. Off by default, because it did not help | `sqlagent/critic.py:73-81` |
| Model settings | Name, price and server of the model | `sqlagent/model.py:7-35` |
| Database class | Schema, the three tools, and the read-only guard | `sqlagent/db.py:104-320` |
| Catalog | What each table and column means. A JSON file, or the BIRD CSV files | `sqlagent/catalog.py:12-53` |
| Evaluation | Runs BIRD questions and compares the rows | `eval/run.py:50-135` |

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
    M->>A: final query in sql tags
    A->>W: result
    W->>D: run the final query (first 50 rows)
    W-->>P: rows, query, time, cost
```

| Tool | The model learns |
|---|---|
| `describe_table(table)` | Columns, types, keys and the meaning of each column |
| `column_values(table, column, search)` | How a value is written, for example `'east Bohemia'` |
| `run_sql(query)` | The first 20 rows, or the error |

- An error is not the end. The model gets it as text and tries again.
- After 15 tool calls, the model gets one last turn without tools. One turn can hold many calls, so the number can be a
  little higher.
- A typical question takes about 6 seconds and costs about $0.001.

**Before the first question**, the person connects a database. The `Database` class reads the schema one time and counts the
rows. The tools use this copy. A table name from the model is used only if it matches a name in this copy.

## What stops a bad query

We assume that the model can write any query. The cause can be a mistake, or an instruction hidden in the data.

| Layer | SQLite | PostgreSQL | MySQL, MariaDB |
|---|---|---|---|
| One statement only | the driver | `check_single_select` | `check_single_select` |
| No writes | `mode=ro` and an authorizer | read-only transaction | read-only session |
| Time limit of 10 seconds | progress handler | `statement_timeout` | `max_execution_time` |
| Forbidden tables | the authorizer, if you give a table list | **the grants of the login** | **the grants of the login** |

- On a server database, a table list only focuses the agent. It does not protect data.
- For other databases, the program has no read-only guard. It gives a warning.
- The program reads at most 10,000 rows of one agent query. The model sees 20 of them.

### A known hole in `main`

SQLite does not report the join columns of `NATURAL JOIN` and `USING` to the authorizer. So a query can read a table that is
not in the table list. We tested it on 28 December 2026 with the table list `items` and the forbidden table `regions`:

| Query | SQLite 3.45.1 | SQLite 3.53.1 |
|---|---|---|
| `SELECT name FROM (SELECT NULL AS name) FULL JOIN regions USING (name)` | refused | **shows the values** |
| `SELECT COUNT(*) FROM (SELECT 'Prague' AS name) JOIN regions USING (name)` | **shows that the value exists** | **shows that the value exists** |

Pull request #10 refuses these joins. We ran the three queries of this test on the code of the last open pull request with
SQLite 3.45.1, and it refused all of them.

## Where data goes

| Data | Where it goes | How long |
|---|---|---|
| Question, map, tool results | OpenAI | See the terms of OpenAI |
| Open connections and sessions | Memory of the web server | Until the server stops. Nothing removes them earlier |
| Answers of the evaluation | `results_*.jsonl` in the repository | Permanent. They are published evidence |
| API key and database URLs | Environment variables, usually from `.env` | Not in the repository |

**Tool results contain real values from your database.** Do not connect private data to `main`.

## How we measure it

The evaluation uses the same agent code as the product. An answer is correct if its rows equal the rows of the reference query.

| 300 held-out BIRD questions | Correct |
|---|---|
| One model call, no tools | 57.7% |
| Explorer agent | **65.0%** |

These runs use the BIRD hint. See the [README](../README.md#results) for the runs without it and for the limits of the numbers.
On each pull request, CI runs lint, types and all tests with a small PostgreSQL database.

## What the open pull requests change

The pull requests build on each other, so the order matters.

| PR | Change in the architecture |
|---|---|
| #9 | One PostgreSQL login for each role. The map shows only what the login can read. A new connection for each query |
| #10 | Private columns, marked in the catalog. Closes the SQLite hole |
| #11 | Prompt injection tests and `docs/SECURITY.md`. Refuses a login with superuser rights |
| #12 | Public mode: a key, a fixed database list, a rate limit and a daily budget for each role |
| #13, #14 | Evaluation only: a second held-out set, and questions that attack the agent or have no answer |
| #15 | The agent can say that the data has no answer |
| #16 | Accuracy gate in CI: 50 questions when the agent changes, at most 5 wrong answers |
| #17 | A check that training data has nothing from BIRD dev |

```mermaid
flowchart LR
    visitor([Visitor + key]) --> web[Web server<br/>--public]
    web --> limits{Key, rate,<br/>daily budget}
    limits -->|refused| visitor
    limits -->|ok| agent[Explorer agent]
    agent --> budget{Time and<br/>budget left?}
    budget -->|yes| llm[(gpt-6-luna)]
    agent --> db[Database class] --> pg[(Login of<br/>this role)]
```

## What comes later

The [roadmap](ROADMAP.md) plans these parts. No code exists for them yet: a fine-tuned small model on vLLM, a router that sends
easy questions to it, Langfuse traces, and a deployment to one cloud.

## Limits of this document

- It does not include the application design of 26 December 2026. That file was not in the repository.
- The line numbers are for commit `d7aff6a`.
- We made the diagram with [architecture-diagram-skill](https://github.com/konraddzbik/architecture-diagram-skill) (MIT license).
  In the diagram, a dashed line with the label "open PR" shows a part that is not in `main`.
