# To do

These tasks are not in a phase of `docs/ROADMAP.md`. They come from a design review on 2026-12-28.
Each task is one branch and one small PR.

## 1. Compare our loop with LangGraph

Purpose: get a measured answer to "why not a framework?".

- [x] Read the interface of LangGraph 1.3.6: its README and the documentation in the package.
- [x] Write only the loop (`_explore` in `sqlagent/agent.py`) with LangGraph: `eval/langgraph_loop.py`.
- [x] Compare the requests that the two versions send. They are the same in 1,160 recorded conversations.
- [x] Write the result in the README. A paid run is not necessary: with the same requests, it measures only noise.
- [x] Use a function that our loop does not have: stop before a query, wait for a person, then continue after a restart.
      See `examples/langgraph_approval.py`.

## 2. Correct the MySQL claim

The README says that `Database` works on MySQL. A clean install does not have the driver (`pymysql`), so it fails.

- [x] Remove MySQL support and the claim. The program now refuses all databases except SQLite and PostgreSQL.

## 3. Show table descriptions in the map

The model sees a table description only after it opens the table. It must see it when it selects a table.

- [x] Add a test for table descriptions. There is none now.
- [x] Show the description in `overview()`. Without a description, the prompt must not change.
- [x] Write the descriptions from the schema and the data only. Do not look at questions or reference queries.
- [x] Measure on mini-dev without the hint. The expected gain is small: 2 to 3 points is a rough estimate, not a result.
      Result: no measurable difference, −0.2 points, 95% CI [−3.2, +2.8]. See the README.

## 4. Decide about the critic

It is off by default. On the held-out set it corrected 2 answers and broke 5.

- [ ] Delete it, or keep it so that readers can repeat the result.

## 5. Update the architecture document

- [x] `docs/ARCHITECTURE.md` and `docs/architecture.html` show PRs #9 to #17 as open. They are merged.
      `tests/test_docs.py` now fails when a code name in the document does not exist.

## 6. Find values that are written differently

`column_values` finds only values that contain the search text. On SQLite, the search `Yıldız` does not find
`Yildiz` or `YILDIZ`, and a search with a typing error finds nothing. The model can search again, but it may not.

- [x] Write tests first: Turkish letters (`ı`, `İ`, `ş`, `ğ`), capital letters and one typing error.
- [x] When the search finds nothing, return the most similar values (fuzzy search).
      Compare the options for SQLite and PostgreSQL (for example `pg_trgm`) before you select one.
      Result: Python code for both, `sqlagent/similar.py`. See the README.
- [x] Check the time on a column with many different values. The longest of five was 1.8 seconds (long texts), with a limit of 1 second
      for the new part.
- [x] This changes a tool output. Measure it on mini-dev before the merge.
      Result: no measurable difference, −0.2 points, 95% CI [−2.8, +2.4]. See the README.

## 7. Masked views

Now a private column is fully closed. A masked view can show a safe part, for example the last two digits.

- [ ] Study first: what a PostgreSQL view is, and whose rights it uses to read the table
      (the owner by default, or the caller with `security_invoker`).
- [ ] Try it by hand: a table with an ID number, a view that masks it, and a login that can read only the view.
- [x] Add an example to `scripts/pg_roles.sql` and a test: the login reads the view, but not the table.
- [x] Check that the start-up check for private columns accepts a masked view and still refuses an open one.

## 8. Check the grants again while the program runs

The program checks at the start only that a login cannot read a private column. A wrong grant after the start stays
unseen until the next start (`docs/SECURITY.md`).

- [x] Write a test first: open the database, give a wrong grant, and expect that the next check refuses it.
- [x] Select when to check: at a fixed interval, or before each question. Measure the added time.
      Before each question. It adds 8 ms, or 18 ms with a private column, on a local PostgreSQL 18.
- [x] When a check fails, close that database for questions and write the reason to the log (fail closed).
- [x] Update the known limits in `docs/SECURITY.md`.

## 9. Measure Turkish questions

All results on BIRD are for English questions. People also ask in Turkish.

- [x] Join the Turkish questions of BIRDTurk with the SQL and the databases of mini-dev: `eval/make_turkish.py`.
- [x] Check the translation before the run. The numbers of the questions are the same as in BIRD dev. We read 40 random pairs and found no
      error in the meaning. 3 questions are left out, because mini-dev changed them later.
- [x] Run the agent without the hint and compare it with `results_similar.jsonl` on the same questions.
      Result: −3.2 points, 95% CI [−6.5, 0.0]. Where the translation changed a value of the data: −10.3 points [−16.9, −3.7]. See the README.
- [ ] Help the agent when the person says a value in another language than the data ("Almanya" for `Germany`).

## 10. Test on a company database in Turkish

- [x] Make an invented Turkish company with business rules, and 60 questions with reference queries: `eval/firma`.
- [x] Run the 60 questions three times and write the result in the README: 162 of 180. Read each wrong answer.
- [x] Two errors come again and again: cancelled invoices are counted, and one VAT rate is used for all products. Find a general correction
      (not one for this company) and measure it on mini-dev too. Two rules in the prompt: +1.0 points on mini-dev, 95% CI [−1.8, +3.6].
      On an unseen invented company: 62 of 64, before 52; 95% CI [0, +34] points.
