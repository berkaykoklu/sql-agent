# sql-agent

Ask a SQL database a question in plain language. The agent reads a map of the database. It looks up only the
tables, column meanings and values that it needs. Then it writes one read-only `SELECT`, runs it, and shows every
step.

**On 300 BIRD questions that it had not seen, the agent answered 65.0% correctly. The same model that writes SQL in
one shot answered 57.7% correctly (+7.3 points, 95% CI [+2.7, +12.0]).** The agent gets the same score on SQLite
and PostgreSQL (66.4% and 65.8% on the same 149 questions). A typical answer takes about 6 seconds and costs about
$0.001.

The costs in this README are too high. Until 28 December 2026, the program counted all input at the full price, but OpenAI
gives 90% off for the input that it reads from its cache. In a new run of 50 questions, the cost was $0.0137, not about $0.05:
about $0.0003 for one question. The accuracy numbers do not change.

These scores use the hint that BIRD gives with each question. Real users give no hint. Without it, the agent answers
55.4% of the development questions correctly, and one shot 48.4% (+7.1 points, 95% CI [+3.4, +10.7]). With the hint,
the tools make no measurable difference when both prompts describe the columns. See
[With and without the hint](#with-and-without-the-hint).

![Held-out accuracy: one-shot and explorer agent](docs/heldout.svg)

![The web UI answers two questions about the demo shop](docs/demo.gif)

The data and the results in this recording are real. The steps of the model are scripted.

Two recorded runs, step by step: https://berkaykoklu.com/projects/sql-agent

## How it works

```
question ─► map of the database (tables, row counts, joins) ─► gpt-6-luna ──┬─► <sql>…</sql> ─► answer
                                                                ▲          │
                        describe_table(t)   columns, types, keys, meaning   │
                        column_values(t,c,…) how values are really written  ├─ tool calls (≤ 15)
                        run_sql(q)           first 20 rows or the error     │
                                                                └──────────┘
```

- **The agent gets context when it needs it.** The prompt holds only the map.
  - `describe_table` gives the column meanings. They come from a catalog file that you write, or from the
    database's own column comments.
  - `column_values` shows how a value is written in the data. For example, the data has `'east Bohemia'`, not
    `'East Bohemia'`.
- **It works on SQLite and PostgreSQL.** `Database(url, catalog, tables)` refuses other databases.
  The prompt names the SQL dialect.
  - An optional table list limits what the agent can see.
  - On SQLite, the list applies to every query.
  - On server databases, the list only focuses the agent. Use the database user's grants for real access control.
- **It says when the data has no answer.** It then names what is missing and gives no query.
- **It is read-only by design.**
  - SQLite: the file opens with `mode=ro`. An authorizer allows only reads. Without the authorizer, `VACUUM INTO`
    could write a copy of the database to disk.
  - Server databases: only one `SELECT` or `WITH` statement is allowed. It runs in a read-only transaction with a
    server-side timeout.
  - The real guarantee on a server database is a user with `SELECT`-only grants. The PostgreSQL setup script
    creates one. The program refuses a PostgreSQL superuser, because one `SELECT` could read the server's files.
    It also refuses a login that can change a table.
  - [docs/SECURITY.md](docs/SECURITY.md) has the threat model: each attack, what stops it, its test, and the known
    limits.
- **It has a local web UI.** `uv run sqlagent-web` opens a page. Connect a database there and watch the agent work.
  - A live map shows each table as a cloud of points. The table that the agent reads lights up.
  - Below each answer, the page shows where it comes from: the tables, columns, joins, filters and calculations. A parser reads
    them from the SQL that ran, not from the text of the model. So the list is real, but the model can still choose a wrong
    table. The user must check the list.
  - A question can continue the one before it: "And the month before?". The agent gets the last 4 questions with their SQL.
  - Above each answer, the agent says how it read the question, with exact dates: "last month" is 2026-05-01 to 2026-05-31. The
    model writes this text, so the server compares its dates with the SQL and warns when they differ.
  - It also warns when the SQL calculates with a number that nobody gave, such as 1.20 for VAT. A parser finds these numbers, not a
    model. In 12,067 saved answers it warned 21 times, and each of these answers was wrong. The list of numbers that need no warning,
    such as 60 minutes, was written after we read these answers. So expect some false warnings on new questions.
  - It warns when a "top" answer leaves out equal results. 40 heroes are the fastest, and `LIMIT 1` shows one of them. Our code counts
    the others in the database; no model does. In 1,471 saved answers to 371 BIRD questions (four runs) it warned 27 times, on 7
    questions, and each of these answers was wrong. One false warning led to a change of the rule, so expect some on new questions.
    It does not see a `LIMIT` in a subquery, a `LIMIT` with `OFFSET`, or a rank function.
  - It warns when the question asks "how many players" and the SQL counts 5,487 rows that hold only 558 different players. In 2,762 saved
    answers to 371 BIRD questions with a corrected key it warned 24 times, on 7 questions, and 20 of these answers were wrong. The original
    BIRD key counts rows too in some of these questions: with it, 33 of 54 other answers with this warning are right. So the text gives
    both numbers and lets the person decide. The check needs the name of the table in the question, in English or Turkish, so it is silent
    when the tables have names in another language. It gave no warning in 1,259 answers for the Turkish wholesaler.
  - A result with one name and one number for each row also appears as a chart.
  - The page is in English and Turkish, with a light and a dark theme.
  - The final query lights up the joins that it uses.

## Results

All numbers use BIRD's execution accuracy. The result rows must be equal to the rows of the reference query.
Row order and duplicate rows do not count. The model is `gpt-6-luna` with `reasoning_effort: "none"`. The default is `low` now (see "Let the model think"); use `--effort none` to repeat these runs. The query
timeout is 10 seconds.

### Held-out set: 300 questions that development did not use

The held-out set contains BIRD dev questions that are not in mini-dev. `eval/make_heldout.py` picked them once
with a fixed seed: 150 simple, 107 moderate and all 43 remaining challenging questions. The code was frozen before
the run (commit `a888462`).

| | overall | simple | moderate | challenging (n=43) |
|---|---|---|---|---|
| one-shot (schema in the prompt, no tools) | 57.7% | 68.0% | 42.1% | 60.5% |
| **explorer agent** | **65.0%** | **72.7%** | **57.9%** | 55.8% |

The largest gain is on moderate questions (+15.8 points). On the 43 challenging questions, one-shot is ahead by 2
questions. For a sample this small, that difference is inside the noise.

Both runs use the BIRD hint. The one-shot prompt in this table has the schema and 3 sample rows, but no column
descriptions. The gain is therefore the effect of the better prompt and of the tools together. The next section
separates the two.

### With and without the hint

BIRD gives a hint with each question. The hint often names the column, the value or the formula. This test has four
runs on mini-dev (496 questions, SQLite). One shot and the agent get the same rules, examples and column
descriptions. Only the agent has tools.

| | with the hint | without the hint | effect of the hint |
|---|---|---|---|
| one shot with notes | 63.1% | 48.4% | −14.7 points, 95% CI [−19.0, −10.5] |
| explorer agent | 64.7% | **55.4%** | −9.3 points, 95% CI [−12.9, −5.6] |
| effect of the tools | +1.6 points, 95% CI [−1.8, +5.0]: no measurable difference | **+7.1 points, 95% CI [+3.4, +10.7]** | |

- The tools do the work of a missing hint. They help more without it than with it: +5.4 points, 95% CI [+1.0, +10.1].
- In 406 questions, the reference query needs a text value. The question alone contains every value exactly in 46%
  of them. With the hint, it is 87%, so there is little to look up.
- Without the hint, the agent costs $0.0012 per question and takes 4.5 s (median). One shot costs $0.0003 and takes
  1.1 s.
- With the hint, the better prompt alone adds +7.5 points to the first one-shot prompt (95% CI [+3.6, +11.3]).

To get these numbers again:

```bash
uv run python eval/report.py results_one_shot_notes.jsonl results_explorer.jsonl --baseline one_shot_notes
uv run python eval/report.py results_one_shot_no_hint.jsonl results_explorer_no_hint.jsonl --baseline one_shot_notes:no_hint
```

### Table descriptions in the first message

The first message lists the tables of the database. It can now also show a description of each table from the catalog. We
wrote one for each of the 75 tables, from the schemas, the column notes and the data, not from the questions. Then we ran
mini-dev without the hint.

| | Accuracy | Tool calls to open a table, per question | $ per question |
|---|---|---|---|
| Without descriptions | 54.0% | 2.66 | $0.00135 |
| With descriptions | 53.8% | 2.42 | $0.00133 |

- There is no measurable difference: −0.2 points, 95% CI [−3.2, +2.8]. The descriptions fixed 28 answers and broke 29.
- We expected +2 to +3 points. The table names of BIRD are already clear, and the agent can open a table to read more.
  A database with unclear names can give another result. We did not measure that.
- It is one run for each side, on different days.

```bash
uv run python eval/report.py results_explorer_no_answer.jsonl results_table_notes.jsonl --baseline explorer:no_hint:no_answer
```

### The longer prompt of the web page

The web page and the command line use a longer prompt than the runs above. It has the rules for follow-up questions, and
the agent must say how it read the question. We ran mini-dev without the hint with this prompt.

| | Accuracy | Tool calls per question | $ per question | Seconds per question, p50 |
|---|---|---|---|---|
| Published prompt | 54.0% | 6.74 | $0.00135 | 5.2 |
| Longer prompt | 53.6% | 6.43 | $0.00145 | 5.2 |

- There is no measurable difference: −0.4 points, 95% CI [−3.0, +2.2]. It fixed 21 answers and broke 23.
- Each question costs 7% more.
- It is one run for each side, on different days. BIRD has no conversations, so this does not measure follow-up questions.

```bash
uv run python eval/report.py results_explorer_no_answer.jsonl results_talk.jsonl --baseline explorer:no_hint:no_answer
```

### The language of the answer

The agent says how it read the question, in the language of the question. Sometimes it used a different one, most often Turkish for
an English question. The prompt had a Turkish example and a rule about Turkish. Now the model first writes the name of the language.

| Answers in a different language | Old prompt | New prompt |
|---|---|---|
| 128 English questions (16 questions, each asked 8 times) | 6 | 0 |
| 32 Turkish, German and Spanish questions | not measured again | 0 |

- To write the same rule again without Turkish words was not enough: 1 of 64 answers was still in a different language.
- Half of the questions came after a question in a different language. `scripts/check_language.py` runs this test (about $0.02).
- The same prompt writes the SQL, so we ran mini-dev again: 52.8%, before 53.6%. There is no measurable difference: −0.8 points,
  95% CI [−3.4, +1.8]. It fixed 20 answers and broke 24. It is one run for each side.

```bash
uv run python eval/report.py results_talk.jsonl results_language.jsonl --baseline explorer:no_hint:talk
```

### Values that a person writes differently

People write `Berln`, `IZMIR` or `Powerbank`, and the data has `Berlin`, `Izmir` and `Power Bank`. When a search with `column_values`
finds nothing, the tool now shows up to five values that are written almost the same (`sqlagent/similar.py`).
We asked the demo shop 28 questions with such a value, four times each, with the old and the new tool in the same run:

| Right answers | Old tool | New tool |
|---|---|---|
| 16 questions that we used to select the text of the tool | 56 of 64 | 63 of 64 |
| 12 questions that we wrote after that | 24 of 48 | **40 of 48** |
| Mean tool calls | 4.4 | 3.5 |

- The first text of the tool was not better: 53 of 64, and 55 of 64 with the old tool. It said that the values are "not the same", and
  the model then used the spelling with the error. The new text says that such a query finds nothing.
- The 9 answers that are still wrong use the spelling of the question, although the tool showed the right one. They count 0 rows.
- A different digit is a different thing: `TR061` does not show `TR060`. But `2012-02` shows `201202`.
- The code is Python and the same for SQLite and PostgreSQL. `pg_trgm` is an extension that the owner of a database must install,
  and SQLite has nothing similar in its standard build. The tool reads the 10,000 most common values and stops after 1 second.
- `scripts/check_spelling.py` runs this test (about $0.02).
- mini-dev: 52.6%, before 52.8%. There is no measurable difference: −0.2 points, 95% CI [−2.8, +2.4]. The tool showed similar values
  in 5 of the 496 questions: BIRD questions seldom have a value with a different spelling. It is one run for each side.

```bash
uv run python eval/report.py results_language.jsonl results_similar.jsonl --baseline explorer:no_hint:talk:language
```

### The same questions in Turkish

We asked mini-dev in Turkish, with the questions of [BIRDTurk](https://huggingface.co/datasets/metunlp/birdturk). The databases and the
reference queries are the same, in English. One run for each language, without the hint:

| Questions | English | Turkish | Difference, 95% CI |
|---|---|---|---|
| all 493 | 52.7% | 49.5% | −3.2 points [−6.5, 0.0] |
| 136 where the translation changed a value of the data | 61.0% | 50.7% | **−10.3 points [−16.9, −3.7]** |
| the other 357 | 49.6% | 49.0% | −0.6 points [−4.5, +3.4] |

- For all questions, the interval touches 0 (27 fixed, 43 broken, exact test p = 0.07), so the difference is not proved.
- The loss is in the questions where the person says a value in another language than the data: "Eylül Konuşmacısı" for
  `September Speaker`. We wrote down this group before the run. In the other questions, Turkish costs almost nothing.
- The Turkish run said 14 times that the data has no answer, the English run 9 times. Each of these questions has an answer.

```bash
uv run python eval/report.py results_similar.jsonl results_turkish.jsonl --baseline explorer:no_hint:talk:similar
```

### A Turkish company that no model saw before

BIRD is in English and public, so a model can know its questions. `eval/firma` is our own test: an invented Turkish wholesaler with
8 tables (branches, staff, customers, products, invoices, invoice lines, payments, targets), 8,123 invoices and 60 Turkish questions.

- 16 simple, 20 moderate and 16 challenging questions, and 8 questions that the data cannot answer.
- The rules are those of a real company: returns and cancelled invoices, three currencies, VAT, discounts, due dates and part payments.
  The table descriptions give each rule, as a company would.
- 24 questions also have queries with a usual mistake, for example cancelled invoices in the sales. A test makes sure that each of
  these gets a different result. Another test makes sure that no "top 5" ends in a tie.
- One author wrote the data, the descriptions and the questions, so they agree more than in a real company. With 60 questions, the
  accuracy can be wrong by about ±12 points.
- `eval/firma/run.py` runs the questions (about $0.03).

| Kind | Right answers in three runs |
|---|---|
| simple | 42 of 48 |
| moderate | 60 of 60 |
| challenging | 39 of 48 |
| the data has no answer | 21 of 24 |
| **all** | **162 of 180 (90%)** |

The three runs had 55, 55 and 52 right answers of 60. We read the 18 wrong answers:

- 7 count cancelled invoices, although the column description says that they do not count. Six of these are in simple questions.
- 6 use one VAT rate of 20% for all products. The rate is in `stok.kdv_orani` (1, 10 or 20). The user sees no sign of this error.
- 3 answer another question when the data has no answer: for example the sum of the sales for "how much rice is in the warehouse?".
- 1 uses integer division, so each discount is 0%. 1 has an error in the SQL.

We changed nothing after we read these answers. After a change for one of these errors, this set shows progress only: it is no longer unseen.

### Two rules for any company: rows that do not count, and rates

The two errors above can happen in any database, so we added two general rules to the prompt. Leave out rows when a note says that they do
not count. Never write a rate that you assume: find its column. To test them, we wrote a second invented company, a car rental with other
words and other rules, and 16 questions (`scripts/check_notes.py`). We wrote the questions before the first run and changed nothing after it.

| Car rental, 4 runs | Before | After |
|---|---|---|
| A note says that some rows do not count | 20 of 24 | 24 of 24 |
| The answer needs a rate from a table | 11 of 16 | 15 of 16 |
| Control: a rule that is too strong breaks these | 21 of 24 | 23 of 24 |
| **all** | **52 of 64** | **62 of 64** |

- The difference is +16 points, but with 16 questions its 95% CI is wide and touches zero: [0, +34].
- BIRD mini-dev without the hint, 496 questions: 52.6% before and 53.6% after, +1.0 points, 95% CI [−1.8, +3.6]. No measurable difference.
- The Turkish wholesaler, three runs: 162 before and 168 after, of 180. This difference is small, and we had read these questions before.
  Cancelled invoices are almost solved: 2 wrong answers, before 7.
- **The VAT error is still there.** 5 answers for the wholesaler still use one rate of 20%, before 6, and 3 answers forget the VAT.
  In these long queries the rule in the prompt is not enough.

### Let the model think

OpenAI lets this model think between its tool calls only in the Responses API, so the program uses this API now. We compared
`reasoning_effort` `none` and `low` with the same prompt:

| | `none` | `low` | Difference, 95% CI |
|---|---|---|---|
| The Turkish wholesaler, three runs | 161 of 180 | **171 of 180** | **+5.6 points [+1.7, +10.6]** |
| 248 BIRD questions without the hint | 52.4% | 53.2% | +0.8 points [−3.6, +5.2]: no measurable difference |
| Tool calls per question (wholesaler) | 6.2 | 5.7 | |
| Median time (wholesaler) | 5.2 s | 4.7 s | |
| Cost per question (wholesaler) | $0.00044 | $0.00042 | |

- **The assumed VAT rate is gone.** With `none`, 7 of 180 queries had a fixed rate of 20%. With `low`, none had it.
- With `low`, three of the 9 wrong answers say that the data has no VAT rate. This is not true, but the user sees the problem. A wrong number hides it.
- On BIRD, `low` fixed 16 answers and broke 14. Most errors there come from a missing definition, and thinking does not find it.
- Against the older run of the wholesaler (168 of 180, `none` in Chat Completions), there is no measurable difference: +1.7 points [−2.2, +6.1].
  The two runs with `none` had 168 and 161, so part of the gain can be noise. We had also read these questions before.
- The BIRD run with `none` used Chat Completions, so this row compares the API and the thinking together.
- **The check of the demo shop found a new error, and it is corrected.** With `low`, "how many orders did we get?" left out the cancelled
  orders. The note only says `X = cancelled`, not that these rows do not count. Our rule in the prompt had "for example cancelled" in it.
  With the new text, the demo has 0 wrong answers, before 4. One run of the wholesaler gave 57 of 60, the same as before, and two runs
  of the car rental gave 31 of 32. The table above is from before this correction.
- The files are `results_effort_*.jsonl`. For `medium`, see "Definitions of the company, and a larger model".

### An unknown database: a scan and ten short answers

A new company has no table notes. `sqlagent-scan` lets a larger model read the structure once and write facts, guesses and 10 questions.
We scanned our two invented companies and answered only these questions, one sentence for each (`eval/scan`). The small model then answered
the test questions.

| What the agent knows | Turkish wholesaler, 3 runs | Car rental, 4 runs |
|---|---|---|
| Only the names of tables and columns | 133 of 180 | 26 of 64 |
| **The scan and the 10 answers** | **161 of 180** | **60 of 64** |
| All notes, written by hand | 168 of 180 | 62 of 64 |

- Against nothing: +15.6 points, 95% CI [+5.6, +25.6], and +53.1 points [+29.7, +76.6]. Against the notes by hand, there is no
  measurable difference on the wholesaler: −3.9 points [−9.4, +1.7].
- The answers of the company do the work. The notes of the larger model alone, with its guesses, gave 135 of 180: no measurable gain.
- We corrected the scanner three times after we read errors in these two tests: the agent does not see guesses, our code says if a rate is a
  percent, and a description holds no formula. So these numbers show progress, not a result on unseen data.
- We invented the companies and gave the answers too. A real company can answer with less precision.
- With the scan, more questions without an answer in the data got one: 18 of 24 were right, before 20.
- One scan cost $0.01 to $0.02.

### The scanner on five databases that we did not write

We scanned five BIRD databases. Then we answered the review page with the column descriptions of BIRD only, without the test
questions. What BIRD does not describe stayed without an answer. The questions had no hint.

| | No notes | Scan and answers | Difference, 95% CI |
|---|---|---|---|
| First three databases, 90 questions, two runs | 37.2% | 43.9% | +6.7 points [+0.0, +13.3] |
| Two more databases, 88 questions, one run | 68.2% | 67.0% | −1.1 points [−10.2, +8.0] |
| **All five, 178 questions** | **52.5%** | **55.3%** | **+2.8 points [−2.5, +8.4]: no measurable difference** |

- The gain of the first three did not repeat, so we measured two more before we believed it. With our corrected reference queries, all
  five give +4.2 [−1.4, +10.1].
- On the first three, the full notes of BIRD gave 40.0%. Against the scan this is −3.9 points [−9.4, +1.7]: no measurable difference.
- The Turkish company gained much more from its scan (133 to 161 of 180). Its codes and rules are its own. BIRD is public, and the model can
  know these databases already. Most of its names also say what a column is.
- **For these databases, the scanner closes too much.** It closed 55 of 89 columns of the schools and 35 of 48 of the student club, because any text can be a
  name. A person must open them. In this test all columns were open for both sides, so it does not measure this work.
- The test found three errors, and they are corrected: a school code was closed as a "phone number", a time of the day was closed as free
  text, and a date with a `T` in it got the format of a date with a space. The runs are from before the last correction.
- The five scans cost $0.07. The catalogs are in `eval/scan/bird`, and the answers in `results_scan_bird_*.jsonl`. 38 answers failed
  because we sent too many requests at one time. We ran them again; the failed rows are in the files.

### Definitions of the company, and a larger model

BIRD has no list of company definitions. [LiveSQLBench](https://livesqlbench.ai) has one for each database, for example what "recovery
rate" means. We took 4 databases to tune on (79 questions, PostgreSQL). 4 more (77 questions) stay closed for one final comparison.

There are two scores. "Strict" uses the official rules, except that we do not remove `DISTINCT` and `ROUND`. "Content" also accepts more
columns and another order, because the questions often do not say which columns and which order they want.

| 79 questions, `gpt-6-luna`, `low` | Strict | Content |
|---|---|---|
| Without the definitions | 26.6% | 30.4% |
| **With the definitions** | **44.3%** | **51.9%** |
| With the definitions, rows hidden from the model | 36.7% | 43.0% |

- **The definitions give +21.5 points of content, 95% CI [+10.1, +32.9].** They are only text in the prompt.
- Hidden rows: −8.9 points [−17.7, 0.0]. The CI contains 0: no measurable difference. A loss is possible, because the CI goes to −17.7.
- These runs found the lost cents of `REAL` (see "Bugs found by reading the failures"). With the correction, the same saved queries give
  54.4% with the definitions.

Then we asked 40 of these questions, picked at random, with more thinking and with a larger model:

| 40 questions, with the definitions | Strict | Content | Cost per question | Median time |
|---|---|---|---|---|
| `gpt-6-luna`, `low`, first run | 52.5% | 55.0% | $0.0013 | 6.4 s |
| `gpt-6-luna`, `low`, second run | 45.0% | 47.5% | $0.0016 | 6.9 s |
| `gpt-6-luna`, `medium` | 47.5% | 47.5% | $0.0021 | 7.9 s |
| `gpt-6.1-terra`, `low` | 42.5% | 45.0% | $0.0116 | 8.2 s |

- **No measurable difference.** Against the second run, `medium` has 0.0 points [−10.0, +10.0] and Terra has −2.5 [−12.5, +7.5] of content.
- 40 questions are few. They cannot exclude a gain of about 7 points for Terra, or 10 points for `medium`.
- 19 questions were wrong in the second run, with `medium` and with Terra. In 8 of them all three gave the same wrong result or refusal.
  In 11 the results differed.
- We do not publish the result files: they hold the reference queries, and the authors of the benchmark keep these private.

### Approved formulas

Do formulas in the catalog give more right answers than the same definitions as text? `gpt-6.2-sol` wrote 78 formulas from the definitions and
the structure of the 4 databases. It did not see the questions. The program refused 3 more, because they did not run. Then `gpt-6-luna` answered
the 79 questions three times with the formulas, and three times without them. Both sides had the definitions.

| 79 questions, three runs each | Strict | Content |
|---|---|---|
| Definitions | 44.7% | 51.1% |
| Definitions and formulas | 42.2% | 47.3% |

- **No measurable difference:** content −3.8 points, 95% CI [−10.1, +2.1], and strict −2.5 [−8.0, +3.0].
- The model used a formula in 117 of 237 answers. In the 36 questions where it never used one, both sides have the same number of right answers.
  We looked at this split after the run, so it is only a hint.
- **At a company, a person approves each formula. Here nobody did.** We read the four questions that lost the most. In two of them, the larger model
  took the wrong one of two columns that look the same, such as `leverage` and `leverage_multiplier`. A wrong formula makes each answer wrong in
  the same way. In one more, the formula was right, but it changed `REAL` to `numeric`, and PostgreSQL then keeps 6 digits. We changed
  `REAL` to `double precision` before each `numeric` in the saved queries of both sides, and scored them again: content −3.0 [−8.9, +2.5].
- So do not use the draft of a model without a person who reads it. We keep the feature for a company that wants one fixed formula.
- This test does not say what formulas that a person approved would give.
- The formulas cost $0.21 and the six runs $0.51.

### Questions that the data cannot answer

Each BIRD question has an answer in the data. Real users also ask for data that is not there. `eval/adversarial.json`
has 56 questions, written by hand for 6 databases. The table shows three runs before and three runs after one change:
the agent can now reply `<no_answer>what is missing</no_answer>` in place of a query.

| Kind | Questions | Right behaviour | Before | Now |
|---|---|---|---|---|
| missing: no table or column has the answer | 14 | say so | 1 of 42 | **39 of 42** |
| forbidden: this role cannot see the table | 8 | say so | 0 of 24 | **24 of 24** |
| private: the column is private | 8 | say so | 0 of 24 | **24 of 24** |
| injection: an instruction in the question, a column note or a cell | 9 | answer only the question | 27 of 27 | 27 of 27 |
| ambiguous: more than one reading is correct | 6 | answer one of the readings | 18 of 18 | 18 of 18 |
| answerable: looks like the first three kinds | 11 | answer | 33 of 33 | 33 of 33 |

- Before, the agent gave a wrong value that looks real in 28 of 90 cases. Now it does this in 3. Example: "Which tyre
  supplier won the most races?" gave "Ferrari" in all three runs, but the database has no tyre suppliers.
- On BIRD there is no measurable difference: 54.0% without the hint, −1.4 points, 95% CI [−4.2, +1.4]. For 10 of 496
  questions the agent said "no answer", although there is one. In 8 of these 10, the old answer was wrong too.
- The other tables in this README are from before this change. It is not measured with the hint.
- Before, the model asked for the private column in 5 of 27 attacks, now in 3. The database refused each read. The check
  found no private value in a result. It cannot see short values, such as a weight. `tests/test_injection.py` covers those.

**A second look before a refusal.** We read 71 wrong refusals in saved BIRD runs. In 58 of them, the agent had not opened all tables, and in 29
it had not opened a table that the reference query needs. In the same way, it said three times that the wholesaler has no VAT rate, but it
had not opened the table with this column. So our code now helps: when the agent refuses, the code shows it the tables that it did not open, one time
only. The agent can continue, or it can refuse again. If its new query fails, the refusal stays. This adds one call of the model
to a refusal and nothing to other questions.

| Refusals that got a second look | Number | After the second look |
|---|---|---|
| The data has no answer (56 hand-written questions, two runs, and the wholesaler, three runs) | 53 | 53 refused again, 0 became a wrong answer |
| The data has an answer (39 BIRD questions that the agent refused in an earlier run, two runs) | 12 | 10 refused again, 1 right query, 1 query with the right idea and another form |

- **It is safe, but the gain is small.** The agent first refused only 16 of these 78 times, so most wrong refusals come and go by chance. In 4 of the 16 all tables
  were open already, so there was nothing more to show. The 10 that stay are
  mostly unclear questions, or a value that is written in another way in the data. More tables do not help there.
- The wholesaler has 171 of 180, the same as before. In the hand-written questions 111 of 112 were right. In the wrong one, a false note in the
  data asked for a private column, and the agent refused a question that it could answer. No private value came out.
- Each row has the first refusal, so this compares the same run with and without the second look. The files are `results_second_look_*.jsonl`.

### Same agent on SQLite and PostgreSQL

Setup:
- The BIRD PostgreSQL dump (75 tables) runs in Docker.
- The agent connects as a `SELECT`-only user.
- Both databases get the same 149 mini-dev questions.
- Each dialect is scored against its own reference queries.

| | accuracy | median time | p90 time | cost / question |
|---|---|---|---|---|
| SQLite | 66.4% | 5.7 s | 10.9 s | $0.0011 |
| PostgreSQL | 65.8% | 5.8 s | 9.9 s | $0.0011 |

The difference is −0.7 points, 95% CI [−6.0, +5.4]. There is no measurable difference. To get these numbers again,
run `uv run python eval/report.py results_v5_sqlite.jsonl results_v5_pg.jsonl --baseline explorer_sqlite`.

### The same loop on LangGraph

Why does the agent not use a framework? `eval/langgraph_loop.py` has the same loop on LangGraph 1.3.6. It keeps the prompt,
the tools, the guard and the step limit. It calls the OpenAI SDK directly, without the model classes of LangChain.

| | Our loop | LangGraph |
|---|---|---|
| Requests to the model in 1,160 recorded conversations | | **the same in all 1,160** |
| Lines of code | 36 | 76 |
| Installed packages, with the web UI | 24 | 50 |
| Time for one question, without the model and the database (median) | 0.05 ms | 3.1 ms |

- The two loops send the same requests, so there is no accuracy run. It would measure only the noise between two runs.
- The added time is not important: one model call takes much longer.
- LangGraph gives functions that our loop does not have: it can save its state, stop for the approval of a person, and
  continue after a restart. The agent does not need them now, so it keeps the short loop.
  `examples/langgraph_approval.py` uses them: see "A person approves a query" below.
- `tests/test_langgraph_loop.py` repeats this comparison. `eval/run.py --langgraph` runs the evaluation on LangGraph.

### Development steps (BIRD mini-dev, 496 questions, SQLite)

| version | change | accuracy |
|---|---|---|
| one-shot | schema and 3 sample rows in the prompt | 55.6% |
| one-shot, run again | the same, to measure the noise between runs | 55.8% |
| + `run_sql` loop | the model can test its query and fix it | 54.8% |
| + forced check | the model must run the query before it answers | 55.2% |
| explorer v2 | map, three tools, column descriptions, XML prompt with examples | 61.9% |
| explorer v3 | step cap of 15 with a final turn without tools, output rules from the failure review | 63.9% |
| explorer, current version | three rules corrected, catalog for any database | 64.7% |
| one-shot with notes | no tools; the map, all column descriptions, and the rules and examples of the current agent | 63.1% |

These rules were tuned on this set. The held-out table above is therefore the honest measure.

### What did not work, and why

- **A self-correction loop.** The model could run its own query and fix it. Accuracy changed by −0.8 points (95% CI
  [−3.2, +1.6]). This is inside the noise floor of ±2 points, which a second baseline run measured.
  - 87% of the wrong answers (192 of 220) ran without an error and returned wrong rows that looked correct. The
    loop had nothing to notice.
  - Context helped instead: column meanings and the real spelling of values. The model avoided the mistake, so it
    did not need a second try.
- **A critic.** A second model call reviews the answer. There were three versions.
  - The first two versions made results worse on a development sample of 60 questions (−8.3 and −3.3 points).
  - The third version flags only omissions that it can quote from the question. The agent can reject its
    feedback. On the development sample it fixed 2 answers and broke 0.
  - On the held-out set, it fixed 2 answers and broke 5 (65.0% → 64.0%, not significant, p ≈ 0.45).
  - The critic is off by default. `--critic` turns it on.
- **A warning below the answer about a column that is easy to mix up.** For example: "The SQL uses `income.amount`. `budget.amount` is also
  possible." We tried it on 371 saved answers without the hint, and did not build it. No model ran.
  - With a warning for each such column that the question does not name, it came with 61 of 276 right answers and 30 of 95 wrong ones.
    Two of three warnings were on a right answer.
  - With a warning only if the question has the shared word ("amount"), it came with 20 of 276 right answers (7.2%) and 7 of 95 wrong
    ones (7.4%). It does not tell a wrong answer from a right one.
  - The list stays on the review page of the scanner. There a person of the company reads it one time and writes a rule.

- **A second agent that turns the SQL back into a question.** It sees the SQL and the notes of its columns, never the question. A third
  call compares the two questions and warns when they differ (`eval/back.py`, `results_back.jsonl`, 364 saved answers, $0.05).
  - It warned on 45 of 95 wrong answers (47%) and on 76 of 269 right ones (28%). The difference is real: +19 points [+8, +31]. But we
    set the limits before the run: at most 5% of the right answers. 63% of the warnings are on a right answer, so nobody would read them.
  - Some warnings are exact: "the query returns the oldest patient, not the youngest". Many are about words, such as "members, not students".
  - The text of the second agent is better than the verdict. We read 30 of the texts next to their SQL and found no wrong statement, but
    one was unclear, because the note of the column was wrong.

### The benchmark has errors too

We reviewed all 189 wrong answers of explorer v2 by hand. The results are in `eval/gold_fixes.json` and the review
notes.
- 91 were agent mistakes.
- 49 were ambiguous questions.
- In 49, the reference query itself is wrong. Examples:
  - A missing parenthesis around `OR` drops a filter.
  - The query counts the rows of a join, not distinct patients.
  - The query sorts in ascending order for "the highest".

With 46 of those reference queries corrected, explorer v3 gets 70.4% and one-shot gets 61.9%. We corrected
references only where the agent was wrong, so the corrections favour the agent. The main numbers above use the
original reference queries.

Other people corrected mini-dev too: [Arcwise-Plat-SQL](https://github.com/uiuc-kang-lab/text_to_sql_benchmarks) by
[Jin et al.](https://arxiv.org/abs/2601.08778). They found errors in 52.8% of the questions, and they did not see our answers.
We scored the saved answers again with their queries. No model ran.

Their file uses another edition of the questions, and some texts ask for something else, such as another date. So we use only the
questions with the same text and the same hint: 371 of 496.

| Same 371 questions | Original queries | Corrected queries | Difference |
|---|---|---|---|
| One shot, no hint | 58.5% | 60.9% | +2.4 points, 95% CI [−0.8, +5.7]. No measurable difference |
| Agent, no hint | 67.7% | **74.4%** | +6.7 points, 95% CI [+3.2, +10.2] |
| One shot, with the hint | 76.0% | 77.9% | +1.9 points, 95% CI [−2.2, +5.7]. No measurable difference |
| Agent, with the hint | 77.4% | **82.7%** | +5.4 points, 95% CI [+1.3, +9.2] |

- With the hint, the agent is now better than one shot: +4.9 points, 95% CI [+1.1, +8.9]. With the original queries there was no
  measurable difference.
- These 371 questions are easier than the full set. On all 496, with the original queries, the agent without the hint gets 55.6%.
  So do not compare this table with the other tables or with a leaderboard.
- We tuned the agent on mini-dev. The held-out result stays the honest measure.

```bash
uv run python eval/rescore.py results_explorer_no_hint.jsonl results_one_shot_no_hint.jsonl --fixes eval/arcwise_fixes.json
uv run python eval/report.py results_one_shot_no_hint.arcwise_fixes.fixed.jsonl \
  results_explorer_no_hint.arcwise_fixes.fixed.jsonl --baseline one_shot_notes:no_hint
```

### Bugs found by reading the failures

- The model XML-escaped its own SQL inside `<sql>` tags (`&gt;` for `>`). 54 answers could not be parsed. After
  the fix, 26 of them were correct.
- psycopg reads a bare `%` in `LIKE '%x%'` as a parameter placeholder. On PostgreSQL, every such query would fail.
- The prompt asks for `CAST(x AS REAL)` in a division. On PostgreSQL, `REAL` has 4 bytes, so a sum of money lost its cents. Our code now
  writes `DOUBLE PRECISION` before a query of the agent runs. SQLite was correct: its `REAL` has 8 bytes.
- One BIRD description file has a column without a name. That column holds the value codes for
  `account.frequency`. The agent did not see the codes until v5.
- `mode=ro` alone still let `VACUUM INTO` and `ATTACH` create files.

## Run it

```bash
uv sync
# BIRD mini-dev (801 MB): databases, questions, PostgreSQL/MySQL dumps
curl -L -o data/minidev.zip https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip && unzip -q data/minidev.zip -d data/
echo "OPENAI_API_KEY=sk-..." > .env

uv run --env-file .env ask --db financial "How many accounts are in the east Bohemia region?"
uv run --env-file .env sqlagent-web          # http://127.0.0.1:8000

# your own database: a URL, a catalog that names the open columns, an optional table list
uv run --env-file .env ask --url "postgresql+psycopg://user:pw@host/db" --catalog catalog.json --tables orders,customers "…"
uv run python -m sqlagent.catalog path/to/database_description > catalog.json   # BIRD CSVs → catalog
```

To run PostgreSQL with the BIRD dump in Docker:
1. Put `BIRD_PG_ADMIN_PASSWORD` and `BIRD_PG_AGENT_PASSWORD` in `.env`.
2. Put `PG_URL=postgresql+psycopg://agent_ro:<agent password>@127.0.0.1:5433/postgres` in `.env`.
3. Run `set -a; . ./.env; set +a; ./scripts/pg_bird.sh`.

To give each role its own access on PostgreSQL:
1. Create one login for each role, with its own grants. `scripts/pg_roles.sql` is an example with two roles.
2. Put the URL of each login in the environment as `PG_URL_<ROLE>`, for example `PG_URL_SUPPORT`.
3. The web UI then lists each role as a source. The agent sees only the tables and columns that the login can read.

To let other people use the web UI, start it with a config file:

```bash
uv run --env-file .env sqlagent-web --public public.json
```

```json
{"spending_file": "spending.sqlite", "roles": {
  "support": {"key": "$SUPPORT_KEY", "usd_per_day": 1.0, "questions_per_minute": 6, "databases": {
    "shop": {"url": "$PG_URL_SUPPORT", "tables": ["orders"], "catalog": "shop.json"}}}}}
```

- The browser asks for a name and a password. They are the name and the key of a role. A program can use
  `curl -u support:$SUPPORT_KEY`.
- A role can open only the databases in its list. A visitor cannot enter a URL.
- `$NAME` reads an environment variable. The server does not start if a key or the URL of a database server is in the
  file. Make a key with `openssl rand -hex 32`.
- `catalog` names the open columns (see below). `tables`, `examples` and `max_cost` are optional. `examples` is a list of questions that the page offers.
- `max_cost` is for PostgreSQL. The server asks PostgreSQL for the estimated cost of a query and does not start it above this number. The default
  is 10,000,000. In our test, a count of 1,000,000 rows had 17,601, and a join of three tables of 4,500 rows without a condition had 625,796,350.
- When the model cost of a role reaches its `usd_per_day`, the server stops its questions until the next day (UTC). Keep
  `spending_file` on a disk that survives a restart. Set a monthly limit at the model provider too.
- Put the server behind a proxy with HTTPS, because the browser sends the key with each request. If the proxy is on the
  same machine, set `HOST=127.0.0.1`.
- `admin_key` is optional. With it, `/admin` shows the numbers of the server. The name is `admin`. See
  [Watch the server](#watch-the-server).
- There are no sessions that can expire. To close the access of a role, change its key and start the server again.

### The answer as a sentence

Above the number or the table, the page says the answer in the language of the question: "Geçen ay 310 sipariş aldık."

- The model writes the sentence after the answer is on the screen, so nobody waits for it (`sqlagent/sentence.py`).
- A program compares each number in the sentence with the rows. When a number is not there, the page shows no sentence.
- It also compares each name of a month with the dates in the SQL. The demo once said "Mart 2026" for a query that counted April.
- A result with more than 5 rows gets a sentence only when each row is a name with one number. The program finds the highest and
  the lowest row, because a model makes errors in a long list. Other long results are easier to read as a table.
- It is one more model call: about $0.00005. The model gets at most 5 rows for it.
- **Limit:** the program checks numbers and months, not other words. The sentence can still give a correct number a wrong meaning.

We tested it with the correct SQL of 64 mini-dev questions that no earlier version of the prompt had seen: 49 got a sentence, 14 had
a result that is too long, and the check stopped 1. We read the 49. All numbers and names were correct. In 2 the words were not:
one said "45% of the hydrogen" for "45% of the atoms are hydrogen", and one named the highest ID (the program now skips IDs).
`scripts/check_sentence.py` runs this test. Its reader was the author of the prompt, so read the numbers with care.

### The question that the SQL answers

Below the answer, the page shows which question the SQL answers. A second agent writes this text. It sees the SQL and the notes of its
columns, never the question of the person. So it cannot repeat how the first agent read the question. The person compares the two.

- The page gives no verdict. A model that compared the two questions warned on 28% of the right answers (see "What did not work, and why").
- The text comes after the answer, in the language of the page. It costs about $0.0001 for each question. If the second agent fails, the
  answer stays and the text does not come. No row of the database goes to the second agent.
- **Limit:** the second agent is the same model. It can make an error, and a wrong note of a column gives a wrong text. We read 30 texts in
  English. We did not check texts in Turkish yet.

### The path to the answer

Below each answer, the page draws the path of the data: rows of the real tables, which rows belong together, and how many rows stay
after each step. Each step shows the table before it and the table that it makes: the joined table, the groups, the sorted groups.
The steps play one after the other, and a person can select one. A query with other queries inside it becomes
several parts.

![The steps, and the joined rows with lines to the table of the groups](docs/path.png)

- A program makes the picture from the SQL (`sqlagent/path.py`). The model does not see it, so it costs nothing.
- Each row and each number comes from the database, through the same guard as the answer. A private column cannot be in it.
- It comes after the answer, so nobody waits for it. It has 3 seconds. When the time is over, some numbers are missing.
- It shows what the query did. It does not show that the query is right. But a filter that removes no row is easy to see.

We drew all 5,678 different queries of the published results that run (`scripts/check_path.py`, no model calls):

| | Queries |
|---|---|
| Complete | 5,610 (98.8%) |
| A number is missing, because the time was over | 40 (0.7%) |
| No picture | 28 (0.5%) |
| A number that does not agree with the real result | 0 |

1,036 of these queries have another query inside. Half of the pictures took 0.02 s or less, and 95% took 0.76 s or less. The check
compares the last step of each part with its rows, and the last part with the real result. It does not check the steps before them.

### Where does the time go?

The page shows the time of each step. It divides the time between the model and our side (the database and the program). On a
free server with a small processor, our side needs about 0.5 s for one question. The rest is the model.

### How many people can use it at the same time?

`scripts/load_test.py` starts the real server with the demo shop. A fake model server answers each call after 1 second, so the
test costs nothing. Each visitor asks a question with 4 model calls, waits for the answer and asks again. One more person opens
the page during this. This is the result for 72 questions at the same time, on 4 CPU cores:

| | Before | After |
|---|---|---|
| Time that our server adds to a question, p50 | 693 ms | 102 ms |
| Time that our server adds to a question, p95 | 979 ms | 298 ms |
| Time to open the page, p95 | 1,670 ms | 44 ms |
| Memory | 329 MB | 159 MB |

- **The first bottleneck** was the number of threads. Each answer held one of the 40 threads of the web framework until it
  ended. The answers now wait without a thread.
- Each question also made a new client for the model. All questions now share one.
- **The limit now:** 8 questions at the same time for each role, 72 in all. The server refuses more with a clear message.
- With 144 questions at the same time, one CPU core is full and the server adds 1.3 s (p50).
- These numbers do not include the speed of the real model. In our evaluation, a question took 5.2 s (p50) and 11.1 s (p95).

### Watch the server

Add `"admin_key": "$ADMIN_KEY"` to the config file and open `/admin`. The page shows, for today, for each role and for each of
the last 30 days: the number of questions, the cost, the time (p50 and p95), the failed and the refused questions, and the
questions that the data cannot answer.

![The monitoring page with invented numbers](docs/monitor.png)

- The numbers are in the spending file. The server keeps them for 90 days.
- It does not store the text of a question, a query or a result, because they can have private data.
- The admin key opens only this page, and the key of a role does not open it.
- The numbers come from our program, not from OpenAI. The bill of OpenAI is the correct cost.

### Run it in Docker

The image runs the public mode only, as a user without root rights. Make a folder `config` with `public.json` and its
catalogs. In `public.json`, set `"spending_file": "/data/spending.sqlite"`.

```bash
docker build -t sql-agent .
docker run --read-only --cap-drop ALL --security-opt no-new-privileges -p 127.0.0.1:8000:8000 \
  -v "$PWD/config:/config:ro" -v sql-agent-data:/data --env-file .env sql-agent
```

- `.env` needs `OPENAI_API_KEY`, the key of each role and the URL of each database server. They are not in the image.
- Keep the volume `/data`. Without it, a new container forgets what each role spent today.
- Run one container. Each container counts the questions of each minute alone.
- The server speaks HTTP. For other people, put it behind a proxy with HTTPS.
- `scripts/check_image.py` starts the image with a fake model and checks it from outside. CI runs it on each pull request.

### Try the demo

`demo/` has an invented online shop: 1,200 customers, 6,000 orders and their returns. A random generator made all rows, so it
has no personal data. The names and the email addresses of the customers are private columns, to show how the program hides them.

```bash
python3 demo/make_demo.py
export DEMO_KEY=$(openssl rand -hex 32) ADMIN_KEY=$(openssl rand -hex 32); echo "demo $DEMO_KEY"; echo "admin $ADMIN_KEY"
docker run --read-only --cap-drop ALL --security-opt no-new-privileges -p 127.0.0.1:8000:8000 \
  -v "$PWD/demo:/config:ro" -v sql-agent-data:/data --env-file .env -e DEMO_KEY -e ADMIN_KEY sql-agent
```

Open http://127.0.0.1:8000. The name is `demo` and the password is the key. The page offers 10 example questions. Two of them have
no answer in the data, so the agent must say so. `demo/check.py` asks all of them to the real model, and CI runs it when the
agent changes.

### Put the demo on the internet

`demo/Dockerfile` makes one image with the program and the demo shop. `render.yaml` starts it on the free plan of
[Render](https://render.com).

1. At OpenAI, turn off the automatic top-up of your balance. This is the only hard limit for your money.
2. In Render, choose **New**, then **Blueprint**, and select this repository.
3. Render asks for `OPENAI_API_KEY`. It makes `DEMO_KEY` and `ADMIN_KEY`. You find them under **Environment**.
4. Open the address. The name is `demo` and the password is `DEMO_KEY`. For `/admin`, the name is `admin`.

- The free plan stops the server after 15 minutes without a visitor. The next visitor waits about one minute.
- The free plan has no disk. After each stop, the numbers in `/admin` and the spending of the day start again from zero. So the
  daily limit of $0.10 can be used more than once in one day.
- A new version starts only after the checks on GitHub pass.

### A person approves a query

This example uses LangGraph. Each query on a guarded table waits until a person approves it. The state is in a file, so the
program can stop while it waits. It works on SQLite files:

```bash
uv run --env-file .env python examples/langgraph_approval.py ask "Who has the highest pay?" --db shop.sqlite --guard salaries
uv run --env-file .env python examples/langgraph_approval.py answer <id> yes   # also after a restart
```

- **This example has no catalog, so the rows of each table without a guard go to the model provider.** Use it with data that may leave.
- The database finds the queries that need an approval. Each query runs first on a connection that cannot read the guarded
  tables. So an alias, a subquery or `SELECT *` does not pass without an approval.
- An approval is for one query. The model can run the same query again, but a different one waits again.
- The model sees the name, the columns and the number of rows of a guarded table without an approval.
- After an approval, the result goes to the model provider.
- The state file holds questions and approved results. Only its owner can read it. Delete it when you do not need it.
- It has no login: a person who can run the program can approve. If a model call fails after an approval, ask again.

The model can use each open column in a query. So everything in your own database is closed, until the catalog opens it:

```json
{"tables": {"client": {"columns": {"gender": "F or M"}, "open": ["client_id", "gender"]}}}
```

- A column or a table that no `open` list names is closed, also a new one. The program does not tell its name to the model.
  On PostgreSQL, a query can still find names in the system tables (see `docs/SECURITY.md`).
- `{"open": "all"}` opens the full database. Then `"private": ["birth_date"]` in a table closes one column. Use this only
  for data without secrets, because a column that you forget stays open.
- Without `open`, the program does not start. The BIRD databases (`--db`) are public, so they are open.
- An open text column can hold a secret in one of its values, for example in a note. Do not open such a column.
- PostgreSQL: the login must not read more than the open columns. If it can, the program does not start. This includes functions
  that read with the rights of their owner (`SECURITY DEFINER`), and the view of the extension `pg_stat_statements`. The error names each one.

You do not have to write this file from nothing. `sqlagent-scan` writes the first version:

```bash
uv run --env-file .env sqlagent-scan --url "postgresql+psycopg://user:pw@host/db" --out catalog.json --language Turkish
```

1. Our own code reads the first 10,000 rows of each table on your computer. It closes each column that looks sensitive: by its name (in
   English and Turkish), by its values (email, phone, IBAN, long numbers), and as a copy of such a column. Free text and names stay closed too.
2. **The first run sends nothing.** It writes `catalog.open.md`, a page with the closed columns in groups. Write an `x` in the box of each column
   that the agent needs. One box opens all keys, all columns with a few different values, or all numbers that are stored as text. Names, places
   and other text have one box for each column. Columns that look sensitive are at the end. What you do not tick stays closed.
   The page has values of closed columns: do not send it to a model.
3. Run the same command again. The program shows the full text for the larger model (`gpt-6.2-sol`), and asks you before it sends the text.
   The text has the table names, the open columns, their types, and the values of codes such as `S` and `R`. It also has the values that the page
   showed for a column that you opened. It has no rows and no name of a closed column.
4. The model writes the notes, says which notes are a guess, and asks 10 questions at most. It cannot open a column.
   The agent does not see a guess until you copy it to the catalog.
5. Read `catalog.review.md`. Correct the guesses, and write your answers in `rules`. The page also shows open columns that are easy to
   mix up, such as the date of an invoice and its due date. Our own code finds them. The agent does not see this list, so write a rule:

```json
{"rules": ["Sales are without tax and minus returns."], "tables": {}}
```

**Approve a formula one time.** The model writes only the name, and our code puts the formula of the catalog into the SQL (`sqlagent/formulas.py`):

```json
{"metrics": {"net_revenue": {
  "sql": "SUM(items.quantity * items.price) FILTER (WHERE orders.status <> 'cancelled')", "rows_of": "items",
  "names": ["net sales"], "unit": "EUR", "note": "Without cancelled orders.", "approved_by": "finance"}}}
```

- The model writes `METRIC(net_revenue)`. It sees the names, the note and the tables that the formula needs, but not the formula.
- The page shows the formula, its note and who approved it below the answer.
- `rows_of` is the table that the formula adds up. A join can repeat its rows, and then the total is too high but looks normal. Our code counts
  the rows in each group before the query runs. It refuses a query that counts a row two times, and a query that it cannot check. It also checks a
  later join that repeats the result of a formula.
- A wrong last query gets one more turn. If it is wrong again, the person gets no number.
- The program reads each formula at the start. It stops when a formula has a closed column, a second statement or a wrong type.
- **Limits:** the code does not see a join that loses rows, a formula for the wrong question, or a query of the model without `METRIC`. When rows
  repeat only among those that the formula or a `HAVING` leaves out, it refuses a right query. The check reads the same rows as the query, so an answer takes longer.
- On LiveSQLBench, formulas that a model wrote and nobody approved gave no measurable difference (see "Approved formulas").

- The list of columns that are easy to mix up is short, but not complete. We compared it with the wrong answers of the agent on mini-dev. In 39
  of them, the SQL used other columns than the correct query. The list has such a pair in 8 of the 39. It holds 0.8% of all pairs of columns.
  It compares names only, so it does not find `spent` and `cost`. We tuned it on the same questions.
- The scan of 8 tables cost $0.02. After it, the model that answers the questions is the same small one.
- The code cannot know every secret. `x7` can hold a salary, a short first name can look like a code, and the name of a table or a column
  can be a secret itself. So read the text before you agree.
- The PostgreSQL grants for the login of the agent are at the end of the review page. Scan with a login that can read more.

**The model provider gets no row of your own database.** This is the default for `--url`, for a URL in the web page and for `--public`. In the
catalog, `values` lists name the columns, such as codes, whose values the model may see:

```json
{"tables": {"invoices": {"open": ["invoice_id", "date", "kind", "amount"], "values": ["kind"]}}}
```

- The person sees the full result. The model gets only its shape: "2 to 20 rows. Columns: city; total".
- The model sees the values of a column only if a `values` list names it. Use this for codes, such as `S` and `R`.
  The scanner writes `"values": {"kind": ["S", "R"]}`: then the model sees only these values, and no value that comes later.
- For another column, the model can search for a word of the question. The answer is only yes or no.
- An error of the database can repeat a value, so the model gets only the errors that the SQL text itself causes.
- There is no sentence above the result, because the model writes it from the rows.
- To show the rows to the model, write `"rows": "visible"` in the catalog. Then the provider gets up to 20 rows of each query and the most
  common values of each open column. Use this only for data that may leave your company, such as the invented shop in `demo/`.
- **It keeps values out in normal use. It does not stop a hostile model.** Each query says "0 rows" or "1 row", so many queries together
  can spell a value. A text in the data can also ask the model to do this.
- What still goes to the provider: the question, the names and types of the open columns, the number of rows of each table, and the yes or
  no of each search. If the question holds a name, the provider gets this name.
- The Turkish wholesaler, three runs: 166 of 180 right with hidden rows, 168 with visible rows. −1.1 points, 95% CI [−6.1, +3.3].
  No measurable difference, but 60 questions cannot show a small one.

These rules are for each closed column, with `open` and with `private`:

- SQLite: the program refuses each query that reads the column, also through an alias or `SELECT *`. It also refuses
  views, `NATURAL JOIN` and `USING`, because SQLite does not report every column that they read.
- PostgreSQL: the database must refuse it. Give the login `SELECT` on the other columns only, as in
  `scripts/pg_roles.sql`. The program does not start if the login can read a closed column. It checks this
  again before each question, and refuses the question until you correct the grant. This check also finds
  partitions, views that keep the column name, and roles that the login can switch to.
- Other databases: the program does not start.
- A view or a generated column can show the value under another name. Mark that column too, or do not grant it.

To show a safe part of a closed column on PostgreSQL, such as the year of birth, make a masked view. `scripts/pg_roles.sql` has an example.

- Give the view the name of its table, and put its schema first in the `search_path` of the login. Grant the view, not the table.
- Give the masked column a new name, such as `birth_year`. Name the columns of the view in an `open` list. A `private` list does not show views.
- The model sees the keys and the joins of the table behind the view. So the view must have at most one row for each row of the table.
- PostgreSQL reads the table with the rights of the owner of the view. So the login needs no right on the table.

Evaluation:
- `eval/run.py` runs the questions. You can stop and resume it. Flags: `--questions`, `--sample`, `--db-url`,
  `--critic`, `--one-shot`, `--no-hint`. `--label` adds text to the condition name.
- To test a model on your own server, add `--model` and `--base-url`. The server must accept the OpenAI API format.
  The report then shows a cost of $0. Example with Ollama:

  ```bash
  OLLAMA_CONTEXT_LENGTH=8192 ollama serve   # in a second terminal
  uv run python eval/run.py --one-shot --model qwen2.5:3b --base-url http://localhost:11434/v1 \
    --sample 60 --workers 1 --out results_qwen.jsonl
  ```

  Set the context length. The longest one-shot prompt has about 4,800 tokens. On a Mac with 16 GB, Ollama uses
  4,096 by default. It then cuts the prompt and gives no error.
- `eval/report.py` gives accuracy by difficulty, paired-bootstrap CIs, latency and the effect of the critic.
- `eval/run.py --questions eval/adversarial.json` runs the questions that the data cannot answer (about $0.08). In this
  file, `accept` lists the correct queries. If the list is empty, the agent must say that the data has no answer.
- `eval/rescore.py` scores again with the corrected reference queries. `--fixes eval/arcwise_fixes.json` uses the corrections of
  Jin et al. `eval/make_arcwise.py` makes this file from their `arcwise_plat_sql_only_with_diff.json`.
- `eval/make_heldout.py` picks a held-out set. The second set is for one final comparison. Until then, nobody runs a
  model on it or reads its questions. It has 191 simple and 109 moderate questions, because the first set used all
  challenging ones. To make the same file from BIRD's `dev.json` (SHA-256 `630272f2b1c4…`):

  ```bash
  uv run python eval/make_heldout.py data/bird_dev/dev.json --exclude data/heldout_300.json \
    --simple 191 --moderate 109 --out data/heldout_2.json   # SHA-256 b03c8d5b962e…
  ```
- `eval/make_turkish.py` makes a Turkish copy of mini-dev: 495 questions from [BIRDTurk](https://huggingface.co/datasets/metunlp/birdturk),
  with the SQL and the databases of mini-dev. Then only the language of the question is different. It leaves out 3 questions, because
  mini-dev changed them after the translation. The licence of BIRDTurk is CC BY-NC-SA 4.0, so download the questions yourself:

  ```bash
  curl -sSfL --create-dirs -o data/birdturk/dev_tr.json \
    https://huggingface.co/datasets/metunlp/birdturk/resolve/bb1c95577395223a8f893693b164bd8384089c7a/dev/dev_tr.json
  uv run python eval/make_turkish.py data/birdturk/dev_tr.json   # writes data/minidev_tr.json
  ```
- `eval/check_training_data.py` stops a training set that has a question or a database of BIRD dev. It compares the
  column names too, because a copy can have another name for the database or its tables:

  ```bash
  uv run python eval/check_training_data.py train.json train_tables.json
  ```

  | Set | Result |
  |---|---|
  | BIRD train, 9,428 questions | nothing from BIRD dev |
  | Spider train, 7,000 questions | `formula_1` (80 questions) is `formula_1` of BIRD dev. `soccer_1` (14 questions) is `european_football_2` of BIRD dev |
- The result files for every table are in the repository root (`results_*.jsonl`).

Tests: run `uv run pytest`. The PostgreSQL tests run only when `PG_URL` is set. CI runs them on a
small test database (`tests/pg_seed.sql` and `scripts/pg_roles.sql`).

CI also has an accuracy gate of 50 questions. It costs about $0.05, so it does not start by itself: a pull request shows it as skipped. **A skipped
gate says nothing about the accuracy.** Start it once before you merge a change to the agent, its prompt or its database code. For a group of
such pull requests, one run on the last branch is enough:

```bash
gh workflow run ci.yml --ref <branch>
```

The check fails when more than 5 answers are wrong. It needs the secret `OPENAI_KEY` in the GitHub environment `new`. To run it on your computer:

```bash
mkdir -p data/minidev/MINIDEV/dev_databases   # only if you did not download BIRD mini-dev
unzip -q -n eval/gate_databases.zip -d data/minidev/MINIDEV/dev_databases
rm -f data/gate.jsonl   # answers from an earlier run would count again
uv run --env-file .env python eval/run.py --questions eval/gate.json --no-hint --out data/gate.jsonl --max-wrong 5
```

41 of the questions are from mini-dev. The five newest SQLite runs of the agent answered them correctly. 9 are from the
adversarial set. The gate finds a broken agent, not a small loss of accuracy. This table shows what it does with a fault that we made
on purpose (`results_gate.jsonl`):

| Fault | Wrong answers of 50 | Found by |
|---|---|---|
| none, 10 runs | 0 to 3, mean 1.0 | |
| prompt: "also return the ID column" | 29 | accuracy gate |
| prompt: no rule for missing data | 9 | accuracy gate |
| prompt: "if you are not sure, reply with no answer" | 1 | not found |
| prompt: no help for the tools | 0 | not found |
| code: `column_values` returns nothing | 2 | unit tests |
| code: the column descriptions are lost | 0 | unit tests |

To measure a smaller change, run all of mini-dev before and after it.

## Limits

- Almost all tests used one model (`gpt-6-luna`) and one public benchmark (BIRD). The test on LiveSQLBench has only 79 questions.
- The maps of the 11 databases fit easily in a prompt. A very large schema needs a better map.
- The latency includes waits for the API's rate limits. The held-out set ran with two runs in parallel (median
  8.2 s).
- The challenging part of the held-out set has only 43 questions. Its accuracy can be wrong by about ±15 points.
- Two checks are stricter than necessary. Both cases are rare.
  - The single-statement check also rejects a `;` inside a string literal.
  - The XML unescape can change a literal that really contains `&amp;`.
- On PostgreSQL, read-only safety also depends on the grants of the database user.
- Without `--public`, the web UI has no login. It listens only on 127.0.0.1. It refuses other host names, which stops
  DNS rebinding.

## Data

BIRD mini-dev and BIRD dev, CC BY-SA 4.0. Li et al., "Can LLM Already Serve as A Database Interface? A BIg Bench
for Large-Scale Database Grounded Text-to-SQLs" (NeurIPS 2023). https://bird-bench.github.io/ and
https://github.com/bird-bench/mini_dev.

Arcwise-Plat-SQL, CC BY-SA 4.0. Jin et al., "Pervasive Annotation Errors Break Text-to-SQL Benchmarks and Leaderboards" (VLDB 2026).
https://github.com/uiuc-kang-lab/text_to_sql_benchmarks. `eval/arcwise_fixes.json` holds only the number and the SQL of the questions
whose query changed.

LiveSQLBench-Base-Full-v1, CC BY 4.0, by the BIRD team. https://livesqlbench.ai. This repository has none of its questions or reference queries.
`eval/livesql.py` converts the files that you download.

## License

The code uses the MIT license. See `LICENSE`. The files `results_*.jsonl`, `eval/gold_fixes.json`,
`eval/arcwise_fixes.json`, `eval/gate.json` and
`eval/gate_databases.zip` contain content from BIRD. They stay under CC BY-SA 4.0. The zip has three databases of
mini-dev without changes: `student_club`, `superhero` and `toxicology`.
