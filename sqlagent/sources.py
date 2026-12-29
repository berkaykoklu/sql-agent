"""Where an answer comes from: the tables, columns, joins, filters and calculations of the SQL.

A parser reads them from the SQL that ran. The model does not write them, so it cannot invent a source.
"""
import re
from collections.abc import Iterable
from decimal import Decimal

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


# parts of a hundred, a day, a week or a year, and the size of a unit: these numbers are no assumption about the company
_UNITS = {Decimal(n) for n in ("0", "0.001", "0.01", "1", "2", "3", "4", "7", "10", "12", "24", "30", "52", "60", "100", "365", "365.25", "365.2425", "366", "1000",
                               "1440", "3600", "10000", "60000", "86400", "1000000", "3600000", "86400000")}


def _is_factor(number: exp.Literal) -> bool:
    """A number that other values are multiplied with or divided by, also from 1 + 0.2 or from a CASE. A limit in a filter is not one."""
    node: exp.Expression = number
    chosen = False  # by a CASE, or it has a name: a later part of the query can multiply with it
    while parent := node.parent:
        if isinstance(parent, (exp.Mul, exp.Div)):
            return True
        if isinstance(parent, (exp.Case, exp.If)):
            if node.arg_key == "this":  # the condition
                return False
            chosen = True
        elif isinstance(parent, (exp.Coalesce, exp.Alias, exp.Tuple)):
            chosen = True
        elif not isinstance(parent, (exp.Paren, exp.Neg, exp.Cast, exp.Add, exp.Sub, exp.Nullif)):
            break
        node = parent
    return chosen and Decimal(number.name) % 1 != 0


def assumed_rates(sql: str, db: Database, said: Iterable[str]) -> list[str]:
    """The numbers in the calculations of the SQL, such as 1.20 for VAT, that are not in the texts of the user or in the notes.
    It misses a rate that the model writes as a filter or as a text, and one that is in the texts by chance."""
    known = set(_UNITS)
    for text in re.findall(r"\d+(?:[.,]\d+)?", " ".join([*said, *db.notes()])):
        n = Decimal(text.replace(",", "."))
        known |= {n, n / 100, 1 + n / 100, 1 - n / 100, 100 + n, 100 - n, 1 + n, 1 - n}  # 20 % is also 0.2, 1.2, 0.8, 120 and 80
        if 1 < n < 2:
            known.add(n - 1)
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECTS.get(db.dialect, db.dialect.lower()))
        numbers = [n for n in tree.find_all(exp.Literal) if not n.is_string and _is_factor(n)]
    except (SqlglotError, ValueError, ArithmeticError, RecursionError):
        return []
    return sorted({n.name for n in numbers if Decimal(n.name) not in known}, key=Decimal)
