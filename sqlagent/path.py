"""The path of the data from the tables to the answer: sample rows, joins, filters, groups and the result, with row counts.

A parser cuts the SQL into blocks, one for each SELECT, also for a SELECT inside another one. The program then runs the
beginning of each block, so each number and each row comes from the database. The model does not write any of it.
The last block must give the real result. If it does not, there is no picture.
"""
import re
import time
from collections import Counter

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from sqlagent.db import Database, QueryError
from sqlagent.sources import DIALECTS

BUDGET = 3.0  # seconds for all queries of one picture; a count that comes too late is left out
SAMPLE = 5  # rows of a result
JOINED = 4  # rows before the groups
REMOVED = 2  # rows that the filter removed
FIRST = 50  # rows of the real result that the page gets
MAX_COLUMNS = 6  # of one table
MAX_BLOCKS = 12
SIMPLE = re.compile(r"[A-Za-z_]\w*\Z")
LATER = ("having", "order", "limit", "offset", "distinct")  # what SQL does after the groups


class NoPicture(Exception):
    pass


class _Reader:
    def __init__(self, db: Database):
        self.db = db
        self.dialect = DIALECTS.get(db.dialect, db.dialect.lower())
        self._end = time.monotonic() + BUDGET
        self._seen: dict[tuple[str, int], tuple[list[str], list[list]] | None] = {}

    def rows(self, query: exp.Expr, limit: int) -> tuple[list[str], list[list]] | None:
        """None when the query does not run or the time is over."""
        sql, left = query.sql(self.dialect), self._end - time.monotonic()
        if (sql, limit) not in self._seen:
            if left <= 0:
                return None
            try:
                self._seen[sql, limit] = self.db.fetch(sql, limit, timeout=left)
            except QueryError:
                self._seen[sql, limit] = None
        return self._seen[sql, limit]

    def count(self, query: exp.Query) -> int | None:
        ctes = query.args.get("with_")
        inner = query.copy()
        inner.set("with_", None)
        outer = exp.select(exp.Count(this=exp.Star())).from_(inner.subquery("counted"))
        if ctes:
            outer.set("with_", ctes.copy())
        found = self.rows(outer, 1)
        return found[1][0][0] if found else None


def _runnable(select: exp.Expr) -> exp.Query:
    """A copy that runs alone: it gets the WITH parts that it can see."""
    ctes: list[exp.Expr] = []
    recursive = False
    node: exp.Expr | None = select
    while node is not None:
        above = node.args.get("with_")
        if above:
            inside = select.find_ancestor(exp.CTE)
            while inside is not None and inside.parent is not above:
                inside = inside.find_ancestor(exp.CTE)
            seen = above.expressions[:above.expressions.index(inside)] if inside is not None else above.expressions
            ctes = [*seen, *ctes]
            recursive |= bool(above.args.get("recursive"))
        node = node.parent
    if not isinstance(select, exp.Query):
        raise NoPicture
    out = select.copy()
    out.set("with_", exp.With(expressions=[c.copy() for c in ctes], recursive=recursive) if ctes else None)
    return out


def _without(query: exp.Query, *parts: str) -> exp.Query:
    out = query.copy()
    for part in parts:
        out.set(part, None)
    return out


def _not(condition: exp.Expr) -> exp.Expr:
    """The rows that a filter removes. NOT is not enough, because the condition can be NULL."""
    zero, one = exp.Literal.number(0), exp.Literal.number(1)
    return exp.EQ(this=exp.case().when(condition.copy(), zero).else_(one), expression=one.copy())