- [x] Long queries still use one VAT rate of 20%. A check in code now warns: this number is not in the question or in a note. In 12,067 saved
      answers it warned 21 times, always in a wrong answer. It does not correct the answer, and it adds no call of the model.

## 11. Connect an unknown database safely

The goal: a company gives a connection, and the program does the rest. The company answers a few questions.

- [x] Close everything until the catalog opens it (`open` lists). Test that no message to the model holds a closed value.
- [x] A scanner that writes a first catalog: `sqlagent-scan`. Our own code finds the sensitive columns before a model sees anything. A
      larger model writes facts, guesses and questions. With the answers: 161 of 180 on the Turkish wholesaler, 133 without any note.
- [x] Test the scanner on databases that we did not write: five of BIRD. No measurable difference: +2.8 points [−2.5, +8.4].
- [x] The scanner closes 35 of 48 columns of a student club. A person now ticks boxes on a page, before the larger model gets anything, so it can
      also write notes for these columns. On nine BIRD databases there are 118 boxes to think about in place of 166. Names still have one box each.
- [x] A mode in which the model gets no row of a result: `"rows": "hidden"`. 166 of 180 on the Turkish wholesaler, 168 with visible rows.
- [x] The review page shows open columns that are easy to mix up, such as two dates of an invoice. Our own code finds them.
- [x] Try a warning below the answer when the SQL uses such a column. Not built: it came with 7% of the right and 7% of the wrong answers.
- [ ] Show this list to the agent, so that it asks which column the person means. The gain is small at best: the list has the mix-up in 8 of
      95 wrong answers, which is 2 points, and two runs of the same setup differ by 2 points.

## 12. Let the model think

- [x] Move to the Responses API, with `store: false`. Local servers keep Chat Completions.
- [x] Compare `none` and `low`. The wholesaler: 161 and 171 of 180. BIRD: no measurable difference. The default is `low`.
- [x] Score the saved answers with the corrected mini-dev of Jin et al. (`eval/arcwise_fixes.json`). On 371 questions with the same text,
      the agent without the hint gets 74.4%, before 67.7%.
- [x] Measure `medium`. On 40 questions of LiveSQLBench there is no measurable difference: 0.0 points [−10.0, +10.0]. See the README.
- [x] Run `gpt-6.1-terra` once. We used 40 questions of LiveSQLBench in place of the 90 BIRD questions, because they have definitions.
      Result: no measurable difference, −2.5 points [−12.5, +7.5], at about 7 times the price.
      If it is much better, send difficult questions to a larger model. If not, the questions are unclear: let the agent ask which meaning.
- [ ] Measure a prompt without examples, and a rule that the final query must run before the answer.

## 13. Wrong refusals

- [x] Show the agent the tables that it did not open before it says that the data has no answer (`_look_again`).
- [x] Measure it. All 53 right refusals stayed. 1 of 12 wrong refusals became a right answer, and 1 more has the right idea. The gain is small.

## 14. The answers that stay wrong

67 of the 371 BIRD questions with a corrected key are wrong in each of four runs without the hint. We read them all. The groups are our own
judgement. 40: the question does not say the meaning, or the key is doubtful. 9: the same content in another form. 6: equal results, and the
answer shows one. 4: the SQL counts rows, not things. 2: the agent says that there is no data, but there is. 6: another mistake of the agent.

- [x] Measure `eval/back.py`: a second agent writes the question that the SQL answers, and a third call compares it with the question of the
      person. It warned on 76 of 269 right answers (28%) and on 45 of 95 wrong ones (47%). Our limits were 5% and 25%, so there is no warning.
- [x] Show the text of the second agent below the answer, without a verdict, in the language of the page (`sqlagent/explain.py`). The person compares.
- [x] Warn when a "top" answer leaves out equal results (`ties` in `sqlagent/sources.py`).
- [x] Warn when the SQL counts rows and the question asks for things, for example `COUNT(*)` on a table with many rows for each player (`repeats`).

## 15. A false refusal on SQLite

With `open` lists, SQLite refuses `SELECT r.reason AS k … LEFT JOIN (SELECT … FROM returns) r … GROUP BY k`. It reports the alias `r` as a table, and
no list names it. No closed value gets out, but a right query fails. 12 of 600 random queries had this.

- [ ] Accept the name of a WITH part or a subquery, and test that a closed table with the same name stays closed.

## 16. Approved formulas

- [x] Measure formulas that a larger model wrote. On 79 questions of LiveSQLBench there is no measurable difference: −3.8 points [−10.1, +2.1].
- [ ] Say at the start when a formula changes a `REAL` column to `numeric`, because PostgreSQL then keeps 6 digits.
- [ ] Next: ask the person which meaning is right when the answers differ. Do not build drafts of formulas in `sqlagent-scan`.
