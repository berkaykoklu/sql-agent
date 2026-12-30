"""The model writes METRIC(net_revenue), and this code puts the formula of the catalog into the SQL.

The company approves each formula one time, so an answer cannot use another one. The code also refuses a query that counts a row two times:
the formula names the table that it adds up, and a join can repeat the rows of this table.
"""
import logging
import re
from collections.abc import Iterator

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from sqlagent import catalog as cat
from sqlagent.db import Database, QueryError, SafeError
from sqlagent.path import NoPicture, _runnable
from sqlagent.sources import CHECK_SECONDS, DIALECTS

log = logging.getLogger(__name__)
_CALL = re.compile(r"\bmetric\s*\(", re.IGNORECASE)


def _formula(name: str, entry: dict, dialect: str) -> exp.Expr:
    """The parsed formula. A comment, an alias or a second statement in it would change the query around it."""
    text = entry["sql"]
    wrong = ValueError(f"the formula {name} must be one expression, such as SUM(orders.price), without a comment, an alias, a subquery or OVER")
    try:
        trees = sqlglot.parse(f"SELECT {text}", dialect=dialect)
    except SqlglotError:
        raise wrong from None
    tree = trees[0]
    if "--" in text or "/*" in text or len(trees) != 1 or not isinstance(tree, exp.Select) or len(tree.expressions) != 1:
        raise wrong
    if any(value for key, value in tree.args.items() if key != "expressions"):
        raise wrong
    found = tree.expressions[0]
    if isinstance(found, exp.Alias) or found.find(exp.Query, exp.Window) or any(True for _ in _calls(found)):
        raise wrong
    return found


def _calls(node: exp.Expr) -> Iterator[exp.Anonymous]:
    return (f for f in node.find_all(exp.Anonymous) if f.name.upper() == "METRIC")


def check(db: Database) -> None:
    """At the start: each formula is one expression on open columns, and the database can read it."""
    dialect = DIALECTS[db.dialect]
    columns = {t.lower(): {c.lower() for c in found} for t, found in db.columns().items()}
    real = {t.lower(): t for t in db.columns()}
    for name, entry in cat.metrics(db.catalog).items():
        found = _formula(name, entry, dialect)
        for column in found.find_all(exp.Column):
            if not column.table:
                raise ValueError(f"the formula {name}: write the table before the column {column.name}")
            if column.name.lower() not in columns.get(column.table.lower(), ()):
                raise QueryError(f"the formula {name} uses {column.table}.{column.name}, which does not exist or is not open")
        rows_of = entry["rows_of"].lower()
        if rows_of not in real:
            raise QueryError(f'the formula {name}: "rows_of" names {entry["rows_of"]}, which does not exist or is not open')
        key = db.primary_key(real[rows_of])
        if not key or not {c.lower() for c in key} <= columns[rows_of]:
            raise QueryError(f"the formula {name} needs an open primary key of {real[rows_of]}, to see if a join repeats its rows")
        tables = ", ".join(exp.to_identifier(real[t], quoted=True).sql(dialect) for t in needs(entry, dialect))
        try:  # no row, but the server reads the names, the functions and the types
            db.execute(f"SELECT {entry['sql']} FROM {tables} WHERE 1 = 0")
        except QueryError as e:
            raise QueryError(f"the formula {name} does not run: {e}") from None


def listing(db: Database) -> str:
    """What the model reads about the formulas. It does not see a formula, so it cannot copy one and change it."""
    lines = []
    for name, entry in cat.metrics(db.catalog).items():
        meaning = "; ".join(filter(None, [", ".join(entry.get("names", [])), entry.get("unit", "")]))
        note = " ".join(entry["note"].split())
        lines.append(f"- METRIC({name}): {f'{meaning}. ' if meaning else ''}{note} Needs in the same FROM: {', '.join(needs(entry, DIALECTS[db.dialect]))}\n")
    return ("<formulas>\nWrite METRIC(name) in the SQL for each of these terms, also inside a larger calculation. Our code replaces it with the "
            f"approved formula. Never write such a formula yourself.\n{''.join(lines)}</formulas>\n") if lines else ""


