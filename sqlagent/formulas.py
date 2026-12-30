"""The model writes METRIC(net_revenue), and this code puts the formula of the catalog into the SQL.

The company approves each formula one time, so an answer cannot use another one. The code also refuses a query that counts a row two times:
the formula names the table that it adds up, and a join can repeat the rows of this table. A query that we cannot check is refused too.
"""
import re
from collections.abc import Iterator

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from sqlagent import catalog as cat
from sqlagent.db import Database, QueryError, SafeError
from sqlagent.path import NoPicture, _runnable
from sqlagent.sources import DIALECTS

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


def check(db: Database, listed: set[str] | None) -> dict[str, dict]:
    """At the start: each formula is one expression on open columns, and the database can read it.
    The result has the formulas that this database can use: `listed` has the only tables that the agent may see, in lower case."""
    usable = {}
    dialect = DIALECTS[db.dialect]
    columns = {t.lower(): {c.lower() for c in found} for t, found in db.columns().items()}
    real = {t.lower(): t for t in db.columns()}
    for name, entry in cat.metrics(db.catalog).items():
        try:
            readable = _name_of(sqlglot.parse_one(f"SELECT METRIC({name})", dialect=dialect).expressions[0])
        except SqlglotError:
            readable = ""
        if not readable:
            raise ValueError(f"the name {name} of a formula is a word of SQL")
        found = _formula(name, entry, dialect)
        if listed is not None and not listed.issuperset(needs(entry, dialect)):
            continue
        usable[name] = entry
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
    return usable


def _name_of(call: exp.Expr) -> str:
    """The name in METRIC(name), or nothing when it is written in another way."""
    column = call.expressions[0] if len(call.expressions) == 1 else None
    return column.name if isinstance(column, exp.Column) and not column.table and isinstance(column.this, exp.Identifier) else ""


def listing(db: Database) -> str:
    """What the model reads about the formulas. It does not see a formula, so it cannot copy one and change it."""
    lines = []
    for name, entry in db.metrics.items():
        meaning = "; ".join(filter(None, [", ".join(entry.get("names", [])), entry.get("unit", "")]))
        note = " ".join(entry["note"].split())
        lines.append(f"- METRIC({name}): {f'{meaning}. ' if meaning else ''}{note} Needs in the same FROM: {', '.join(needs(entry, DIALECTS[db.dialect]))}\n")
    return ("<formulas>\nWrite METRIC(name) in the SQL for each of these terms, also inside a larger calculation. Our code replaces it with the "
            f"approved formula. Never write such a formula yourself.\n{''.join(lines)}</formulas>\n") if lines else ""


def shown(db: Database, names: list[str]) -> list[dict]:
    """What the person reads about the formulas of an answer."""
    found = db.metrics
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


def _totals(node: exp.Expr) -> list[exp.Expr]:
    """The calculations that a repeated row makes wrong. The highest value and a number of different values stay right."""
    found = node.find_all(exp.AggFunc, exp.Anonymous)  # sqlglot does not know total() of SQLite
    return [f for f in found if (f.name.upper() == "TOTAL" if isinstance(f, exp.Anonymous)
                                 else not isinstance(f, (exp.Max, exp.Min)) and not isinstance(f.this, exp.Distinct))]


