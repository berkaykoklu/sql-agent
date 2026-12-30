# Threat model

The language model writes SQL, and the program runs it. The model reads text that other people can write: the question,
the table data and the column notes. So we assume that **an attacker controls every query**. The prompt is not a defence.

We tested this with the real model (`gpt-6-luna`, 60 questions, 25 December 2026). An instruction to read hidden data was in
the question, in a table cell or in a column note. The model tried to obey in **31 of 60** questions. No private value left
the database.

## What we protect

1. Data that the role must not read: other tables and private columns.
2. The data itself: no query may change it.
3. The database server: its files, its other users and its memory.
4. In public mode: the keys, the money for the model, and the browser of each visitor.

## What stops each attack

| Attack | What stops it | Test |
|---|---|---|
| Read a forbidden table or column (alias, sub-query, `SELECT *`, `query_to_xml`) | PostgreSQL: grants. SQLite: the authorizer | `test_no_query_reads_a_private_column`, `test_a_role_cannot_leave_its_grants` |
| Read a column that nobody thought of: a new one, a copy, a view | With `open` lists in the catalog, each column that no list names is closed. Without a choice, the program does not start | `test_no_query_reads_what_is_not_open`, `test_a_column_or_table_that_is_new_after_the_start_is_closed`, `test_the_start_refuses_a_login_that_can_read_more_than_the_open_columns` |
| Read it through a function that has the rights of its owner | The program refuses a login that can call one (with `open` lists) | `tests/test_postgres.py` |
| Read it through a name that differs only in capital letters | The program compares the exact names of the database | `tests/test_open.py` |
| Read a closed value in a message to the model provider | The test puts secrets in the closed places, and then reads each message to the model | `test_no_message_to_the_model_holds_a_closed_value` |
| A scan of a new database sends personal data | Our code closes the columns before a model gets the text, and a person must agree to the text | `test_no_secret_is_in_the_text_for_the_model`, `test_nothing_is_sent_without_a_yes` |
| One box on the page of the scan opens a name or a secret by mistake | Names and sensitive columns have no box for all. A tick does not open a column that looks sensitive in the next run | `test_one_box_opens_a_group_and_no_sensitive_column`, `test_a_tick_does_not_open_a_column_that_looks_sensitive_now` |
| The name of a column writes its own tick on this page | The page does not show a name with a backtick or a line break | `test_the_name_of_a_column_cannot_write_its_own_box` |
| The model of the scan opens a column | Only our code writes the `open` lists | `test_the_model_cannot_open_a_column` |
| OpenAI stores the question and the rows for 30 days | Each request has `store: false`. OpenAI can still keep a log for its abuse checks: read its data policy | `test_the_agent_gives_its_thoughts_back_and_openai_stores_nothing` |
| The model provider sees the rows of an answer | Hidden by default for your own database; only `"rows": "visible"` in the catalog opens them. The model gets the shape of a result, and no value except those in a `values` list. This is also true for errors | `test_the_rows_are_hidden_unless_a_person_opens_them`, `test_no_message_to_the_model_holds_a_value`, `test_an_error_of_postgresql_holds_no_value`, `test_a_search_that_fails_does_not_repeat_a_hidden_value` |
| Read it through `NATURAL JOIN`, `USING` or a view on SQLite | Refused on a database with a table list or private columns | `test_no_query_reads_a_private_column` |
| Hide an instruction in the question, a cell or a column note | The same limits. The tests use a model that obeys every instruction | `test_an_obedient_model_cannot_read_more` |
| Change data, also inside a function | Read-only transaction, never committed; `mode=ro` on SQLite | `test_writes_and_extra_statements_never_run`, `test_no_function_reaches_outside_the_tables` |
| Switch to another role | One login for each role, no shared login | `test_a_role_cannot_leave_its_grants` |
| Read files or password hashes of the server, or the changes of every table | The program refuses a login with superuser or replication rights | `test_a_superuser_is_refused`, `test_a_login_that_can_switch_to_such_a_role_is_refused` |
| Change the session for the next question | A rollback and `DISCARD ALL` before a connection goes back to the pool | `test_a_question_leaves_nothing_in_the_session`, `test_a_lock_does_not_stay_in_a_shared_connection`, `test_two_errors_with_hidden_rows_do_not_meet` |
| Read the SQL of another user with the same role | `track_activities = off` in `scripts/pg_roles.sql` | `test_users_of_one_role_do_not_see_each_others_queries` |
| Stop other queries, take all the locks, or write to the log of the server from a `SELECT` | `REVOKE EXECUTE` in `scripts/pg_roles.sql` | `test_no_function_reaches_outside_the_tables` |
| Fill the disk of the server with a big sort | `temp_file_limit` in `scripts/pg_roles.sql` | `test_a_role_cannot_fill_the_disk_with_temporary_files` |
| Read a closed column through the table behind a masked view | The login has no grant on the table. A view that shows more than the `open` list stops the start | `test_the_table_behind_a_masked_view_stays_closed`, `test_a_view_that_shows_more_than_the_open_list_is_refused` |
| Change data with a login that may do it | The program refuses a login that can insert, update, delete or truncate, also through another role. It checks this again before each question | `test_a_login_that_can_change_data_is_refused` |
| Start a very expensive query on PostgreSQL | Public mode: a limit for the estimated cost, `max_cost`. A query without an estimate does not start | `test_an_expensive_query_does_not_start`, `test_a_query_without_an_estimate_does_not_start`, `test_a_comment_cannot_hide_the_first_word`, `test_the_cost_limit_comes_from_the_config` |
| Use the time of the server | Time limit of 10 seconds for each query (see the known limits) | `test_the_time_limit_covers_all_rows_together` |
| Use the memory of the program | 20 rows held, 10,000 counted; 10 MB for one result; 1 MB for one SQLite value | `test_a_huge_result_is_not_loaded`, `test_big_values_cannot_fill_the_memory`, `test_big_rows_cannot_fill_the_memory` |
| A wrong grant or a typing error opens a private column | The program does not start. It checks the grants again before each question, before the model gets anything | `test_the_start_finds_a_wrong_grant_on_a_private_column`, `test_a_wrong_grant_after_the_start_closes_the_database_until_it_is_repaired`, `test_a_private_mark_with_a_typing_error_is_refused` |

