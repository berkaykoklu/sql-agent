"""Web UI: connect a database, ask a question, watch the agent explore. Only for this computer, or public with --public."""
import argparse
import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import date
from functools import cache, partial
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

import sqlagent.db as dbmod
from sqlagent import formulas
from sqlagent.agent import agent, dates_agree
from sqlagent.catalog import chosen
from sqlagent.db import Database, QueryError, bird
from sqlagent.explain import explain
from sqlagent.model import LUNA
from sqlagent.path import path
from sqlagent.sentence import sentence
from sqlagent.sources import assumed_rates, repeats, ties
from sqlagent.sources import sources as sources_of
from sqlagent.web.monitor import POLICY
from sqlagent.web.public import MAX_BODY, Public, Question, Refused

LANGUAGES = {"en": "English", "tr": "Turkish"}
PAGE = Path(__file__).with_name("index.html")


class Connect(BaseModel):
    source: str | None = None  # "sqlite:<bird id>" or "postgres:<bird id>"
    url: str | None = None
    catalog: dict | None = None
    tables: list[str] | None = None


class Turn(BaseModel):
    q: str = Field(max_length=2000)
    sql: str = Field(max_length=5000)


class Ask(BaseModel):
    session: str
    q: str = Field(max_length=2000)
    evidence: str = Field("", max_length=2000)
    today: date = Field(default_factory=date.today)  # the browser knows the date of the visitor
    earlier: list[Turn] = Field([], max_length=4)
    language: Literal["en", "tr"] = "en"  # of the page


