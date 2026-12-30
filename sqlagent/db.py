import logging
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import date, datetime
from datetime import time as dtime
from decimal import Decimal
from functools import partial
from itertools import islice, repeat
from pathlib import Path

import psycopg
import sqlglot
from sqlalchemy import (
    String,
    bindparam,
    cast,
    column,
    create_engine,
    distinct,
    event,
    func,
    inspect,
    make_url,
    select,
    table,
    text,
)
from sqlalchemy.engine.interfaces import ReflectedColumn
from sqlalchemy.engine.reflection import ObjectKind
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool
from sqlglot.errors import SqlglotError
from sqlglot.tokens import TokenType

from sqlagent import catalog as cat
from sqlagent.similar import similar

ROOT = Path(__file__).resolve().parent.parent
DB_DIR = ROOT / "data/minidev/MINIDEV/dev_databases"
QUESTIONS = ROOT / "data/minidev/MINIDEV/mini_dev_sqlite.json"
MAX_ROWS = 20
MAX_FETCHED = 50  # rows that a person sees
MAX_LOADED = 10_000  # rows that the agent and the web UI read from one query; only scoring reads them all
MAX_LINE = 300
MAX_RESULT = 10_000_000  # characters in the rows that a tool or the web UI holds
# One function call in SQLite does not stop at the time limit, and its time grows with the length of its values.
MAX_VALUE = 1_000_000  # bytes; https://sqlite.org/security.html gives this number
MAX_PATTERN = 1000  # bytes in a LIKE pattern
DIALECTS = {"sqlite": "SQLite", "postgresql": "PostgreSQL"}
# mode=ro stops writes to the database, but VACUUM INTO and ATTACH can still create files elsewhere
_READ_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


# PostgreSQL shows the names of all tables to every login; this lists the columns that the login may read
_READABLE = """SELECT c.relname, a.attname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
WHERE pg_table_is_visible(c.oid) AND a.attnum > 0 AND NOT a.attisdropped
  AND has_column_privilege(c.oid, a.attnum, 'SELECT')"""

# True for a superuser, for replication (it reads the changes of every table), and for a login that can switch to one
_SERVER_RIGHTS = """SELECT bool_or(rolreplication OR has_function_privilege(oid, 'pg_catalog.pg_read_file(text)', 'EXECUTE'))
FROM pg_roles WHERE pg_has_role(oid, 'MEMBER')"""

# The schema of the table behind each masked view: the view reads it, and it has the same name. With two such tables, there is no key.
_BEHIND = """SELECT v.relname::text, min(n.nspname::text) FROM pg_class v JOIN pg_rewrite w ON w.ev_class = v.oid
JOIN pg_depend d ON d.classid = 'pg_rewrite'::regclass AND d.objid = w.oid AND d.refclassid = 'pg_class'::regclass
JOIN pg_class t ON t.oid = d.refobjid AND t.relname = v.relname JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE v.relkind IN ('v', 'm') AND t.relkind IN ('r', 'p') AND pg_table_is_visible(v.oid)
GROUP BY v.relname HAVING count(DISTINCT t.oid) = 1"""

# Tables that the login, or a role that it can switch to, can change. Everybody may "update" pg_settings, so the system schemas do not count.
_WRITABLE = """SELECT DISTINCT c.oid::regclass::text FROM pg_class c JOIN pg_roles r ON pg_has_role(r.oid, 'MEMBER')
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND c.relnamespace NOT IN ('pg_catalog'::regnamespace, 'information_schema'::regnamespace)
  AND (has_table_privilege(r.oid, c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE') OR has_any_column_privilege(r.oid, c.oid, 'INSERT, UPDATE'))
ORDER BY 1 LIMIT 3"""

# Finds a marked column that the login can read, also in another place: a table with the same name in another schema,
# a partition, a view that keeps the column name, or through a role that set_config('role', ...) can switch to.
_EXPOSED = text("""WITH RECURSIVE derived(child, parent) AS (
  SELECT inhrelid, inhparent FROM pg_inherits
  UNION SELECT r.ev_class, d.refobjid FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid
  WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
), family(oid, mark) AS (
  SELECT oid, relname::text FROM pg_class WHERE relname = ANY(:tables)
  UNION SELECT d.child, f.mark FROM derived d JOIN family f ON f.oid = d.parent
)
SELECT DISTINCT f.mark, a.attname, f.oid::regclass::text
FROM family f JOIN pg_attribute a ON a.attrelid = f.oid JOIN pg_roles r ON pg_has_role(r.oid, 'MEMBER')
WHERE a.attnum > 0 AND has_column_privilege(r.oid, f.oid, a.attnum, 'SELECT')""")