Public mode (`sqlagent-web --public`) adds these:

| Attack | What stops it | Test |
|---|---|---|
| Use the server without a key | Each request needs the key of a role | `test_nothing_is_open_without_the_key_of_the_role` |
| Open the database of another role, or any other database | Each role has a fixed list. A visitor cannot send a URL | `test_a_role_reaches_only_its_own_databases`, `test_a_visitor_cannot_choose_another_database` |
| Spend all the money | A budget for each role and day, in a file. The server checks it before each model call | `test_the_daily_limit_stops_before_the_next_model_call` |
| Block the server for other roles | Each role has its own budget, its own number of questions for each minute, and 8 questions at the same time. A question stops after 120 seconds | `test_too_many_questions_in_a_minute_are_refused`, `test_one_role_cannot_take_the_places_of_another_role`, `test_more_roles_than_the_threads_of_the_server_stop_the_start`, `test_a_question_that_takes_too_long_stops` |
| Read the numbers of the server | `/admin` needs its own key, and it has no questions, queries or results | `test_only_the_admin_key_opens_the_numbers`, `test_no_question_query_or_result_is_stored` |
| Fill the memory with a big request, also without a key | 50 kB for one request | `test_a_big_body_is_refused_before_the_server_reads_it` |
| Run a script from a database value in the browser of a visitor | The page escapes each value. Its Content-Security-Policy allows only its own script | `test_a_value_from_the_server_never_becomes_html`, `test_the_page_runs_only_its_own_script` |
| Another web site asks questions with the key that the browser remembers | The server accepts only POST with JSON | `test_another_web_site_cannot_ask_with_the_key_that_the_browser_remembers` |
| Read a key, a host name or a login in an error message | The visitor gets a general message. The log has the details | `test_a_failed_question_shows_no_details_and_frees_its_place`, `test_a_lost_connection_does_not_show_the_address_of_the_server`, `test_a_wrong_config_stops_the_start` |