class _Drawing:
    def __init__(self, tree: exp.Query, db: Database):
        self.db, self.read = db, _Reader(db)
        self.scopes: list[Scope] = traverse_scope(tree)
        if not self.scopes or len(self.scopes) > MAX_BLOCKS:
            raise NoPicture
        self.number = {id(s.expression): i for i, s in enumerate(self.scopes, 1)}
        self.real = {t.lower(): t for t in db.columns()}
        self.names = {t.lower(): {c.lower(): c for c in columns} for t, columns in db.columns().items()}

    def name_of(self, source: exp.Table | Scope, alias: str) -> str:
        if isinstance(source, exp.Table):
            return self.real.get(source.name.lower(), source.name) or alias
        parent = source.expression.parent
        return parent.alias if isinstance(parent, exp.CTE) else alias

    def text(self, node: exp.Expr, scope: Scope) -> str:
        """SQL for a person: real table names, no quotes that are not necessary, and "part 2" for another block."""
        read = {alias for alias, _ in scope.references}
        names = [self.name_of(s, alias) for alias, s in scope.sources.items() if alias in read]

        def change(n: exp.Expr) -> exp.Expr:
            if id(n) in self.number or isinstance(n, exp.Subquery) and id(n.this) in self.number:
                return exp.Var(this=f"[part {self.number[id(n if id(n) in self.number else n.this)]}]")
            if isinstance(n, exp.Column):
                source, outer = scope.sources.get(n.table), scope.parent
                while source is None and outer is not None:  # the column belongs to a block around this one
                    source, outer = outer.sources.get(n.table), outer.parent
                name, table, table_is_outside = n.name, n.table, bool(scope.parent and scope.external_columns)
                if isinstance(source, exp.Table):
                    name = self.names.get(source.name.lower(), {}).get(name.lower(), name)
                if source is not None and names.count(self.name_of(source, table)) == (n.table in read):
                    table = self.name_of(source, table)
                return exp.column(exp.to_identifier(name, quoted=not SIMPLE.match(name)),
                                  exp.to_identifier(table, quoted=not SIMPLE.match(table)) if table and (len(read) > 1 or table_is_outside) else None)
            return n

        return self._walk(node, change).sql(self.read.dialect)

    @staticmethod
    def _walk(node: exp.Expr, change) -> exp.Expr:
        """Like transform(), but `change` sees the original nodes, because the numbers belong to them."""
        new = change(node)
        if new is not node:
            return new
        args: dict = {}
        for key, value in node.args.items():
            if isinstance(value, list):
                args[key] = [_Drawing._walk(v, change) if isinstance(v, exp.Expr) else v for v in value]
            else:
                args[key] = _Drawing._walk(value, change) if isinstance(value, exp.Expr) else value
        return type(node)(**args)

    def block(self, scope: Scope) -> dict:
        node = scope.expression
        number = self.number[id(node)]
        parent = node.parent
        name = parent.alias if isinstance(parent, (exp.CTE, exp.Subquery)) else ""
        out: dict = {"id": number, "name": name, "tables": [], "steps": [], "columns": [], "rows": [], "count": None, "links": [], "to": [], "removed": 0, "groups": None, "sorted": None, "select": [],
                     "each_row": self.depends_on_outside(scope), "kind": "select"}
        if isinstance(node, exp.SetOperation):
            sides = [s for s in (node.left, node.right)]
            out["kind"] = "union"
            out["parts"] = [self.number.get(id(s.unnest()), 0) for s in sides]
            out["steps"] = [{"op": type(node).__name__.lower(), "text": "", "rows": None}]
        elif not isinstance(node, exp.Select):
            raise NoPicture
        if not out["each_row"]:
            query = _runnable(node)
            self.result(out, query, scope)
            if isinstance(node, exp.SetOperation):
                out["steps"][0]["rows"] = self.read.count(_without(query, "order", "limit", "offset"))
        if isinstance(node, exp.Select):
            self.steps(out, scope, None if out["each_row"] else _runnable(node))
        elif not out["each_row"]:
            self.last_steps(out, scope)
        return out

    def depends_on_outside(self, scope: Scope) -> bool:
        s: Scope | None = scope
        while s is not None:
            if s.external_columns and not s.is_root:
                return True
            s = s.parent
        return False

    def result(self, out: dict, query: exp.Query, scope: Scope) -> None:
        found = self.read.rows(query, FIRST)
        if found:
            out["columns"], out["rows"] = list(found[0]), found[1][:SAMPLE]
            selects = scope.expression.selects if isinstance(scope.expression, exp.Query) else []
            for i, s in enumerate(selects[:len(out["columns"])]):  # an expression without a name gets its text as a name
                if re.fullmatch(r"_col_\d+", out["columns"][i]):
                    out["columns"][i] = self.text(s.unalias(), scope)
        out["count"] = len(found[1]) if found and len(found[1]) < FIRST else self.read.count(query)

    def last_steps(self, out: dict, scope: Scope) -> None:
        node = scope.expression
        if order := node.args.get("order"):
            out["steps"].append({"op": "sort", "text": ", ".join(self.text(o, scope) for o in order.expressions), "rows": None})
        if limit := node.args.get("limit"):
            offset = node.args.get("offset")
            text = self.text(limit.expression, scope) if limit.expression is not None else ""
            out["steps"].append({"op": "limit", "text": text + (f" OFFSET {self.text(offset.expression, scope)}" if offset else ""),
                                 "rows": out["count"]})

    def steps(self, out: dict, scope: Scope, query: exp.Query | None) -> None:
        node = scope.expression
        joins = node.args.get("joins") or []
        where, group, having = (node.args.get(k) for k in ("where", "group", "having"))
        plain = _without(query, "group", "order", "limit", "offset", "distinct", "having", "windows", "qualify") if query else None

        def count_from(joined: int, filtered: bool) -> int | None:
            if plain is None:
                return None
            q = plain.copy()
            q.set("expressions", [exp.alias_(exp.Literal.number(1), "one")])
            q.set("joins", [j.copy() for j in joins[:joined]])
            if not filtered:
                q.set("where", None)
            return self.read.count(q)

        for alias, source in scope.sources.items():
            if alias not in {n for n, _ in scope.references}:
                continue
            used = list(dict.fromkeys(c.name for c in scope.columns if c.table == alias))[:MAX_COLUMNS]
            if isinstance(source, exp.Table):
                known = self.names.get(source.name.lower(), {})
                stored = source.name.lower() in self.real
                count = self.read.count(exp.select(exp.alias_(exp.Literal.number(1), "one")).from_(source.copy())) if stored and query else None
                out["tables"].append({"name": self.name_of(source, alias), "alias": alias, "part": 0, "rows": count,
                                      "columns": [known.get(c.lower(), c) for c in used], "sample": [], "_columns": used})
            else:
                out["tables"].append({"name": self.name_of(source, alias), "alias": alias, "part": self.number[id(source.expression)], "rows": None,
                                      "columns": used, "sample": [], "_columns": used})

        for i, join in enumerate(joins, 1):
            on = join.args.get("on")
            if on is None and not join.args.get("using"):  # the filter has the condition; the product of two tables can be huge
                continue
            text = self.text(on, scope) if on is not None else ", ".join(c.name for c in join.args["using"])
            out["steps"].append({"op": "left join" if join.side == "LEFT" else "join", "tables": i + 1, "text": text, "rows": count_from(i, False)})
        if where:
            parts = where.this.flatten() if isinstance(where.this, exp.And) else [where.this]
            out["steps"].append({"op": "filter", "text": " AND ".join(self.text(p, scope) for p in parts), "rows": count_from(len(joins), True)})
        calculations = list(dict.fromkeys(self.text(a, scope) for a in self.own(node, exp.AggFunc) if not self.window(a)))
        if group or calculations:
            keys = ", ".join(self.text(g, scope) for g in group.expressions) if group else ""
            rows = self.read.count(_without(query, *LATER)) if query and group else (1 if query else None)
            out["steps"].append({"op": "group" if group else "calculate", "text": keys, "calculations": calculations, "rows": rows})
        if having:
            rows = self.read.count(_without(query, *(p for p in LATER if p != "having"))) if query else None
            out["steps"].append({"op": "filter groups", "text": self.text(having.this, scope), "rows": rows})
        if node.args.get("distinct"):
            out["steps"].append({"op": "distinct", "text": "", "rows": self.read.count(_without(query, "order", "limit", "offset")) if query else None})
        self.last_steps(out, scope)
        reads = {"join": [j for j in joins if j.args.get("on") is not None or j.args.get("using")], "filter": [where],
                 "group": [group], "sort": [node.args.get("order")],
                 "filter groups": [having]}
        reads["left join"] = reads["join"]
        matched = 0
        for step in out["steps"]:
            expressions = reads.get(step["op"], [])
            if "join" in step["op"]:
                expressions, matched = [expressions[matched].args.get("on")], matched + 1
            if step["op"] in ("group", "calculate"):
                expressions = [*expressions, *(a for a in self.own(node, exp.AggFunc) if not self.window(a))]
            step["uses"] = self.uses(out, [e for e in expressions if e is not None])
        out["select"] = self.uses(out, node.expressions)
        if query is not None:
            self.sample(out, scope, query, plain, bool(group), bool(calculations))
            if group and not node.args.get("distinct"):
                self.groups(out, scope, query)
        for table in out["tables"]:
            del table["_columns"]

    def uses(self, out: dict, expressions: list) -> list[list[int]]:
        """The columns that a step reads: the number of the table, and the number of the column in it."""
        names = {(c.table, c.name) for e in expressions for c in e.find_all(exp.Column)}
        return [[i, j] for i, t in enumerate(out["tables"]) for j, c in enumerate(t["_columns"]) if (t["alias"], c) in names]

    def own(self, node: exp.Expr, kind: type) -> list:
        """The nodes of this block, without the blocks inside it."""
        found: list = []

        def visit(n: exp.Expr) -> None:
            if isinstance(n, kind):
                found.append(n)
                return
            for child in n.iter_expressions():
                if id(child) not in self.number:
                    visit(child)
        for key in ("expressions", "having", "order"):
            value = node.args.get(key)
            for v in value if isinstance(value, list) else [value] if value else []:
                visit(v)
        return found

    @staticmethod
    def window(node: exp.Expr) -> bool:
        return isinstance(node.parent, exp.Window) or node.find_ancestor(exp.Window, exp.Select).__class__ is exp.Window

    def groups(self, out: dict, scope: Scope, query: exp.Query) -> None:
        """The table after GROUP BY, and the same table after ORDER BY: the keys and the calculations, also those that are not in the answer."""
        node = scope.expression
        found: list = list(dict.fromkeys([*node.args["group"].expressions, *(a for a in self.own(node, exp.AggFunc) if not self.window(a))]))
        extra = [exp.alias_(e.copy(), f"pick_{i}", quoted=True) for i, e in enumerate(found)]

        def read(source: exp.Query, limit: int, keep_select: bool) -> list[list]:
            q = source.copy()
            width = len(q.selects) if keep_select else 0  # ORDER BY can use a name from the SELECT list
            q.set("expressions", [*(q.expressions if keep_select else []), *extra])
            got = self.read.rows(q, limit)
            return [r[width:] for r in got[1]] if got else []

        best = read(query, SAMPLE, True)
        if len(best) != len(out["rows"]):  # the picture would have a wrong line
            return
        some = read(_without(query, *(p for p in LATER if p != "having")), SAMPLE, False)
        shown = [*some, *(r for r in best[:2] if r not in some)]
        while len(shown) > SAMPLE:
            shown.remove(next(r for r in reversed(shown) if r not in best[:2]))
        removed: list[list] = []
        if having := query.args.get("having"):
            q = _without(query, *LATER)
            q.set("having", exp.Having(this=_not(having.this)))
            removed = read(q, REMOVED, False)
        of: list[int | None] = []
        for to in out["to"]:
            of.append(shown.index(best[to]) if to is not None and best[to] in shown else None)
        columns = [self.text(e, scope) for e in found]
        out["groups"] = {"columns": columns, "rows": shown + removed, "removed": len(removed), "of": of,
                         "to": [best.index(r) if r in best else None for r in shown] + [None] * len(removed)}
        if query.args.get("order"):
            ordered = read(_without(query, "limit", "offset"), SAMPLE, True)
            out["sorted"] = {"columns": columns, "rows": ordered, "to": [best.index(r) if r in best else None for r in ordered],
                             "of": [ordered.index(r) if r in ordered else None for r in shown] + [None] * len(removed)}

    def columns_of(self, table: dict, scope: Scope) -> exp.Select:
        """All rows of one table, or of the part that it comes from, with the columns that the block uses."""
        source = scope.sources[table["alias"]]
        columns = [exp.column(c, quoted=True) for c in table["_columns"]]
        if isinstance(source, exp.Table):
            return exp.select(*columns).from_(source.copy())
        part = _runnable(source.expression)
        out = exp.select(*columns).from_(_without(part, "with_").subquery("source"))
        out.set("with_", part.args.get("with_"))
        return out

    def is_key(self, table: dict, scope: Scope) -> bool:
        """Two sample rows with the same values are the same row only when no two rows of the table have the same values."""
        rows = self.columns_of(table, scope)
        total = self.read.count(rows)
        return total is not None and total == self.read.count(rows.distinct())

    def sample(self, out: dict, scope: Scope, query: exp.Query, plain: exp.Query | None, grouped: bool, calculated: bool) -> None:
        """Rows that go into the first rows of the answer, with the columns of each table next to each other."""
        picked = [(t, c) for t in out["tables"] for c in t["_columns"]]
        if not picked or plain is None:
            return
        extra = [exp.alias_(exp.column(c, t["alias"], quoted=True), f"pick_{i}", quoted=True) for i, (t, c) in enumerate(picked)]
        found: list[list] = []
        to: list[int | None] = []  # the row of the answer that each sample row goes into
        if not grouped and not calculated and not query.args.get("distinct"):
            q = query.copy()
            width = len(q.selects)
            q.set("expressions", [*q.expressions, *extra])
            if got := self.read.rows(q, JOINED):
                found = [r[width:] for r in got[1]]
                to = [i if r[:width] == a else None for i, (r, a) in enumerate(zip(got[1], out["rows"], strict=False))]
        else:
            q = plain.copy()
            q.set("expressions", extra)
            if grouped and not query.args.get("distinct"):
                keys = [g.copy() for g in query.args["group"].expressions]
                top = query.copy()
                width = len(top.selects)
                top.set("expressions", [*top.expressions, *(exp.alias_(k, f"key_{i}", quoted=True) for i, k in enumerate(keys))])
                best = (self.read.rows(top, 2) or ([], []))[1]
                for i, (values, size) in enumerate(zip(best, (2, 2) if len(best) > 1 else (JOINED,), strict=False)):
                    one = q.copy()
                    for key, value in zip(keys, values[width:], strict=True):
                        one = one.where(exp.NullSafeEQ(this=key.copy(), expression=exp.convert(value)), copy=False)
                    if got := self.read.rows(one, size):
                        found += got[1]
                        to += [i if out["rows"][i:i + 1] == [values[:width]] else None] * len(got[1])
            if not found and (got := self.read.rows(q, JOINED)):
                found = got[1]
                to = [0 if calculated and not grouped and len(out["rows"]) == 1 else None] * len(found)
        # without ON, the filter also removes each pair of rows that does not match: that says nothing
        if (where := plain.args.get("where")) and all(j.args.get("on") or j.args.get("using") for j in plain.args.get("joins") or []):
            q = plain.copy()
            q.set("expressions", extra)
            q.set("where", exp.Where(this=_not(where.this)))
            if got := self.read.rows(q, REMOVED):
                found = found + got[1]
                to += [None] * len(got[1])
                out["removed"] = len(got[1])
        out["to"] = to
        if not found:  # no row reaches the answer: show the first rows of each table, without links
            for table in out["tables"]:
                if table["_columns"]:
                    table["sample"] = (self.read.rows(self.columns_of(table, scope), 3) or ([], []))[1]
            return
        at = 0
        rows_of: list[list[int | None]] = []
        for table in out["tables"]:
            size = len(table["_columns"])
            rows = [r[at:at + size] for r in found] if size else []
            at += size
            different = list(dict.fromkeys(tuple(r) for r in rows))
            if len(different) < len(rows) and self.is_key(table, scope):  # one row of this table joins many rows
                table["sample"] = [list(r) for r in different]
                rows_of.append([different.index(tuple(r)) for r in rows])
            else:
                table["sample"] = rows
                rows_of.append([i if size else None for i in range(len(found))])
        out["links"] = [list(r) for r in zip(*rows_of, strict=True)]


def path(sql: str, db: Database, result: list[list] | None = None) -> dict | None:
    """The blocks of the SQL, the inner ones first. `result` has the first 50 rows of the real result, to check the last block."""
    dialect = DIALECTS.get(db.dialect, db.dialect.lower())
    schema: dict = db.columns()
    try:
        tree = qualify(sqlglot.parse_one(sql, dialect=dialect), dialect=dialect, schema=schema, validate_qualify_columns=False)
        if not isinstance(tree, exp.Query):
            return None
        drawing = _Drawing(tree, db)
        got = drawing.read.rows(tree, FIRST)
        if got is None or result is not None and not _same(got[1], result):
            return None
        return {"blocks": [drawing.block(s) for s in drawing.scopes]}
    except (SqlglotError, NoPicture, ValueError, RecursionError, KeyError):
        return None


def _same(a: list[list], b: list[list]) -> bool:
    """Without ORDER BY, the database can give the rows in another order."""
    return a == b or Counter(map(repr, a)) == Counter(map(repr, b))