# Each column outside the system schemas that the login can read, also through a role that it can switch to. A partition has the
# name of its parent, which shows the same rows. The last value is false for a table that another schema hides: the catalog
# cannot name it.
_GRANTED = text("""SELECT DISTINCT p.relname, a.attname, c.oid::regclass::text, pg_table_is_visible(p.oid)
FROM pg_class c JOIN pg_class p ON p.oid = coalesce(pg_partition_root(c.oid), c.oid)
JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_roles r ON pg_has_role(r.oid, 'MEMBER')
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND a.attnum > 0 AND NOT a.attisdropped
  AND c.relnamespace NOT IN (SELECT oid FROM pg_namespace WHERE nspname IN ('pg_catalog', 'information_schema') OR nspname LIKE 'pg\\_toast%')
  AND has_schema_privilege(r.oid, c.relnamespace, 'USAGE') AND has_column_privilege(r.oid, c.oid, a.attnum, 'SELECT')""")

# Each function that a SELECT of the login can call and that reads with the rights of its owner. By default, everybody can call a new function.
_AS_OWNER = """SELECT DISTINCT f.oid::regprocedure::text FROM pg_proc f JOIN pg_roles r ON pg_has_role(r.oid, 'MEMBER')
WHERE f.prosecdef AND f.prokind <> 'p' AND f.prorettype NOT IN ('trigger'::regtype, 'event_trigger'::regtype)
  AND has_schema_privilege(r.oid, f.pronamespace, 'USAGE') AND has_function_privilege(r.oid, f.oid, 'EXECUTE')"""

# SQLite does not report the join columns of these two to the authorizer, so they could read a hidden column
_SILENT_JOIN = re.compile(r"\b(natural|using)\b", re.IGNORECASE)
# texts, quoted names and comments, as SQLite reads them: a word in them is not a join
_NOT_CODE = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|--[^\n]*|/\*.*?(?:\*/|\Z)""", re.DOTALL)
_JSON_ROWS = {"json_each", "json_tree"}


class QueryError(Exception):
    pass


class SafeError(QueryError):
    """Its text is fixed and holds no value, so the model can read it also with hidden rows."""


# PostgreSQL ends a line comment at \r and reads a comment in a comment, and SQLite does not. So a query that starts with one is refused.
_LEADING = re.compile(r"^\s*(?:(?:--[^\r\n]*\r?\n|/\*(?:(?!/\*|\*/).)*\*/)\s*)*\(*\s*(SELECT|WITH)\b", re.IGNORECASE | re.DOTALL)


def check_single_select(sql: str) -> None:
    """Server dialects run multi-statement strings (psycopg does), so only one SELECT/WITH may reach them."""
    body = sql.strip().rstrip(";").rstrip()
    if ";" in body:
        raise QueryError("only one statement is allowed")
    if not _LEADING.match(body):
        raise QueryError("only SELECT or WITH queries are allowed")


def keep_cents(sql: str) -> str:
    """The model writes CAST(x AS REAL). On PostgreSQL that has 4 bytes, so a sum of money loses its cents. DOUBLE PRECISION has 8, like REAL on SQLite."""
    try:
        tokens = sqlglot.tokenize(sql, dialect="postgres")
    except SqlglotError:
        return sql  # the database will say what is wrong
    ends = []
    opened: list[bool] = []  # for each open parenthesis: does it belong to CAST?
    for before, token, after in zip([None, *tokens], tokens, [*tokens[1:], None], strict=False):
        if token.token_type == TokenType.L_PAREN:
            opened.append(before is not None and before.text.upper() == "CAST")
        elif token.token_type == TokenType.R_PAREN and opened:
            opened.pop()
        elif token.token_type == TokenType.FLOAT and token.text.upper() in ("REAL", "FLOAT4") and before is not None and (
                before.token_type == TokenType.DCOLON
                or before.text.upper() == "AS" and opened and opened[-1] and after is not None and after.token_type in (TokenType.R_PAREN, TokenType.L_BRACKET)):
            ends.append((token.start, token.end + 1))
    for start, end in reversed(ends):
        sql = sql[:start] + "DOUBLE PRECISION" + sql[end:]
    return sql


def _normalize(url: str) -> str:
    # always name the driver: sources disagree on the default for postgresql://
    for plain, full in (("postgresql://", "postgresql+psycopg://"), ("postgres://", "postgresql+psycopg://")):
        if url.startswith(plain):
            return full + url[len(plain):]
    return url


def db_file(db_id: str) -> Path:
    path = DB_DIR / db_id / f"{db_id}.sqlite"
    if Path(db_id).name != db_id or not path.exists():  # a path would open any file, and nobody chose what is open in it
        known = sorted(p.name for p in DB_DIR.iterdir())
        raise SystemExit(f"unknown db '{db_id}'; choose from: {', '.join(known)}")
    return path


def _connect(db_path: Path | str) -> sqlite3.Connection:
    # as_uri() percent-encodes the space in "My Road"; mode=ro makes writes impossible
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.text_factory = lambda b: b.decode(errors="replace")  # some BIRD text is not UTF-8
    # without this, SQLite reads "a column that does not exist" as a text, and the query gives a wrong value
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
    return conn


def _clip(text: str) -> str:
    return text if len(text) <= MAX_LINE else text[:MAX_LINE] + "..."


def _plain(value):
    """Readable form for tool output; scoring keeps the raw values."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (date, datetime, dtime)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode(errors="replace")
    return value


