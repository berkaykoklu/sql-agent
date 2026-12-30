import argparse
import json
from datetime import date

from sqlagent import catalog, formulas
from sqlagent.agent import agent
from sqlagent.db import Database, QueryError, bird_sqlite
from sqlagent.model import LUNA
from sqlagent.sources import assumed_rates, repeats, ties


def main() -> None:
    p = argparse.ArgumentParser(description="Ask a SQL database a question in plain language.")
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--db", help="BIRD db_id, e.g. california_schools (local SQLite copy)")
    where.add_argument("--url", help="SQLAlchemy URL, e.g. postgresql+psycopg://user:pw@host/db")
    p.add_argument("--catalog", help="JSON file: the open columns and their meaning; --url needs it (see sqlagent/catalog.py)")
    p.add_argument("--tables", help="comma-separated tables the agent may see (default: all)")
    p.add_argument("--evidence", default="", help="optional hint, like BIRD's evidence field")
    p.add_argument("--critic", action="store_true", help="let a second model review the answer (off: it hurt on held-out)")
    p.add_argument("question")
    a = p.parse_args()

    tables = a.tables.split(",") if a.tables else None
    if a.db:
        db = bird_sqlite(a.db, tables=tables)
    else:
        try:
            db = Database(a.url, catalog=catalog.chosen(catalog.load(a.catalog) if a.catalog else None), tables=tables)
        except (ValueError, QueryError) as e:
            raise SystemExit(f"error: {e}") from e
    r = agent(LUNA.client(), a.question, a.evidence, db, critic_rounds=2 if a.critic else 0, today=date.today())
    for i, step in enumerate(r.steps, 1):
        print(f"--- step {i}: {step['tool']}({json.dumps(step['args'])})\n{step['output']}\n")
    for review in r.critic:
        print(f"--- critic: {review['verdict']} {review['feedback']}".rstrip() + "\n")
    if r.reverted:
        print("--- revision returned no rows; kept the previous answer\n")
    print(f"=== final{' (step cap hit)' if r.exhausted else ''}")
    for line in r.reading:
        print(line)
    if r.problem:
        print(f"There is no safe number: the agent used an approved formula in a wrong way. {r.problem}\n")
    else:
        print(f"The data that you can see has no answer. {r.no_answer}\n" if r.no_answer else f"{r.sql}\n{db.show(r.sql)}\n")
    for f in formulas.shown(db, r.formulas):
        print(f"Approved formula: {f['name']} = {f['sql']}. {f['note']}{' Approved by: ' + f['approved_by'] if f['approved_by'] else ''}\n")
    if rates := assumed_rates(r.sql, db, [a.question, a.evidence]):
        print(f"Check this: the SQL has a number that is not in your question or in the notes: {', '.join(rates)}\n")
    if more := ties(r.sql, db):
        print(f"Check this: the answer leaves out {more:,} more with the same value.\n")
    if found := repeats(a.question, r.sql, db):
        print(f"Check this: the SQL counts {found['rows']:,} rows. Different records of {found['table']} in these rows: {found['different']:,}.\n")
    print(f"{r.input_tokens} in ({r.cached_tokens} from the cache) / {r.output_tokens} out tokens, ${r.cost:.5f}")


if __name__ == "__main__":
    main()
