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
from sqlagent.db import MAX_LOADED, Database, QueryError
from sqlagent.scan import words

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


CHECK_SECONDS = 2.0  # the answer waits for each of the two checks below


def ties(sql: str, db: Database) -> int:
    """How many other results have the same place as the last row of a "top n" query: 40 heroes can be the fastest, and LIMIT 1 shows one.
    It reads only ORDER BY ... LIMIT n of the outer query. It does not see a LIMIT in a subquery, a LIMIT with OFFSET, or a rank function."""
    dialect = DIALECTS.get(db.dialect, db.dialect.lower())
    try:
        tree = sqlglot.parse_one(sql, dialect=dialect)
        order, limit = tree.args.get("order"), tree.args.get("limit")
        if not (isinstance(tree, exp.Select) and order and isinstance(limit, exp.Limit)) or tree.args.get("offset") or limit.args.get("offset"):
            return 0
        n = int(limit.expression.name)
        named = {e.alias.lower(): e.this for e in tree.expressions if isinstance(e, exp.Alias)}
        keys: list[exp.Expression] = []
        plain: list[str | None] = []
        for by in order.expressions:
            key = by.this
            plain.append(key.name.lower() if keys and isinstance(key, exp.Column) and not by.args.get("desc") else None)
            if isinstance(key, exp.Literal) and not key.is_string:
                key = tree.expressions[int(key.name) - 1].unalias()
            elif isinstance(key, exp.Column) and not key.table:
                key = named.get(key.name.lower(), key)
            keys.append(key)
        if n < 1 or tree.args.get("distinct") and not all(k in [e.unalias() for e in tree.expressions] for k in keys):
            return 0  # with DISTINCT, a new column can give new rows
        wide = tree.copy()
        wide.set("expressions", [*wide.expressions, *(exp.alias_(k.copy(), f"tie_{i}") for i, k in enumerate(keys))])
        wide = wide.limit(n + MAX_LOADED)
        rows = db.fetch(wide.sql(dialect), n + MAX_LOADED, timeout=CHECK_SECONDS)[1]
    except (SqlglotError, QueryError, ValueError, IndexError, RecursionError):
        return 0
    if len(rows) <= n:
        return 0
    width = len(rows[0]) - len(keys)
    last = rows[n - 1][width:]
    decides = [i for i, (name, value) in enumerate(zip(plain, last, strict=True)) if not _only_stable(name, value)]
    seen = [r[:width] for r in rows[:n]]
    return len({repr(r[:width]) for r in rows[n:] if all(r[width + i] == last[i] for i in decides) and r[:width] not in seen})


def _only_stable(name: str | None, value: object) -> bool:
    """ORDER BY sales DESC, name: the name does not say who is better. A later date or number does: "the first time that ..."."""
    return name is not None and (name == "id" or name.endswith("_id") or isinstance(value, str) and not re.match(r"\d{4}-\d\d|\d+$", value))


# English and Turkish; the thing that the person counts comes directly after it
_HOW_MANY = re.compile(r"\b(?:how many percent of|how many|number of|percentage of|percent of|proportion of|kaç tane|kaç)\b(.*)", re.IGNORECASE | re.DOTALL)
_SKIP = {"the", "different", "total", "all", "of", "farkli", "toplam"}


def _singular(name: str) -> list[str]:
    return [f"{w[:-3]}y" if w.endswith("ies") else w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words(name)]


def _counted_table(question: str, tables: Iterable[str]) -> str | None:
    """The table whose name is the first or the second word after "how many"."""
    if not (m := _HOW_MANY.search(question)):
        return None
    said = [w for w in _singular(m[1]) if w not in _SKIP]
    names = {t: _singular(t) for t in tables}
    if said[:1] == ["time"]:  # how many times
        return None
    return next((t for i in (0, 1) for t, name in names.items() if name and said[i:i + len(name)] == name), None)


def _counts_rows(result: exp.Expression) -> bool:
    """count(*), count(x), or sum(x = 1)"""
    if any(not isinstance(c.this, exp.Distinct) for c in result.find_all(exp.Count)):
        return True
    sums = [s.this.unnest() for s in result.find_all(exp.Sum)]
    return any(isinstance(s, exp.Predicate) or isinstance(s, exp.Case) and all(isinstance(i.args["true"], exp.Literal) for i in s.args["ifs"]) for s in sums)


def repeats(question: str, sql: str, db: Database) -> dict | None:
    """The question asks for a number of players, and the SQL counts 5,487 rows that hold 558 different players.
    It needs the name of the table in the question, and it reads only the tables of the outer query."""
    joins = db.schema_map()["joins"]
    real = {t.lower(): t for t in db.columns()}
    if not (thing := _counted_table(question, db.columns())):
        return None
    key = db.primary_key(thing)
    dialect = DIALECTS.get(db.dialect, db.dialect.lower())
    try:
        tree = sqlglot.parse_one(sql, dialect=dialect)
        source = tree.args.get("from_") or tree.args.get("from")
        if not isinstance(tree, exp.Select) or not source or not any(_counts_rows(e) for e in tree.expressions):
            return None
        if any(isinstance(c.this, exp.Distinct) for e in tree.expressions for c in e.find_all(exp.Count)):
            return None  # the SQL looks at the difference itself
        found = []
        for part in [source.this, *(j.this for j in tree.args.get("joins") or [])]:
            if isinstance(part, exp.Table) and (name := real.get(part.name.lower())):
                columns = set(key) if name == thing and len(key) == 1 else set()
                columns |= {j["from"][1] for j in joins if j["from"][0] == name and real.get(j["to"][0].lower()) == thing and name != thing}
                alias = part.args.get("alias")
                found += [exp.column(exp.to_identifier(c, quoted=True), table=(alias.this if alias else part.this).copy()) for c in sorted(columns)]
        group = tree.args.get("group")
        if not found or group and {c.name.lower() for c in group.find_all(exp.Column)} & {c.name.lower() for c in found}:
            return None  # the number of rows for each player
        check = tree.copy()
        for part in ("group", "having", "order", "limit", "offset", "distinct"):
            check.set(part, None)
        check.set("expressions", [exp.Count(this=exp.Star()), *(exp.Count(this=exp.Distinct(expressions=[c])) for c in found)])
        rows, *different = db.fetch(check.sql(dialect), 1, timeout=CHECK_SECONDS)[1][0]
    except (SqlglotError, QueryError, ValueError, RecursionError):
        return None
    return {"table": thing, "rows": rows, "different": max(different)} if 0 < max(different) < rows else None