def _shape(columns: list[str], rows: list[tuple], total: int) -> str:
    """What the model may know about a hidden result. An exact number of rows would be a value: SELECT ... LIMIT salary."""
    if not rows:
        return "(0 rows)"
    count = "1 row" if total == 1 else f"2 to {MAX_ROWS} rows" if total <= MAX_ROWS else f"more than {MAX_ROWS} rows"
    # the type of a value is a value too: CASE WHEN pay > 5000 THEN 1 END
    return f"{count}, the values are hidden. Columns: {'; '.join(columns)}"


def _line(row: tuple) -> str:
    return _clip(repr(tuple(_plain(v) for v in row)))


def _listing(rows: list[tuple], total: int) -> str:
    if not rows:
        return "(0 rows)"
    text = "\n".join(_line(r) for r in rows)
    if total > MAX_LOADED:
        text += f"\n... (more than {MAX_LOADED:,} rows)"
    elif total > MAX_ROWS:
        text += f"\n... ({total} rows total)"
    return text


def _read(source, limit: int | None, keep: int | None) -> tuple[list[tuple], int]:
    """Read at most `limit` rows. Hold the first `keep` of them, and only count the others."""
    rows = islice(source, limit)
    held: list[tuple] = []
    size = 0
    for row in islice(rows, keep):
        held.append(tuple(row))
        if limit is not None:  # scoring has no limit and needs every row
            size += sum(len(v if isinstance(v, (str, bytes)) else repr(v)) for v in row)
            if size > MAX_RESULT:
                raise QueryError("the result is too big; select fewer or shorter values")
    return held, len(held) + sum(1 for _ in rows)


def _pairs(columns) -> str:
    return ", ".join(sorted(f"{t}.{c}" for t, c in columns))


def _ascii_lower(name: str) -> str:
    """SQLite sees no difference between A and a, but it does between Ü and ü."""
    return name.encode().lower().decode()


