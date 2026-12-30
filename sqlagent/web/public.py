"""Public mode: each role has a key, a fixed list of databases, and its own limits for questions and money."""
import logging
import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Lock
from time import monotonic
from types import SimpleNamespace
from typing import Annotated

from fastapi import HTTPException
from fastapi.security import HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt

from sqlagent.catalog import chosen, load
from sqlagent.db import Database
from sqlagent.model import LUNA, token_counts
from sqlagent.web.monitor import Monitor, today

# In 992 measured questions, the longest one took 25 seconds and used 1,210 output tokens in all its calls together.
MAX_SECONDS = 120  # for one question
MAX_OUTPUT_TOKENS = 4000  # for one model call
MAX_BODY = 50_000  # bytes in one request
# scripts/load_test.py: with 72 questions at the same time, the server adds 0.3 s to 95% of them. With 144, one CPU core is full.
MAX_PARALLEL = 8  # questions of one role at the same time
MAX_ROLES = 9


class Refused(Exception):
    """A limit stopped the question. The visitor may read this message; the text of any other error stays on the server."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)  # an error must not show a key


class _Source(_Strict):
    url: str
    tables: list[str] | None = None
    catalog: Path | None = None
    max_cost: PositiveFloat = 10_000_000  # PostgreSQL does not start a query with a higher estimate
    examples: list[Annotated[str, Field(max_length=200)]] = Field([], max_length=12)  # questions that the page offers


class _Role(_Strict):
    key: str
    usd_per_day: PositiveFloat
    questions_per_minute: PositiveInt
    databases: dict[str, _Source] = Field(min_length=1)


class _Config(_Strict):
    spending_file: Path
    admin_key: str | None = None  # it opens /admin, the page with the numbers
    roles: dict[str, _Role] = Field(min_length=1, max_length=MAX_ROLES)


def _from_env(text: str) -> str:
    if not text.startswith("$"):
        raise ValueError("write a key or the URL of a server as $NAME, and set the environment variable NAME")
    if not (value := os.environ.get(text[1:])):
        raise ValueError(f"set the environment variable {text[1:]}")
    return value


def _open(source: _Source, folder: Path) -> Database:
    url = source.url if source.url.startswith("sqlite") else _from_env(source.url)  # the URL of a server has a password
    catalog = load(folder / source.catalog) if source.catalog else None
    db = Database(url, catalog=chosen(catalog), tables=source.tables, max_cost=source.max_cost)
    db.schema_map()  # it counts the rows once, so that a visitor cannot repeat this work
    return db


class Public:
    def __init__(self, path: Path):
        config = _Config.model_validate_json(path.read_text())
        self.roles = config.roles
        self.keys = {name: _from_env(role.key) for name, role in config.roles.items()}
        self.databases = {name: {n: _open(source, path.parent) for n, source in role.databases.items()}
                          for name, role in config.roles.items()}
        self._spending_file = path.parent / config.spending_file
        with closing(sqlite3.connect(self._spending_file)) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS spending (day TEXT, role TEXT, usd REAL NOT NULL, PRIMARY KEY (day, role))")
        self.admin_key = _from_env(config.admin_key) if config.admin_key else None
        self.monitor = Monitor(self._spending_file)
        for name in self.keys:
            self.spend(name, 0)  # a file that the server cannot write must stop the start, not each question
        # ponytail: one process counts the questions; with several processes, move the count next to the spending
        self._asked: dict[str, list[float]] = {name: [] for name in self.keys}
        self._running = dict.fromkeys(self.keys, 0)
        self._lock = Lock()

    def role(self, login: HTTPBasicCredentials | None) -> str:
        if login and login.username in self.keys and secrets.compare_digest(
                login.password.encode(), self.keys[login.username].encode()):
            return login.username
        raise HTTPException(401, "wrong name or key", {"WWW-Authenticate": "Basic"})

    def admin(self, login: HTTPBasicCredentials | None) -> str:
        if not self.admin_key:
            raise HTTPException(404)
        if login and login.username == "admin" and secrets.compare_digest(login.password.encode(), self.admin_key.encode()):
            return login.username
        raise HTTPException(401, "wrong name or key", {"WWW-Authenticate": 'Basic realm="admin"'})

    def record(self, role: str, outcome: str, seconds: float = 0) -> None:
        """Count a question. A full disk must not stop the answer."""
        try:
            self.monitor.add(role, outcome, seconds)
        except sqlite3.Error:
            logging.getLogger(__name__).exception("the monitor cannot count a question")

    def start(self, role: str) -> None:
        """Take a place for one question, or refuse it."""
        with self._lock:
            now = monotonic()
            self._asked[role] = [t for t in self._asked[role] if now - t < 60]
            if len(self._asked[role]) >= self.roles[role].questions_per_minute:
                raise HTTPException(429, "too many questions; wait a minute")
            if self._running[role] >= MAX_PARALLEL:
                raise HTTPException(429, "too many questions at the same time; wait for an answer")
            self._asked[role].append(now)
            self._running[role] += 1

    def done(self, role: str) -> None:
        with self._lock:
            self._running[role] -= 1

    def spend(self, role: str, usd: float) -> float:
        """Add to the spending of this role today, and return its total. It is in a file, so a restart does not reset it."""
        with closing(sqlite3.connect(self._spending_file)) as conn, conn:
            return conn.execute("INSERT INTO spending VALUES (?, ?, ?)"
                                " ON CONFLICT (day, role) DO UPDATE SET usd = usd + excluded.usd RETURNING usd",
                                (today(), role, usd)).fetchall()[0][0]


class Question:
    """A model client with the limits of one question. The agent uses it like the real client."""

    def __init__(self, public: Public, role: str, client):
        self._public, self._role, self._client = public, role, client
        self._end = monotonic() + MAX_SECONDS
        self.chat = SimpleNamespace(completions=self)

    def check_time(self) -> None:
        if monotonic() > self._end:
            raise Refused("the question took too long")

    def create(self, **request):
        self.check_time()
        if self._public.spend(self._role, 0) >= self._public.roles[self._role].usd_per_day:
            raise Refused("the daily limit is reached; come back tomorrow")
        response = self._client.chat.completions.create(**request, max_completion_tokens=MAX_OUTPUT_TOKENS)
        self._public.spend(self._role, LUNA.cost(*token_counts(response.usage)))
        return response