def shown(db: Database, names: list[str]) -> list[dict]:
    """What the person reads about the formulas of an answer."""
    found = cat.metrics(db.catalog)
    return [{"name": n} | {key: found[n].get(key, "") for key in ("sql", "note", "unit", "approved_by")} for n in names]


def needs(entry: dict, dialect: str) -> list[str]:
    """The tables of a formula, in lower case. The first one is the table that it adds up."""
    tables = [c.table.lower() for c in sqlglot.parse_one(f"SELECT {entry['sql']}", dialect=dialect).find_all(exp.Column)]
    return list(dict.fromkeys([entry["rows_of"].lower(), *tables]))


def _splice(text: str, parts: list[tuple[int, int, str]]) -> str:
    """Change only these places. To write the whole query again with the parser can change its meaning."""
    for start, end, new in sorted(parts, reverse=True):
        text = text[:start] + new + text[end:]
    return text


def _with_aliases(formula: str, alias: dict[str, str], dialect: str) -> str:
    head = "SELECT "
    tree = sqlglot.parse_one(head + formula, dialect=dialect)
    marks = [(c.args["table"].meta, alias[c.table.lower()]) for c in tree.find_all(exp.Column)]
    return _splice(head + formula, [(m["start"], m["end"] + 1, new) for m, new in marks]).removeprefix(head)


def _aliases(scope: Scope, dialect: str) -> dict[str, list[str]]:
    """How this SELECT names each stored table."""
    found: dict[str, list[str]] = {}
    for source in scope.sources.values():
        if isinstance(source, exp.Table):
            alias = source.args.get("alias")
            found.setdefault(source.name.lower(), []).append((alias.this if alias else source.this).sql(dialect))
    return found


def _changes_when_repeated(node: exp.Expr) -> bool:
    """A sum of repeated rows is wrong. The highest value and a number of different values stay right."""
    return any(not isinstance(a, (exp.Max, exp.Min)) and not isinstance(a.this, exp.Distinct) for a in node.find_all(exp.AggFunc))


def expand(sql: str, db: Database) -> tuple[str, list[str]]:
    """(the SQL with the formulas, their names). SafeError has a text for the model when it uses a formula in a wrong way."""
    if not _CALL.search(sql) or not cat.metrics(db.catalog):
        return sql, []
    metrics = {name.lower(): (name, entry) for name, entry in cat.metrics(db.catalog).items()}
    dialect = DIALECTS[db.dialect]
    try:
        tree, tokens = sqlglot.parse_one(sql, dialect=dialect), sqlglot.tokenize(sql, dialect=dialect)
        scopes = traverse_scope(tree)
    except (SqlglotError, RecursionError):
        raise SafeError("our code cannot read the SQL around METRIC(name). Check the parentheses, or write the query in a simpler way") from None
    place = {token.start: i for i, token in enumerate(tokens)}
    parts: list[tuple[int, int, str]] = []
    used: list[str] = []
    checks: dict[tuple[int, str], tuple[str, str]] = {}  # (number of the SELECT, table): (its alias, the name of a formula)
    for number, scope in enumerate(scopes):
        for call in scope.find_all(exp.Anonymous):
            if call.name.upper() != "METRIC":
                continue
            column = call.expressions[0] if len(call.expressions) == 1 else None
            if not isinstance(column, exp.Column) or column.table:
                raise SafeError("write METRIC(name) with one name, without quotes and without a table")
            if column.name.lower() not in metrics:
                raise SafeError(f"no formula has the name {column.name}. The names are: {', '.join(sorted(cat.metrics(db.catalog)))}")
            name, entry = metrics[column.name.lower()]
            if isinstance(call.parent, (exp.Window, exp.Filter)):
                raise SafeError(f"METRIC({name}) cannot have OVER or FILTER after it. Calculate it in its own WITH, with the condition in WHERE")
            aliases = _aliases(scope, dialect)
            for table in needs(entry, dialect):
                if table not in aliases:
                    raise SafeError(f"METRIC({name}) needs the table {table} in the FROM of its own SELECT, not inside a subquery")
                if len(aliases[table]) > 1:
                    raise SafeError(f"METRIC({name}) cannot choose: {table} is there two times. Calculate METRIC({name}) in its own WITH")
            formula = _with_aliases(entry["sql"], {t: names[0] for t, names in aliases.items()}, dialect)
            i = place[column.this.meta["start"]]
            parts.append((tokens[i - 2].start, tokens[i + 1].end + 1, f"({formula})"))
            used.append(name)
            around = call.find_ancestor(exp.AggFunc, exp.Query)
            total = around.copy() if isinstance(around, exp.AggFunc) else _formula(name, entry, dialect)
            if _changes_when_repeated(total):
                rows_of = entry["rows_of"].lower()
                checks[number, rows_of] = aliases[rows_of][0], name
    done = _splice(sql, parts)
    if checks:
        after = traverse_scope(sqlglot.parse_one(done, dialect=dialect))  # the same SELECTs: a formula has no subquery
        for (number, table), (alias, name) in checks.items():
            if _repeated(after[number], table, alias, name, db):
                raise SafeError(f"METRIC({name}) counts a row of {table} more than one time, because a join repeats it. "
                                f"Calculate METRIC({name}) first in its own WITH, without this join, and then join the result")
    return done, list(dict.fromkeys(used))