def _real_names(listed: set[tuple[str, str]], real: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """The names in the database. Capital letters in the catalog do not count, but two names can differ only in them."""
    levels = (lambda t, c: (t, c)), (lambda t, c: (t, c.lower())), (lambda t, c: (t.lower(), c.lower()))
    names: list[dict[tuple[str, str], set[tuple[str, str]]]] = [{}, {}, {}]
    for name in real:
        for level, same in zip(levels, names, strict=True):
            same.setdefault(level(*name), set()).add(name)
    found = {name: next((same[key] for level, same in zip(levels, names, strict=True) if (key := level(*name)) in same), set()) for name in listed}
    if unknown := [name for name, same in found.items() if not same]:  # a typing error
        raise QueryError(f"open columns that do not exist: {_pairs(unknown)}")
    if unclear := [name for name, same in found.items() if len(same) > 1]:
        raise QueryError(f"two names differ only in capital letters; write the exact name in the catalog: {_pairs(unclear)}")
    return {name for same in found.values() for name in same}


def _type_name(col: ReflectedColumn) -> str:
    try:
        return str(col["type"]) or "ANY"
    except Exception:  # noqa: BLE001 - NullType (no declared type) cannot be rendered
        return "ANY"


class Database:
    def __init__(self, url: str, catalog: cat.Catalog | None = None, tables: list[str] | None = None,
                 timeout: float = 10.0, max_cost: float | None = None, *, _creator=None, _name: str | None = None):
        if url.startswith("sqlite"):  # a plain SQLAlchemy URL would open the file for writing, and create a missing one
            path = make_url(url).database or ""
            _creator, _name = lambda: _connect(path), _name or Path(path).stem
        if _creator is not None:  # opening a file is fast, so each query gets a new connection
            self.engine = create_engine("sqlite://", creator=_creator, poolclass=NullPool)
        elif make_url(url := _normalize(url)).get_backend_name() == "postgresql":
            # one connection stays open for each role and database, because a server allows only about 100 in total;
            # after five minutes a new one replaces it, so that a changed password or setting of the login arrives
            self.engine = create_engine(url, pool_pre_ping=True, pool_reset_on_return=None, pool_size=1, max_overflow=14, pool_recycle=300)
            event.listen(self.engine, "reset", self._clean)
        else:  # there is no read-only guard for other databases
            raise QueryError("only SQLite and PostgreSQL are supported")
        self.kind = self.engine.dialect.name
        self.dialect = DIALECTS[self.kind]
        self.name = _name or self.engine.url.database or self.kind
        self.catalog = catalog
        self.timeout = timeout
        self.max_cost = max_cost  # as PostgreSQL estimates it; there is no estimate on SQLite

        # reflect once: tool calls never touch the Inspector (thread-safe for parallel eval workers)
        insp = inspect(self.engine)
        self._private = cat.private_columns(catalog)
        self._shown_values = cat.shown_values(catalog)  # None: the model may see the rows
        self._open = cat.open_columns(catalog)  # None: everything is open but the private columns
        # on PostgreSQL the grants protect the data, so an open list can also name a view or a foreign table
        kind = ObjectKind.ANY if self.kind == "postgresql" and self._open is not None else ObjectKind.TABLE
        hidden = self._private or self._open is not None
        real = {(t, c["name"]) for (_, t), cols in insp.get_multi_columns(kind=kind).items() for c in cols} if hidden else set()
        if self._open is not None:
            self._open = _real_names(self._open, real)
        self.check_grants()
        names = insp.get_table_names() if self._open is None else sorted({t for t, _ in self._open})
        if tables is not None:
            wanted = {t.lower() for t in tables}
            if missing := wanted - {n.lower() for n in names} - {t.lower() for t, _ in real}:
                raise QueryError(f"tables that do not exist: {', '.join(sorted(missing))}")
            names = [n for n in names if n.lower() in wanted]
        self.table_names = sorted(names, key=str.lower)
        self._scope = {t.lower() for t in self.table_names} if tables is not None else None
        self._columns = {t: cols for (_, t), cols in insp.get_multi_columns(filter_names=self.table_names, kind=kind).items()}
        self._pks = {t: set(pk.get("constrained_columns") or [])
                     for (_, t), pk in insp.get_multi_pk_constraint(filter_names=self.table_names).items()}
        self._fks = {t: fks for (_, t), fks in insp.get_multi_foreign_keys(filter_names=self.table_names).items()}
        if unknown := self._private - {(t.lower(), c.lower()) for t, c in real}:  # a typing error would leave the real column open
            raise QueryError(f"private columns that do not exist: {_pairs(unknown)}")
        readable = set(self._rows(_READABLE)) if self.kind == "postgresql" else None

        def shown(t: str, c: str) -> bool:
            return ((t.lower(), c.lower()) not in self._private and (self._open is None or (t, c) in self._open)
                    and (readable is None or (t, c) in readable))

        self._columns = {t: [c for c in cols if shown(t, c["name"])] for t, cols in self._columns.items()}
        if self._shown_values is not None:
            self._shown_values = {name: values for (t, c), values in self._shown_values.items() if (name := self._one_column(t, c))}
        self.table_names = [t for t in self.table_names if self._columns.get(t)]
        self._columns = {t: self._columns[t] for t in self.table_names}  # the name of a closed table can be a secret too
        if self._open is not None and not self.table_names:
            raise QueryError("no open column: the catalog opens nothing that this login and this table list can read")
        behind = self._rows(_BEHIND) if self.kind == "postgresql" and self._open is not None else []
        for view, schema in behind:
            if view in self.table_names:
                key = insp.get_pk_constraint(view, schema=schema)["constrained_columns"]
                self._pks[view] = set(key) if all(shown(view, c) for c in key) else set()  # a part of a key is not a key
                self._fks[view] = insp.get_foreign_keys(view, schema=schema)
        in_map = {t.lower() for t in self.table_names}  # a join must not name a table or a column that is not in the map
        self._fks = {t: [fk for fk in fks if fk["referred_table"].lower() in in_map
                         and all(shown(t, c) for c in fk["constrained_columns"])
                         and all(shown(fk["referred_table"], c) for c in fk["referred_columns"] or [])]
                     for t, fks in self._fks.items()}
        # a view can hide a silent join, so no view is open on a database with hidden data
        self._hides = bool(self._private) or self._open is not None or self._scope is not None
        # SQLite reports a query that only counts rows as a read of the column "", so a closed column with this name closes the count
        nameless = {t for t, c in real if not c and self._open is not None and (t, c) not in self._open}
        self._countable = {_ascii_lower(t) for t in self.table_names if t not in nameless}
        self._map: dict | None = None
        self._formulas = ""
        self.metrics: dict[str, dict] = {}
        if cat.metrics(catalog):
            from sqlagent import formulas  # it needs this module
            self.metrics = formulas.check(self, self._scope)
            self._formulas = formulas.listing(self)

    def check_grants(self) -> None:
        """Refuse a login that can read too much. An admin can change a grant at any time, so each question starts with this."""
        if self.kind != "postgresql":
            return  # SQLite has no grants; the authorizer checks each query
        if self._rows(_SERVER_RIGHTS)[0][0]:
            raise QueryError("this login has rights on the server (superuser or replication); "
                             "use a login that has only SELECT grants")
        if tables := self._rows(_WRITABLE):
            raise QueryError(f"this login can change data: {', '.join(t for (t,) in tables)}; use a login that has only SELECT grants")
        if self._private:
            marked = {t for t, _ in self._private}
            names = [t for (t,) in self._rows("SELECT DISTINCT relname FROM pg_class") if t.lower() in marked]
            rows = self._rows(_EXPOSED.bindparams(tables=names))
            if exposed := {(where, c.lower()) for t, c, where in rows if (t.lower(), c.lower()) in self._private}:
                raise QueryError(f"this login can read private columns: {_pairs(exposed)}")
        if self._open is not None:
            more = {(where, c) for t, c, where, visible in self._rows(_GRANTED) if not visible or (t, c) not in self._open}
            if more:
                raise QueryError(f"this login can read columns that are not open: {_clip(_pairs(more))}")
            if functions := sorted(f for (f,) in self._rows(_AS_OWNER)):
                raise QueryError("this login can call functions that read with the rights of their owner (SECURITY DEFINER). "
                                 f"Revoke EXECUTE on them from PUBLIC and from the login: {_clip(', '.join(functions))}")

    @classmethod
    def sqlite(cls, path: Path | str, catalog: cat.Catalog | None = None, tables: list[str] | None = None,
               timeout: float = 10.0) -> "Database":
        path = Path(path)
        return cls("", catalog, tables, timeout, _creator=lambda: _connect(path), _name=path.stem)

    # --- execution -------------------------------------------------------------------------------

    @staticmethod
    def _clean(connection, _record, state) -> None:
        """A setting, a lock or a prepared statement that one query leaves must not reach the next question.
        If this fails, SQLAlchemy closes the connection."""
        connection.rollback()
        if not state.terminate_only:
            connection.autocommit = True  # DISCARD ALL does not run in a transaction
            connection.execute("DISCARD ALL")
            connection.autocommit = False

    @contextmanager
    def _guard(self, conn, deadline: float):
        if self.kind != "sqlite":
            yield
            return
        raw = conn.connection.driver_connection
        # sqlite3's own timeout only covers lock waits; the progress handler aborts a running query
        raw.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
        # not from the start of the program: a table or a view can be new
        now = dict(conn.exec_driver_sql("SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view')").all()) if self._hides else {}
        raw.set_authorizer(partial(self._authorize, {_ascii_lower(name): kind for name, kind in now.items()}))
        raw.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE)
        raw.setlimit(sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, MAX_PATTERN)
        try:
            yield
        finally:  # the Inspector needs PRAGMA, so the guard only lives around one query
            raw.set_progress_handler(None, 0)
            raw.set_authorizer(None)

    def _query(self, statement, limit: int | None = None,
               keep: int | None = None, timeout: float | None = None, explain: bool = False) -> tuple[list[str], list[tuple], int]:
        timeout = self.timeout if timeout is None else timeout
        if isinstance(statement, str):
            if self.kind != "sqlite":
                check_single_select(statement)  # SQLite has the authorizer and its driver runs one statement only
            elif self._hides and not _LEADING.match(statement):  # EXPLAIN shows the name of an index, also on a closed column
                raise QueryError("only SELECT or WITH queries are allowed")
            elif self._hides and _SILENT_JOIN.search(_NOT_CODE.sub(" ", statement)):
                raise QueryError("NATURAL JOIN and USING are not allowed on this database; use JOIN ... ON")
            if explain:
                # The planner of PostgreSQL runs functions such as table_to_xml(), and their error can repeat rows. PREPARE checks only names and types.
                statement = f"{'EXPLAIN' if self.kind == 'sqlite' else 'PREPARE only_check AS'} {statement}"
        deadline = time.monotonic() + timeout
        try:
            conn = self.engine.connect()
        except SQLAlchemyError as e:  # the text names the server and the login, and the web UI shows each tool output
            logging.getLogger(__name__).warning(e)
            raise QueryError("no connection to the database") from e
        try:
            with conn:
                if self.kind == "postgresql":
                    conn = conn.execution_options(postgresql_readonly=True)
                # never committed: a read-only transaction can call pg_notify(), which sends its message at commit
                with self._guard(conn, deadline):
                    if self.kind == "postgresql":
                        conn.exec_driver_sql(f"SET LOCAL statement_timeout = {max(1, int(timeout * 1000))}")
                    if isinstance(statement, str) and limit is not None and self.kind == "postgresql":
                        # execute() loads every row before the first one can be read; stream() stops the query on close
                        raw = conn.connection.driver_connection
                        assert isinstance(raw, psycopg.Connection)
                        if self.max_cost is not None:
                            self._check_cost(raw, statement, self.max_cost)
                        with raw.cursor() as cur, closing(cur.stream(statement, size=10)) as stream:  # type: ignore[type-var]
                            rows, total = _read(stream, limit, keep)
                            return [c.name for c in cur.description or []], rows, total
                    if isinstance(statement, str):
                        if self.engine.dialect.paramstyle in ("format", "pyformat"):
                            statement = statement.replace("%", "%%")  # a bare % in LIKE '%x%' would be a placeholder
                        # model SQL goes to the driver untouched: text() would read ':23' in '1:23' as a parameter
                        result = conn.exec_driver_sql(statement)
                    else:
                        result = conn.execute(statement)
                    if not result.returns_rows:  # PREPARE
                        return [], [], 0
                    rows, total = _read(result, limit, keep)
                    columns = list(result.keys())
                    result.close()
                    return columns, rows, total
        except (SQLAlchemyError, psycopg.Error) as e:
            error = getattr(e, "orig", None) or e
            message = str(error)
            if time.monotonic() > deadline or "statement timeout" in message:
                raise QueryError("timeout") from e
            no_grant = isinstance(error, psycopg.errors.InsufficientPrivilege)
            if (self._open is not None and (no_grant or "prohibited" in message or message == "not authorized")  # SQLite names the closed column
                    or self._shown_values is not None and no_grant):
                raise SafeError("a table or column in this query is not open; use only what describe_table shows. "
                                "SELECT * also reads the columns that are not open") from e
            hint = error.diag.message_hint if isinstance(error, psycopg.Error) else None
            if hint and self._open is not None and set(re.findall(r'\.([^".]+)"', hint)) - {c for _, c in self._open}:
                message = re.sub(r"\n[^\n]*" + re.escape(hint), "", message)  # it proposes a similar name, also of a closed column
            raise QueryError(message.strip()) from e

    @staticmethod
    def _check_cost(connection: psycopg.Connection, sql: str, limit: float) -> None:
        """The time limit stops a slow query late. This stops the worst ones, such as a join without a condition, before they start."""
        # an error must stop the query too: a statement that has no estimate may not run. It names the line of the query plus one.
        [[[found]]] = connection.execute("EXPLAIN (FORMAT JSON)\n" + sql).fetchall()  # type: ignore[call-overload]
        if found["Plan"]["Total Cost"] > limit:
            raise SafeError("this query is too expensive for the database; add a filter or a join condition")

    def _authorize(self, now, action, arg1, arg2, _database, view):
        if action not in _READ_ACTIONS or view is not None and now.get(_ascii_lower(view)) == "view":
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ and (self._scope is not None or self._open is not None):
            name = _ascii_lower(arg1)
            if not arg2:  # the query only counts rows; a name that is not in the file is a WITH name of the query
                closed = name.startswith("sqlite_") or name in now and name not in self._countable
            elif name in _JSON_ROWS and name not in now:
                closed = False  # its values come from its arguments, and SQLite reports these
            else:  # with a table scope, model SQL may not read other tables (or sqlite_master) either
                closed = (self._scope is not None and arg1.lower() not in self._scope
                          or self._open is not None and (arg1, arg2) not in self._open)
            if closed:
                return sqlite3.SQLITE_DENY
        # SQLite names the real table and column here, also for an alias, a view or SELECT *
        if action == sqlite3.SQLITE_READ and self._private:
            table_name = str(arg1).lower()
            # the sqlite_ tables can hold sample values of a private column
            if table_name.startswith("sqlite_") or (table_name, str(arg2).lower()) in self._private:
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def _rows(self, statement) -> list[tuple]:
        return self._query(statement)[1]

    def execute(self, sql) -> list[tuple]:
        return self._rows(sql)

    def fetch(self, sql: str, limit: int = MAX_FETCHED, timeout: float | None = None) -> tuple[list[str], list[list]]:
        """Column names and the first rows, JSON-ready, for the result table in the web UI."""
        columns, rows, _ = self._query(sql, limit, timeout=timeout)
        return columns, [[_plain(v) for v in r] for r in rows]

    def run(self, sql: str) -> str:
        try:
            columns, rows, total = self._query(sql, MAX_LOADED + 1, MAX_ROWS)
        except SafeError as e:
            return f"ERROR: {e}"
        except QueryError as e:
            return f"ERROR: {e if self._shown_values is None else self._error_without_values(sql)}"
        return _listing(rows, total) if self._shown_values is None else _shape(columns, rows, total)

    def show(self, sql: str) -> str:
        """The result for the person, who can also see hidden rows. Never send it to a model."""
        try:
            _, rows, total = self._query(sql, MAX_LOADED + 1, MAX_ROWS)
        except QueryError as e:
            return f"ERROR: {e}"
        return _listing(rows, total)

    def can_read(self, sql: str) -> bool:
        """The database knows the names and the functions of the query. This does not run it."""
        try:
            self._query(sql, explain=True)
        except QueryError:
            return False
        return True

    @property
    def rows_hidden(self) -> bool:
        return self._shown_values is not None

    def _error_without_values(self, sql: str) -> str:
        """An error of a running query can hold a value, such as `invalid input for integer: "Ada"`. The plan reads no rows."""
        try:
            self._query(sql, explain=True)
        except QueryError as e:
            return str(e)
        return "the query is correct SQL, but it is too slow or it fails on a value (for example in a CAST or a division)"

    # --- what the agent can look at --------------------------------------------------------------

    def _one_column(self, table_name: str, column_name: str) -> tuple[str, str] | None:
        """The column with this name: exactly, or the only one without regard to capitals. Two such names stay hidden."""
        names = [(t, c["name"]) for t, cols in self._columns.items() for c in cols]
        same = [n for n in names if (n[0].lower(), n[1].lower()) == (table_name.lower(), column_name.lower())]
        return (table_name, column_name) if (table_name, column_name) in same else same[0] if len(same) == 1 else None

    def _resolve_table(self, table_name: str) -> str:
        # model-supplied identifiers are only ever used after matching a reflected name
        tables = {t.lower(): t for t in self.table_names}
        real = table_name if table_name in self.table_names else tables.get(str(table_name).lower())
        if real is None:
            raise QueryError(f"unknown table '{table_name}'; tables: {', '.join(self.table_names)}")
        return real

    def _resolve_column(self, real: str, column_name: str) -> str:
        columns = {c["name"].lower(): c["name"] for c in self._columns[real]}
        col = column_name if any(c["name"] == column_name for c in self._columns[real]) else columns.get(str(column_name).lower())
        if col is None:
            raise QueryError(f"unknown column '{column_name}' in {real}; columns: {', '.join(columns.values())}")
        return col

    def columns(self) -> dict[str, dict[str, str]]:
        """The type of each column that a query may use."""
        return {t: {c["name"]: str(_type_name(c)) for c in cols} for t, cols in self._columns.items()}

    def primary_key(self, table_name: str) -> set[str]:
        return self._pks.get(table_name, set())

    def schema_map(self) -> dict:
        """Tables with row counts and joins as (table, column) pairs: feeds the overview text and the UI graph."""
        if self._map is None:
            joins = [{"from": [t, src], "to": [fk["referred_table"], dst]}
                     for t in self.table_names for fk in self._fks.get(t, [])
                     for src, dst in zip(fk["constrained_columns"], fk["referred_columns"] or repeat(None))]
            self._map = {"name": self.name, "dialect": self.dialect, "joins": joins,
                         "tables": [{"name": t, "rows": self._count(t)} for t in self.table_names]}
        return self._map

    def _count(self, table_name: str) -> int | None:
        try:  # a huge table can exceed the query timeout; the map must still load
            return self._rows(select(func.count()).select_from(table(table_name)))[0][0]
        except QueryError:
            return None

    def overview(self) -> str:
        m = self.schema_map()
        lines = []
        for t in m["tables"]:
            line = f"{t['name']} ({'?' if t['rows'] is None else format(t['rows'], ',')} rows)"
            note = " ".join(cat.table_note(self.catalog, t["name"]).split())
            lines.append(_clip(f"{line} — {note}") if note else line)
        listing = "\n".join(lines)
        joins = [f"{j['from'][0]}.{j['from'][1]} → {j['to'][0]}" + (f".{j['to'][1]}" if j["to"][1] else "")
                 for j in m["joins"]]
        hidden = "" if self._shown_values is None else (
            "\n<rows>The values of the rows are hidden from you. run_sql says only how many rows and columns a query gives. "
            "The person sees the full result. So write the query from the notes and the types, and do not guess a value.</rows>")
        rules = "".join(f"- {_clip(r)}\n" for r in cat.rules(self.catalog))
        rules = f"<rules_of_the_company>\n{rules}</rules_of_the_company>\n" if rules else ""
        return (f'<database name="{m["name"]}" dialect="{m["dialect"]}">\n<tables>\n{listing}\n</tables>\n'
                f"{rules}{self._formulas}<joins>\n{chr(10).join(joins) or '(none declared)'}\n</joins>{hidden}\n</database>")

    def notes(self) -> list[str]:
        """The rules, the notes and the formulas: a number in them is not an assumption of the model."""
        columns = [cat.column_note(self.catalog, t, c["name"]) or c.get("comment") or "" for t, found in self._columns.items() for c in found]
        formulas = [f"{m['sql']} {m['note']}" for m in self.metrics.values()]
        return [*cat.rules(self.catalog), *formulas, *(cat.table_note(self.catalog, t) for t in self._columns), *columns]

    def describe_table(self, table_name: str) -> str:
        try:
            real = self._resolve_table(table_name)
        except QueryError as e:
            return f"ERROR: {e}"
        fks = {src: f"{fk['referred_table']}.{dst}" if dst else fk["referred_table"]
               for fk in self._fks.get(real, [])
               for src, dst in zip(fk["constrained_columns"], fk["referred_columns"] or repeat(None))}
        lines = [f"table {real}:"]
        if note := cat.table_note(self.catalog, real):
            lines.append(f"  {note}")
        for col in self._columns[real]:
            name = col["name"]
            line = f"- {name} {_type_name(col)}"
            if name in self._pks.get(real, set()):
                line += " PRIMARY KEY"
            if name in fks:
                line += f" → {fks[name]}"
            if note := cat.column_note(self.catalog, real, name) or (col.get("comment") or ""):
                line += f" — {note}"
            lines.append(_clip(line))
        return "\n".join(lines)

    def _similar(self, t, c, search: str) -> list[tuple]:
        """It reads the most common values only, and it has a short time: the search already has its answer."""
        try:
            rows = self._query(select(c, func.count()).where(c.is_not(None)).group_by(c).order_by(func.count().desc()).limit(MAX_LOADED),
                               timeout=min(self.timeout, 1.0))[1]
        except QueryError:
            return []
        return similar(search, [(v, n) for v, n in rows if isinstance(v, str) and len(v) <= MAX_LINE])

    def _find_hidden(self, name: str, c, search: str) -> str:
        """Yes or no for a text that the model already has."""
        if not search:
            return f"the values of {name} are hidden; use `search` with a word of the question to learn if a value contains it"
        c = cast(c, String)
        if self._rows(select(func.count()).where(c == bindparam("p", search, String())))[0][0]:
            return f"{name} has the value {search!r}, written exactly like this"
        literal = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        if self._rows(select(func.count()).where(c.ilike(bindparam("p", f"%{literal}%"), escape="\\")))[0][0]:
            return f"no value of {name} is exactly {search!r}, but some values contain it, maybe with other capital letters. They are hidden: use LIKE"
        return f"no value of {name} contains {search!r}"

    def column_values(self, table_name: str, column_name: str, search: str | None = None) -> str:
        try:
            real = self._resolve_table(table_name)
            col = self._resolve_column(real, column_name)
        except QueryError as e:
            return f"ERROR: {e}"
        try:
            t = table(real, column(col))
            c = t.c[col]
            shown = None if self._shown_values is None else self._shown_values.get((real, col), [])
            if shown == []:
                return self._find_hidden(f"{real}.{col}", c, str(search or ""))
            if search:
                literal = str(search).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                rows = self._rows(select(c, func.count())
                                  .where(c.ilike(bindparam("p", f"%{literal}%"), escape="\\"))
                                  .group_by(c).order_by(func.count().desc()).limit(20 if shown is None else MAX_LOADED))
                header = f"values of {real}.{col} matching '{search}':"
            else:
                rows = self._rows(select(c, func.count()).group_by(c).order_by(func.count().desc()).limit(10 if shown is None else MAX_LOADED))
                n = self._rows(select(func.count(distinct(c))).select_from(t))[0][0]
                header = f"most common values of {real}.{col} ({n} distinct):"
            if shown is not None:  # nobody agreed to a value that came later or that is in a few rows only
                rows = [r for r in rows if r[0] in shown]
                if not rows:
                    return self._find_hidden(f"{real}.{col}", c, str(search or ""))
        except QueryError as e:  # a view can calculate its column, so the error can hold a value
            return f"ERROR: {e if self._shown_values is None else 'the search is too slow or it fails on a value'}"
        if not rows and search and (near := self._similar(t, c, str(search))):
            header = (f"no value of {real}.{col} contains '{search}', so a query with it finds nothing. These values are written almost the same. "
                      "When the question means one of them, use its spelling in the SQL:")
            rows = near
        if not rows:
            return f"{header}\n(no matching values)"
        return header + "\n" + "\n".join(_clip(f"{_plain(value)!r} ({count})") for value, count in rows)


def bird_sqlite(db_id: str, tables: list[str] | None = None, timeout: float = 10.0) -> Database:
    path = db_file(db_id)
    return Database.sqlite(path, catalog=cat.from_bird_csv(path.parent / "database_description"),
                           tables=tables, timeout=timeout)


def bird(db_id: str, url: str | None = None, timeout: float = 10.0) -> Database:
    """A BIRD database: the local SQLite copy, or the same tables on a server (e.g. the PostgreSQL dump)."""
    sqlite = bird_sqlite(db_id, timeout=timeout)
    if url is None:
        return sqlite
    return Database(url, catalog=sqlite.catalog, tables=sqlite.table_names, timeout=timeout, _name=db_id)


def same_result(pred: list[tuple], gold: list[tuple]) -> bool:
    return set(pred) == set(gold)  # official BIRD EX: ignores order and duplicates
