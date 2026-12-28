"""Where an answer comes from: the tables, columns, joins, filters and calculations of the SQL.

A parser reads them from the SQL that ran. The model does not write them, so it cannot invent a source.
"""
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from sqlagent import catalog as cat
from sqlagent.db import Database

DIALECTS = {"SQLite": "sqlite", "PostgreSQL": "postgres"}


def sources(sql: str, db: Database) -> dict | None:
    """None when the parser cannot read the SQL."""
    dialect = DIALECTS.get(db.dialect, db.dialect.lower())
    schema: dict = db.columns()
    try:
        tree = qualify(sqlglot.parse_one(sql, dialect=dialect), dialect=dialect, schema=schema,
                       validate_qualify_columns=False, quote_identifiers=False)
        scopes = traverse_scope(tree)
    except (SqlglotError, ValueError, RecursionError):
        return None
    if not scopes:
        return None

    names = {t.lower(): {c.lower(): c for c in columns} for t, columns in db.columns().items()}
    real = {t.lower(): t for t in db.columns()}
    used: dict[str, dict[str, None]] = {}  # a dict keeps the order of the query
    joins, filters, calculations = [], [], []

    # the inner query gives the real table to the outer query, so "x.who" of a WITH clause becomes "orders.customer_id"
    for scope in scopes:
        for source in scope.sources.values():
            if isinstance(source, exp.Table) and source.name:  # json_each() has no name: it is not stored data
                used.setdefault(real.get(source.name.lower(), source.name), {})
        for column in scope.columns:
            origin = scope.sources.get(column.table)
            if isinstance(origin, exp.Table) and origin.name:
                table = real.get(origin.name.lower(), origin.name)
                name = names.get(origin.name.lower(), {}).get(column.name.lower(), column.name)
                used[table][name] = None
                column.set("table", exp.to_identifier(table))
                column.set("this", exp.to_identifier(name))

    for scope in scopes:
        select = scope.expression
        conditions = [j.args.get("on") for j in select.args.get("joins") or []]
        conditions += [c.this for c in (select.args.get("where"), select.args.get("having")) if c]
        for part in (p for c in conditions if c for p in (c.flatten() if isinstance(c, exp.And) else [c])):
            sides = [part.left, part.right] if isinstance(part, exp.EQ) else []
            pair = [[s.table, s.name] for s in sides if isinstance(s, exp.Column) and s.table in used]
            if len(pair) == 2:
                if pair not in joins:
                    joins.append(pair)
            elif (text := part.sql(dialect)) not in filters:
                filters.append(text)
        for found in select.find_all(exp.AggFunc):
            if not found.find_ancestor(exp.AggFunc) and (text := found.sql(dialect)) not in calculations:
                calculations.append(text)
    return {"joins": joins, "filters": filters, "calculations": calculations,
            "tables": [{"name": t, "columns": [{"name": c, "note": cat.column_note(db.catalog, t, c)} for c in columns]}
                       for t, columns in used.items()]}