def _repeated(scope: Scope, table: str, alias: str, name: str, db: Database) -> bool:
    """Is a row of this table two times in one group of the SELECT? When the check is too slow, the query runs, and the log says it."""
    dialect = DIALECTS[db.dialect]
    group = scope.expression.args.get("group")
    here = {alias.lower() for alias in scope.sources}
    outside = any(c.table and c.table.lower() not in here for c in scope.columns)  # the check runs this SELECT alone
    if outside or group and (group.find(exp.Rollup, exp.Cube, exp.GroupingSets) or any(v for k, v in group.args.items() if k != "expressions")):
        raise SafeError(f"our code cannot check METRIC({name}) here. Calculate it in its own WITH, with GROUP BY, and then join the result")
    try:
        query = _runnable(scope.expression)
        if group := query.args.get("group"):
            group.set("expressions", [_grouped(e, scope, db) for e in group.expressions])
        for part in ("having", "order", "limit", "offset", "distinct", "windows"):
            query.set(part, None)
        real = next(t for t in db.columns() if t.lower() == table)
        columns = " || '|' || ".join(f"CAST({alias}.{exp.to_identifier(c, quoted=True).sql(dialect)} AS TEXT)" for c in sorted(db.primary_key(real)))
        # the count is also in the list: SQLite accepts HAVING without a group only in a query with an aggregate
        query.set("expressions", [sqlglot.parse_one("count(*)", dialect=dialect)])
        query.set("having", exp.Having(this=sqlglot.parse_one(f"count({columns}) > count(DISTINCT {columns})", dialect=dialect)))
        return bool(db.fetch(query.limit(1).sql(dialect), 1, timeout=CHECK_SECONDS)[1])
    except (SqlglotError, QueryError, NoPicture, IndexError, ValueError, RecursionError) as e:
        log.warning("no check for repeated rows of METRIC(%s): %s", name, type(e).__name__)
        return False


def _grouped(key: exp.Expr, scope: Scope, db: Database) -> exp.Expr:
    """GROUP BY 1 and GROUP BY alias mean an expression of the SELECT list, and the check has another list."""
    listed = scope.expression.expressions
    if isinstance(key, exp.Literal) and not key.is_string:
        return listed[int(key.name) - 1].unalias().copy()
    if isinstance(key, exp.Column) and not key.table:
        columns = {t.lower(): {c.lower() for c in found} for t, found in db.columns().items()}
        for source in scope.sources.values():  # a column of a table is stronger than an alias
            inner = source.expression if isinstance(source, Scope) else None
            names = {n.lower() for n in inner.named_selects} if isinstance(inner, exp.Query) else columns.get(getattr(source, "name", "").lower(), set())
            if key.name.lower() in names:
                return key.copy()
        return next((e.this.copy() for e in listed if isinstance(e, exp.Alias) and e.alias.lower() == key.name.lower()), key.copy())
    return key.copy()