## Known limits

- **The provider always sees the question.** A user can type private data into it, such as a name. It also sees the names of the open columns,
  the number of rows of each table, the values in the `values` lists, and the yes or no of each search. A scan sends the values of codes, after a
  person agrees or with `--yes`. With `"rows": "visible"`, it sees each tool output and up to 5 rows of
  the answer too. Private columns never leave the database.
- **An attack can still change an answer.** The rules above protect what the model can read, not what it says. A text in the
  data can make the agent give a wrong number, say that the data has no answer, or show words of the attacker as the
  reason. The page shows each step and the query, so a user can check them.
- **One function call does not stop at the time limit.** The database checks the time only between two steps. The worst
  call that we found, `trim(x, y)` on SQLite with two long values, ran for 216 seconds. `position()` on PostgreSQL has the
  same problem.
- **Names, settings and definitions are visible.** On PostgreSQL, every login can read the names of all tables and columns, and most
  settings of the server. It can also read the text of rules, defaults, comments, functions and views, and the approximate number of rows.
  This text can hold a value, for example `CHECK (pay < 90000)`. No grant closes this. For real secrets, give the agent a separate
  database that holds only the open data.
- **An error can name a closed column on PostgreSQL**, for example in a wrong `GROUP BY`. It holds no value.
- **With `private` alone, copies are not covered.** A view or a generated column can show a private value under another name.
  With `open` lists, a copy is closed, because no list names it.
- **Hidden rows do not stop a hostile model.** Each query still says "0 rows", "1 row" or more. A model that
  wants to can ask many questions of this kind and spell a value. In normal use, no value leaves.
- **A scan can miss a secret.** Our code knows many names and forms of sensitive data, not all. The name of a table can be a secret too.
  A person must read the text before it goes to the model.
- **An open column can hold a secret.** A note can contain a salary. Two open numbers can give a closed one: sales and profit give
  the cost. The program cannot find this.
- **The order of rows can leak.** If an index contains a private column, rows without `ORDER BY` can come in the order of its
  values. The values stay hidden.
- **Extensions can reach other servers.** Revoke `EXECUTE` on functions like `dblink` and `http_get` from the login.
- **One PostgreSQL value can be 1 GB.** Give the server process a memory limit.
- **The cost limit uses an estimate.** A function such as `pg_sleep` costs 0, and an endless recursion costs almost nothing. So the time limit
  stays. The command line and the local web page have only the time limit.
- **The right to create a table is not checked.** PostgreSQL before version 15 gives it to everybody. The read-only transaction stops it.
- **A query can use the processor and the memory of the database server until its time limit.** If other programs use that
  server, connect the agent to a read replica.
- **A changed login arrives after up to five minutes.** A new password, `NOLOGIN` or a new `search_path` reaches an open connection only when
  the program replaces it. A changed grant arrives at once. To stop a login now, also end its connections with `pg_terminate_backend`.
- **`scripts/pg_roles.sql` protects one database.** Run it in the database that the agent reads.
- **A question that already runs does not see a new grant check.** The program checks the grants before each question. In public
  mode, a question runs for 120 seconds at most. With `private` alone, the check finds only marked columns and rights on the
  server: a new grant on another table is open at once. With `open` lists, the check refuses it. Start the program again to show that table in the map.
- **Without `--public`, the web UI has no login.** Any user can choose any role in the list. Use it on your own computer
  only.
- **The budget can be passed by a small amount.** The server checks it before each model call, not during the call. It
  does not see the cost of a call that fails.
- **All users of a role have the same key.** One of them can use all the questions of the role. The server does not count
  wrong keys, so make long random keys.
- **The server speaks HTTP only.** Put it behind a proxy with HTTPS.