def _policy() -> str:
    """The browser runs the script of the page and nothing else, so a value from a database cannot become a script."""
    script = re.search(rb"<script>(.*?)</script>", PAGE.read_bytes(), re.DOTALL)
    assert script
    digest = base64.b64encode(hashlib.sha256(script[1]).digest()).decode()
    return (f"default-src 'none'; script-src 'sha256-{digest}'; connect-src 'self'; "
            "style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def _logins() -> dict[str, str]:
    """PostgreSQL logins: PG_URL, and PG_URL_<ROLE> for each role with its own grants."""
    return {k.replace("PG_URL", "postgres").lower(): v for k, v in os.environ.items() if re.fullmatch(r"PG_URL(_\w+)?", k) and v}


def _sources() -> list[dict]:
    ids = sorted(p.name for p in dbmod.DB_DIR.iterdir() if p.is_dir()) if dbmod.DB_DIR.exists() else []
    out = [{"id": f"sqlite:{i}", "label": f"{i} · SQLite"} for i in ids]
    for login in sorted(_logins()):
        role = login.removeprefix("postgres").replace("_", " · ", 1)
        out += [{"id": f"{login}:{i}", "label": f"{i} · PostgreSQL{role}"} for i in ids]
    return out


def _open(body: Connect) -> Database:
    if body.source:
        kind, _, db_id = body.source.partition(":")
        if kind != "sqlite" and kind not in _logins():  # never fall back to SQLite, which has no roles
            raise ValueError(f"unknown source {body.source}")
        url = _logins().get(kind)
        base = bird(db_id, url)
        if not body.tables:
            return base
        # rebuild from the URL itself: str(engine.url) would mask the password as ***
        return Database(url, catalog=base.catalog, tables=body.tables) if url else dbmod.bird_sqlite(db_id, tables=body.tables)
    if body.url:
        return Database(body.url, catalog=chosen(body.catalog), tables=body.tables)
    raise ValueError("give a source or a url")


class Stopwatch:
    """A model client that knows how long the visitor waited for the model, and how long for the database."""

    def __init__(self, client):
        self._client = client
        self.chat = SimpleNamespace(completions=self)
        self._model = 0.0
        self._mark = time.monotonic()

    def create(self, **request):
        start = time.monotonic()
        try:
            return self._client.chat.completions.create(**request)
        finally:
            self._mark = time.monotonic()
            self._model += self._mark - start

    def lap(self) -> dict[str, float]:
        """The time since the last lap: of the model, and of our work after its reply. One reply can ask for several steps."""
        now = time.monotonic()
        lap = {"model_seconds": round(self._model, 3), "data_seconds": round(now - self._mark, 3)}
        self._model, self._mark = 0.0, now
        return lap


def _say(say) -> tuple[str, float]:
    try:
        return say()[:2]
    except Refused:  # the limit of the visitor
        return "", 0.0
    except Exception:
        logging.getLogger(__name__).exception("no text")
        return "", 0.0


def create_app(client_factory=LUNA.client, public: Public | None = None) -> FastAPI:
    def visitor(request: Request, login: Annotated[HTTPBasicCredentials | None, Depends(HTTPBasic(auto_error=False))]) -> str:
        if public and request.url.path == "/admin":
            return public.admin(login)
        return public.role(login) if public else ""

    app = FastAPI(title="sql-agent", dependencies=[Depends(visitor)], docs_url=None, redoc_url=None, openapi_url=None)
    if not public:
        # binding to 127.0.0.1 is not enough: a rebinding DNS name could make any web page same-origin with this API
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.state.public = public
    sessions: dict[str, Database] = {}
    policy = _policy()

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        # FastAPI reads the full body before it checks the key, so a visitor without a key could fill the memory
        if public and ("transfer-encoding" in request.headers or int(request.headers.get("content-length", 0)) > MAX_BODY):
            return PlainTextResponse("the request is too big", 413)
        return await call_next(request)

    @app.get("/")
    def page():
        return FileResponse(PAGE, headers={"Content-Security-Policy": policy})

    if public:
        @app.get("/admin")
        def admin():
            page = public.monitor.page({name: role.usd_per_day for name, role in public.roles.items()})
            return HTMLResponse(page, headers={"Content-Security-Policy": POLICY, "Cache-Control": "no-store"})

    @app.get("/api/sources")
    def sources(role: str = Depends(visitor)):
        if public:
            return {"sources": [{"id": name, "label": name} for name in public.databases[role]], "custom": False}
        return {"sources": _sources(), "custom": True}

    @app.post("/api/connect")
    def connect(body: Connect, role: str = Depends(visitor)):
        if public:
            name = body.source or ""
            db = public.databases[role].get(name)
            if db is None or body != Connect(source=body.source):
                raise HTTPException(400, "choose a database from the list")
            examples = public.roles[role].databases[name].examples
            return {"session": name, "schema": db.schema_map(), "examples": examples}
        try:
            db = _open(body)
            schema = db.schema_map()
        except (Exception, SystemExit) as e:  # noqa: BLE001 - bad URL, unreachable server, unknown BIRD id
            raise HTTPException(400, str(getattr(e, "orig", None) or e).strip()) from None
        session = uuid.uuid4().hex
        sessions[session] = db
        return {"session": session, "schema": schema}

    # POST with JSON: a browser does not send it to another web site, and the question is not in the log of a proxy
    @app.post("/api/ask")
    async def ask(body: Ask, role: str = Depends(visitor)):
        db = (public.databases[role] if public else sessions).get(body.session)
        if db is None:
            raise HTTPException(404, "unknown session; connect again")
        if public:
            try:
                public.start(role)
            except HTTPException:
                await run_in_threadpool(public.record, role, "refused")
                raise
        # the answer takes seconds: a normal generator would hold one of the 40 threads of FastAPI for all of them
        events: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def send(item) -> None:
            loop.call_soon_threadsafe(events.put_nowait, item)

        def work():
            start, outcome, answer, say = time.monotonic(), "failed", None, None
            try:
                client = Question(public, role, client_factory()) if public else client_factory()
                watch = Stopwatch(client)

                def on_step(step):
                    send(("step", step | watch.lap()))
                    if public:  # one reply of the model can hold many tool calls
                        client.check_time()

                r = agent(watch, body.q, body.evidence, db, on_step=on_step, today=body.today,
                          earlier=[(turn.q, turn.sql) for turn in body.earlier])
                final = {"sql": r.sql, "written": r.written if r.formulas else r.sql, "formulas": formulas.shown(db, r.formulas),
                         "problem": r.problem, "no_answer": r.no_answer, "reading": r.reading,
                         "dates_agree": dates_agree(r.reading, r.sql) or not r.sql, "cost": r.cost,
                         "assumed": assumed_rates(r.sql, db, [body.q, body.evidence, *(turn.q for turn in body.earlier)]),
                         "ties": 0, "repeats": None, "steps": len(r.steps), "exhausted": r.exhausted, "columns": [], "rows": [], "sources": None}
                try:
                    columns, rows = db.fetch(r.sql) if r.sql.strip() else ([], [])
                    final["columns"], final["rows"], answer = columns, rows, (r.sql, rows) if r.sql.strip() else None
                    if rows and not db.rows_hidden:  # the model writes the sentence from the rows
                        say = partial(sentence, client, body.q, r.reading, columns, rows, sql=r.sql)
                    final["sources"], final["ties"] = sources_of(r.sql, db), ties(r.sql, db)
                    final["repeats"] = repeats(body.q, r.sql, db)
                    outcome = "no_answer" if r.no_answer else "answered" if r.sql.strip() else "failed"
                except QueryError as e:
                    final["error"] = str(e)
                final["sentence"] = say is not None  # a sentence can come
                final["explained"] = answer is not None  # the text of the second agent can come
                send(("final", final | watch.lap() | {"seconds": round(time.monotonic() - start, 2)}))
            except Exception as e:  # a model or network failure must end the stream, not hang it
                message = str(e)
                outcome = "refused" if isinstance(e, Refused) else "failed"
                if public and not isinstance(e, Refused):
                    logging.getLogger(__name__).exception("a question failed")
                    message = "the question failed; try again later"
                send(("error", {"message": message}))
            finally:
                if public:
                    public.record(role, outcome, time.monotonic() - start)
                try:  # the visitor has the answer now, so the two texts and the picture can take some time, and they can fail
                    if say:
                        text, cost = _say(say)
                        send(("sentence", {"text": text, "cost": cost}))
                    if answer:
                        text, cost = _say(partial(explain, client, answer[0], db, LANGUAGES[body.language]))
                        send(("explained", {"text": text, "cost": cost}))
                    if answer and (drawn := path(answer[0], db, answer[1])):
                        send(("path", drawn))
                except Exception:
                    logging.getLogger(__name__).exception("no picture")
                finally:
                    if public:
                        public.done(role)
                    send(None)

        threading.Thread(target=work, daemon=True).start()

        async def stream():
            while (item := await events.get()) is not None:
                kind, data = item
                yield f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    return app


def main() -> None:
    import uvicorn
    parser = argparse.ArgumentParser(description="Web UI for this computer. With --public, a server for other people.")
    parser.add_argument("--public", type=Path, metavar="CONFIG.json", help="roles, databases and limits (see README.md)")
    args = parser.parse_args()
    # cache(): all questions share one client; a new one reads the certificates again and opens a new connection
    port = int(os.environ.get("PORT", "8000"))
    if args.public:
        app = create_app(cache(lambda: LUNA.client().with_options(max_retries=1)), Public(args.public))
        uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"), port=port)
    else:
        uvicorn.run(create_app(cache(LUNA.client)), host="127.0.0.1", port=port)
