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

## What stops each attack

| Attack | What stops it | Test |
|---|---|---|
| Read a forbidden table or column (alias, sub-query, `SELECT *`, `query_to_xml`) | PostgreSQL: grants. SQLite: the authorizer | `test_no_query_reads_a_private_column`, `test_a_role_cannot_leave_its_grants` |
| Read it through `NATURAL JOIN`, `USING` or a view on SQLite | Refused on a database with a table list or private columns | `test_no_query_reads_a_private_column` |
| Hide an instruction in the question, a cell or a column note | The same limits. The tests use a model that obeys every instruction | `test_an_obedient_model_cannot_read_more` |
| Change data, also inside a function | Read-only transaction, never committed; `mode=ro` on SQLite | `test_writes_and_extra_statements_never_run`, `test_no_function_reaches_outside_the_tables` |
| Switch to another role | One login for each role, no shared login | `test_a_role_cannot_leave_its_grants` |
| Read files or password hashes of the server, or the changes of every table | The program refuses a login with superuser or replication rights | `test_a_superuser_is_refused`, `test_a_login_that_can_switch_to_such_a_role_is_refused` |
| Change the session for the next question | A new connection for each query | `test_a_question_leaves_nothing_in_the_session` |
| Read the SQL of another user with the same role | `track_activities = off` in `scripts/pg_roles.sql` | `test_users_of_one_role_do_not_see_each_others_queries` |
| Stop other queries, take all the locks, or write to the log of the server from a `SELECT` | `REVOKE EXECUTE` in `scripts/pg_roles.sql` | `test_no_function_reaches_outside_the_tables` |
| Fill the disk of the server with a big sort | `temp_file_limit` in `scripts/pg_roles.sql` | `test_a_role_cannot_fill_the_disk_with_temporary_files` |
| Use the time of the server | Time limit of 10 seconds for each query (see the known limits) | `test_the_time_limit_covers_all_rows_together` |
| Use the memory of the program | 20 rows held, 10,000 counted; 10 MB for one result; 1 MB for one SQLite value | `test_a_huge_result_is_not_loaded`, `test_big_values_cannot_fill_the_memory`, `test_big_rows_cannot_fill_the_memory` |
| A wrong grant or a typing error opens a private column | The program does not start | `test_the_start_finds_a_wrong_grant_on_a_private_column`, `test_a_private_mark_with_a_typing_error_is_refused` |

## Known limits

- **The provider sees the question and each tool output.** Private columns never leave the database. But a user can type
  private data into the question.
- **One function call does not stop at the time limit.** The database checks the time only between two steps. The worst
  call that we found, `trim(x, y)` on SQLite with two long values, ran for 216 seconds. `position()` on PostgreSQL has the
  same problem.
- **Names and settings are visible.** On PostgreSQL, every login can read the names of all tables and columns, and most
  settings of the server.
- **Copies are not covered.** A view or a generated column can show a private value under another name. Mark that column too,
  or do not grant it.
- **The order of rows can leak.** If an index contains a private column, rows without `ORDER BY` can come in the order of its
  values. The values stay hidden.
- **Extensions can reach other servers.** Revoke `EXECUTE` on functions like `dblink` and `http_get` from the login.
- **One PostgreSQL value can be 1 GB.** Give the server process a memory limit.
- **A query can use the processor and the memory of the database server until its time limit.** If other programs use that
  server, connect the agent to a read replica.
- **`scripts/pg_roles.sql` protects one database.** Run it in the database that the agent reads.
- **Grants are checked at the start only.** Start the program again after you change a grant.
- **MySQL has no tests.** The program sets a read-only session and a time limit. Use a login with `SELECT` grants only. A
  login with the `FILE` privilege can read and write files of the server.
- **The web UI has no login.** Any user can choose any role in the list. Use it on your own computer only.