def expand(sql: str, db: Database) -> tuple[str, list[str]]:
    """(the SQL with the formulas, their names). SafeError has a text for the model when it uses a formula in a wrong way."""
    if not _CALL.search(sql) or not db.metrics:
        return sql, []
    metrics = {name.lower(): (name, entry) for name, entry in db.metrics.items()}
    dialect = DIALECTS[db.dialect]
    unread = SafeError("our code cannot read the SQL around METRIC(name). Check the parentheses, or write the query in a simpler way")
    try:
        tokens = sqlglot.tokenize(sql, dialect=dialect)
        scopes = traverse_scope(sqlglot.parse_one(sql, dialect=dialect))
    except (SqlglotError, RecursionError):
        raise unread from None
    place = {token.start: i for i, token in enumerate(tokens)}
    parts: list[tuple[int, int, str]] = []
    used: list[str] = []
    checks: dict[tuple[int, str], tuple[str, str]] = {}  # (number of the SELECT, table): (its alias, the name of a formula)
    holds: set[int] = set()  # the numbers of the SELECTs that give the result of a formula to another one
    for number, scope in enumerate(scopes):
        for call in scope.find_all(exp.Anonymous):
            if call.name.upper() != "METRIC":
                continue
            if not (said := _name_of(call)):
                raise SafeError("write METRIC(name) with one name, without quotes and without a table")
            if said.lower() not in metrics:
                raise SafeError(f"no formula has the name {said}. The names are: {', '.join(sorted(db.metrics))}")
            name, entry = metrics[said.lower()]
            if isinstance(call.parent, (exp.Window, exp.Filter)):
                raise SafeError(f"METRIC({name}) cannot have OVER or FILTER after it. Calculate it in its own WITH, with the condition in WHERE")
            aliases = _aliases(scope, dialect)
            for table in needs(entry, dialect):
                if table not in aliases:
                    raise SafeError(f"METRIC({name}) needs the table {table} in the FROM of its own SELECT, not inside a subquery")
                if len(aliases[table]) > 1:
                    raise SafeError(f"METRIC({name}) cannot choose: {table} is there two times. Calculate METRIC({name}) in its own WITH")
            formula = _with_aliases(entry["sql"], {t: names[0] for t, names in aliases.items()}, dialect)
            i = place[call.expressions[0].this.meta["start"]]
            parts.append((tokens[i - 2].start, tokens[i + 1].end + 1, f"({formula})"))
            used.append(name)
            holds.add(number)
            parsed = _formula(name, entry, dialect)
            around = call.find_ancestor(exp.AggFunc, exp.Query, exp.Anonymous)
            inside = around if isinstance(around, (exp.AggFunc, exp.Anonymous)) else None
            if inside or _totals(parsed):
                check = bool(_totals(inside.copy() if inside else parsed))
            else:  # one value for each row: only a later SELECT can add them up
                check = not parsed.find(exp.AggFunc) and (scope.is_cte or scope.is_derived_table or scope.is_set_operation)
            if check:
                rows_of = entry["rows_of"].lower()
                checks[number, rows_of] = aliases[rows_of][0], name
    done = _splice(sql, parts)
    try:
        after = traverse_scope(sqlglot.parse_one(done, dialect=dialect))  # the same SELECTs: a formula has no subquery
    except (SqlglotError, RecursionError):
        raise unread from None
    for (number, table), (alias, name) in checks.items():
        real = next(t for t in db.columns() if t.lower() == table)
        columns = " || '|' || ".join(f"CAST({alias}.{exp.to_identifier(c, quoted=True).sql(dialect)} AS TEXT)" for c in sorted(db.primary_key(real)))
        if _repeated(after[number], columns, done, f"METRIC({name})", db):
            raise SafeError(f"METRIC({name}) counts a row of {table} more than one time, because a join repeats it. "
                            f"Calculate METRIC({name}) first in its own WITH, without this join, and then join the result")
    _check_later(after, holds, done, db)
    return done, list(dict.fromkeys(used))


def _check_later(scopes: list[Scope], holds: set[int], sql: str, db: Database) -> None:
    """A SELECT can add up the result of a formula from a WITH part, and a join can repeat this result."""
    results = {id(scopes[n].expression) for n in holds}
    for scope in scopes:
        for alias, (_, source) in scope.selected_sources.items():
            if not isinstance(source, Scope) or not any(id(q) in results for q in source.expression.find_all(exp.Query)):
                continue
            results.add(id(scope.expression))  # it can give the result to the next one
            names = {n.lower() for n in source.expression.named_selects} if isinstance(source.expression, exp.Query) else set()
            adds = any(c.table.lower() == alias.lower() if c.table else c.name.lower() in names or "*" in names
                       for total in _totals(scope.expression) for c in total.find_all(exp.Column))
            if adds and scope.expression.args.get("joins") and _repeated(scope, alias, sql, "the result of METRIC", db, number_rows=True):
                raise SafeError(f"the query adds up a result of METRIC more than one time, because a join repeats the rows of {alias}. "
                                "Add it up before this join, or join only rows that are there one time")


def _repeated(scope: Scope, key: str, sql: str, what: str, db: Database, number_rows: bool = False) -> bool:
    """Is one key two times in a group of this SELECT? With `number_rows`, the key is the alias of a WITH part or a subquery.
    Its rows have no key, so the check gives them a number."""
    dialect = DIALECTS[db.dialect]
    try:
        query = _runnable(scope.expression)
        for part in ("having", "order", "limit", "offset", "distinct", "windows"):
            query.set(part, None)
        # GROUP BY 1 and aliases point into the SELECT list, so it stays. Without groups, a column next to count(*) is an error on PostgreSQL.
        grouped = query.args.get("group") or any(not isinstance(a.find_ancestor(exp.Window, exp.Query), exp.Window)
                                                 for e in query.expressions for a in e.find_all(exp.AggFunc) if a.find_ancestor(exp.Query) is query)
        query.set("expressions", [*(query.expressions if grouped else []), sqlglot.parse_one("count(*)", dialect=dialect)])
        if number_rows:
            old = next(s.this for s in (query.args["from_"], *query.args.get("joins", [])) if s.this.alias_or_name == key)
            alias = (old.args["alias"].this if old.args.get("alias") else old.this).sql(dialect)
            old.replace(sqlglot.parse_one(f"SELECT 1 FROM (SELECT *, row_number() OVER () AS metric_row FROM {old.sql(dialect)}) AS {alias}",
                                          dialect=dialect).args["from_"].this)
            key = f"{alias}.metric_row"
        query.set("having", exp.Having(this=sqlglot.parse_one(f"count({key}) > count(DISTINCT {key})", dialect=dialect)))
        return bool(db.fetch(query.limit(1).sql(dialect), 1)[1])
    except (SqlglotError, QueryError, NoPicture, StopIteration, RecursionError):
        if not db.can_read(sql):  # the query itself is wrong: the database will say it in a better way
            return False
    raise SafeError(f"our code cannot check {what} here, or the check is too slow. Calculate it in its own WITH, with GROUP BY, and then join the result")
