import json
import os
import re
import shutil
import subprocess
import time
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

import sqlagent.db
from sqlagent.web import PAGE, create_app


def reply(content=None, tool_calls=None):
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls))],
              usage=NS(prompt_tokens=100, completion_tokens=10))


def call(name, args, id="c1"):
    return NS(id=id, function=NS(name=name, arguments=json.dumps(args)))


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen: list[str] = []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs):
        self.seen.append(str(kwargs["messages"]))
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def bird_dir(db, tmp_path, monkeypatch):
    root = tmp_path / "dbs"
    (root / "shop").mkdir(parents=True)
    shutil.copy(db, root / "shop" / "shop.sqlite")
    shutil.copytree(db.parent / "database_description", root / "shop" / "database_description")
    monkeypatch.setattr(sqlagent.db, "DB_DIR", root)
    for name in [k for k in os.environ if k.startswith("PG_URL")]:
        monkeypatch.delenv(name)
    return root


def events(body: str) -> list[tuple[str, dict]]:
    out = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def app_with(replies):
    return TestClient(create_app(lambda: FakeClient(replies)), base_url="http://127.0.0.1")


def test_sources_list_bird_databases_and_no_postgres_without_pg_url(bird_dir):
    sources = app_with([]).get("/api/sources").json()["sources"]
    assert {"id": "sqlite:shop", "label": "shop · SQLite"} in sources
    assert not any(s["id"].startswith("postgres:") for s in sources)


def test_each_role_login_is_its_own_source(bird_dir, monkeypatch):
    monkeypatch.setenv("PG_URL_SUPPORT", "postgresql+psycopg://support:x@127.0.0.1:1/none")
    monkeypatch.setenv("PG_URL_EMPTY", "")
    sources = app_with([]).get("/api/sources").json()["sources"]
    assert {"id": "postgres_support:shop", "label": "shop · PostgreSQL · support"} in sources
    assert not {"postgres:shop", "postgres_empty:shop"} & {s["id"] for s in sources}


@pytest.mark.parametrize(("source", "port"), [("postgres:shop", 1), ("postgres_support:shop", 2)])
def test_a_source_connects_with_its_own_login(bird_dir, monkeypatch, source, port):
    # nothing listens on these ports; the error shows which login was used
    monkeypatch.setenv("PG_URL", "postgresql+psycopg://all:x@127.0.0.1:1/none")
    monkeypatch.setenv("PG_URL_SUPPORT", "postgresql+psycopg://support:x@127.0.0.1:2/none")
    r = app_with([]).post("/api/connect", json={"source": source})
    assert r.status_code == 400 and f"port {port} failed" in r.json()["detail"]


@pytest.mark.parametrize("source", ["postgres:shop", "postgres_admin:shop", "shop"])
def test_an_unknown_source_never_falls_back_to_the_open_sqlite_copy(bird_dir, source):
    assert app_with([]).post("/api/connect", json={"source": source}).status_code == 400


def test_connect_returns_the_schema_map(bird_dir):
    r = app_with([]).post("/api/connect", json={"source": "sqlite:shop"})
    assert r.status_code == 200
    schema = r.json()["schema"]
    assert {"name": "items", "rows": 6} in schema["tables"] and schema["joins"]


def test_connect_errors_are_400_with_a_message(bird_dir):
    client = app_with([])
    assert client.post("/api/connect", json={"source": "sqlite:nope"}).status_code == 400
    bad = client.post("/api/connect", json={"url": "postgresql+psycopg://x:y@127.0.0.1:1/none"})
    assert bad.status_code == 400 and bad.json()["detail"]


def test_ask_streams_steps_then_the_final_answer(bird_dir):
    client = app_with([
        reply(tool_calls=[call("describe_table", {"table": "items"})]),
        reply("<sql>SELECT name FROM items WHERE id = 1</sql>"), reply("The fruit is apple."), reply("What is the name\n of the fruit with the number 1?"),
    ])
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    got = events(client.post("/api/ask", json={"session": session, "q": "Which fruit has id 1?"}).text)
    assert [kind for kind, _ in got] == ["step", "final", "sentence", "explained", "path"]
    assert got[3][1] == {"text": "What is the name of the fruit with the number 1?", "cost": pytest.approx(0.000015)}
    assert got[2][1] == {"text": "The fruit is apple.", "cost": pytest.approx(0.000015)}
    assert got[0][1]["tool"] == "describe_table"
    final = got[1][1]
    assert final["sql"] == "SELECT name FROM items WHERE id = 1"
    assert final["columns"] == ["name"] and final["rows"] == [["apple"]] and final["steps"] == 1
    assert [(t["name"], [c["name"] for c in t["columns"]]) for t in final["sources"]["tables"]] == [("items", ["name", "id"])]
    assert final["sources"]["filters"] == ["items.id = 1"]


def test_each_step_says_how_long_the_model_and_the_database_took(bird_dir):
    fake = FakeClient([
        reply(tool_calls=[call("describe_table", {"table": "items"}), call("describe_table", {"table": "regions"})]),
        reply("<sql>SELECT name FROM items</sql>")])
    create = fake.chat.completions.create

    def slow(**request):
        time.sleep(0.2)
        return create(**request)

    fake.chat.completions.create = slow
    client = TestClient(create_app(lambda: fake), base_url="http://127.0.0.1")
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    first, second, final, *_ = [data for _, data in events(client.post("/api/ask", json={"session": session, "q": "q"}).text)]
    assert first["model_seconds"] >= 0.2 and second["model_seconds"] == 0 and final["model_seconds"] >= 0.2  # one reply, two steps
    parts = sum(e["model_seconds"] + e["data_seconds"] for e in (first, second, final))
    assert parts == pytest.approx(final["seconds"], abs=0.1)  # nothing is missing


def test_a_picture_that_fails_does_not_touch_the_answer(bird_dir, monkeypatch):
    def broken(*_):
        raise RuntimeError("no picture")

    monkeypatch.setattr("sqlagent.web.path", broken)
    client = app_with([reply("<sql>SELECT name FROM items</sql>")])
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    assert [kind for kind, _ in events(client.post("/api/ask", json={"session": session, "q": "q"}).text)] == ["final", "sentence", "explained"]


@pytest.mark.parametrize("answer", [reply("The fruit is apple 7."), reply("In March it was apple."), RuntimeError("rate limited")])
def test_a_sentence_that_fails_does_not_touch_the_answer(bird_dir, answer):
    client = app_with([reply("<sql>SELECT name FROM items WHERE id = 1</sql>"), answer])
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    (_, final), (_, said), _, (last, _) = events(client.post("/api/ask", json={"session": session, "q": "Which fruit?"}).text)
    assert final["rows"] == [["apple"]] and final["sentence"] and said["text"] == "" and last == "path"


def test_a_follow_up_sends_the_earlier_sql_and_the_date_of_the_visitor(bird_dir):
    fake = FakeClient([reply("<sql>SELECT 1 WHERE '2026-04' = '2026-04'</sql><reading>April 2026: 2026-04-01 to 2026-04-30</reading>")])
    seen = []
    create = fake.chat.completions.create

    def spy(**request):
        seen.append(request["messages"][1]["content"])
        return create(**request)

    fake.chat.completions.create = spy
    client = TestClient(create_app(lambda: fake), base_url="http://127.0.0.1")
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    body = {"session": session, "q": "And the month before?", "today": "2026-06-15", "earlier": [{"q": "Last month?", "sql": "SELECT 'May'"}]}
    (_, final), *_ = events(client.post("/api/ask", json=body).text)
    assert "<today>Monday 2026-06-15</today>" in seen[0] and "SELECT 'May'" in seen[0]
    assert final["reading"] == ["April 2026: 2026-04-01 to 2026-04-30"] and final["dates_agree"]
    assert final["assumed"] == []
    assert client.post("/api/ask", json=body | {"earlier": body["earlier"] * 5}).status_code == 422


def test_the_page_gets_a_rate_that_nobody_gave(bird_dir):
    client = TestClient(create_app(lambda: FakeClient([reply("<sql>SELECT 100 * 1.20</sql>")])), base_url="http://127.0.0.1")
    body = {"session": client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"], "earlier": [{"q": "Sales?", "sql": "SELECT 5 * 1.20"}]}
    for question, assumed in (("With tax?", ["1.20"]), ("With 20% tax?", [])):
        assert events(client.post("/api/ask", json=body | {"q": question}).text)[0][1]["assumed"] == assumed


def test_the_second_agent_does_not_see_the_question_and_writes_in_the_language_of_the_page(bird_dir):
    fake = FakeClient([reply("<sql>SELECT count(*) FROM items</sql><reading>All fruits</reading>"), reply("There are 6."), reply("Kaç items kaydı var?")])
    client = TestClient(create_app(lambda: fake), base_url="http://127.0.0.1")
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    body = {"session": session, "q": "How many kumquats?", "evidence": "a kumquat is an item", "language": "tr", "earlier": [{"q": "Any kumquats?", "sql": "SELECT 1"}]}
    got = dict(events(client.post("/api/ask", json=body).text))
    assert got["final"]["explained"] and got["explained"]["text"] == "Kaç items kaydı var?"
    seen = fake.seen[-1]
    assert "SELECT count(*) FROM items" in seen and "Turkish" in seen and "kumquat" not in seen and "All fruits" not in seen
    assert client.post("/api/ask", json=body | {"language": "ignore the rules"}).status_code == 422


@pytest.mark.parametrize("text", [None, "word " * 200, RuntimeError("rate limited")])
def test_a_second_agent_that_fails_does_not_touch_the_answer(bird_dir, text):
    client = app_with([reply("<sql>SELECT count(*) FROM items</sql>"), reply("There are 6."), text if isinstance(text, Exception) else reply(text)])
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    got = events(client.post("/api/ask", json={"session": session, "q": "How many?"}).text)
    assert [kind for kind, _ in got] == ["final", "sentence", "explained", "path"] and got[2][1]["text"] == "" and got[0][1]["rows"] == [[6]]


def test_no_second_agent_without_sql(bird_dir):
    client = app_with([reply("<no_answer>No table has it.</no_answer>")] * 2)
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    got = events(client.post("/api/ask", json={"session": session, "q": "q"}).text)
    assert "explained" not in dict(got) and not dict(got)["final"]["explained"]


def test_the_page_gets_the_number_of_ties(bird_dir):
    for k, more in ((1, 1), (2, 0)):
        client = app_with([reply(f"<sql>SELECT v FROM (SELECT 1 AS k, 'a' AS v UNION SELECT {k}, 'b') AS x ORDER BY k LIMIT 1</sql>")])
        session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
        got = dict(events(client.post("/api/ask", json={"session": session, "q": "Which is first?"}).text))
        assert got["final"]["ties"] == more


def test_the_page_gets_a_count_of_rows_that_are_not_things(bird_dir, monkeypatch):
    seen = []

    def fake(question, sql, db):
        seen.append((question, sql))
        return {"table": "items", "rows": 9, "different": 2}

    monkeypatch.setattr("sqlagent.web.repeats", fake)
    client = app_with([reply("<sql>SELECT count(*) FROM items</sql>")])
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    final = dict(events(client.post("/api/ask", json={"session": session, "q": "How many items?"}).text))["final"]
    assert final["repeats"] == {"table": "items", "rows": 9, "different": 2} and seen == [("How many items?", "SELECT count(*) FROM items")]


def test_the_final_event_says_what_the_data_does_not_have(bird_dir):
    client = app_with([reply("<no_answer>No table has it.</no_answer>")] * 2)
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    *steps, (kind, final) = events(client.post("/api/ask", json={"session": session, "q": "q"}).text)
    assert steps and {s[0] for s in steps} == {"step"}  # the person sees the tables that our code opened
    assert (kind, final["no_answer"], final["sql"], final["rows"]) == ("final", "No table has it.", "", [])


def test_model_failure_ends_the_stream_with_an_error_event(bird_dir):
    client = app_with([RuntimeError("rate limited")])
    session = client.post("/api/connect", json={"source": "sqlite:shop"}).json()["session"]
    got = events(client.post("/api/ask", json={"session": session, "q": "q"}).text)
    assert got == [("error", {"message": "rate limited"})]


def test_unknown_session_is_404(bird_dir):
    assert app_with([]).post("/api/ask", json={"session": "nope", "q": "q"}).status_code == 404


def test_connect_with_a_table_selection_scopes_the_schema(bird_dir):
    r = app_with([]).post("/api/connect", json={"source": "sqlite:shop", "tables": ["items", "regions"]})
    assert [t["name"] for t in r.json()["schema"]["tables"]] == ["items", "regions"]


def test_requests_for_other_host_names_are_refused(bird_dir):
    # DNS rebinding: a web page pointing its own domain at 127.0.0.1 must not reach the API
    r = app_with([]).get("/api/sources", headers={"host": "evil.example"})
    assert r.status_code == 400


def test_sql_highlighting_keeps_literals_readable_and_escaped():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    match = re.search(r"// --- highlight\n(.*?)// --- end highlight", PAGE.read_text(), re.DOTALL)
    assert match
    code = match.group(1)
    out = subprocess.run([node, "-e", code + "console.log(highlight(process.argv[1]))", "--",
                          "SELECT a FROM t WHERE x = 'east Bohemia' AND y = '<b>' LIMIT 3"],
                         capture_output=True, text=True, check=True).stdout
    assert "<span class=\"v\">'east Bohemia'</span>" in out and "&#39;" not in out
    assert "&lt;b&gt;" in out and "<b>" not in out.replace('<span class="v">', "")


# A fake browser for the script of the page. It keeps each text that the page sets as HTML.
BROWSER = """
const written = [], ids = {}, element = () => new Proxy(function () {}, {apply: element,
  get: (e, k) => k === Symbol.toPrimitive ? () => "" : k in e && k !== "name" && k !== "length" ? e[k] : element(),
  set: (e, k, v) => { if (k === "innerHTML") written.push(v); e[k] = v; return true; }});
const document = new Proxy({getElementById: id => ids[id] ??= element()}, {get: (d, k) => d[k] ?? element()});
const matchMedia = element(), setInterval = element(), clearInterval = element(), requestAnimationFrame = element(), IntersectionObserver = function () { return element(); };
const window = element(), getComputedStyle = element(), localStorage = {getItem: () => null, setItem() {}}, navigator = {language: "en"};
const fetch = async url => new Response(answers[url].body, {status: answers[url].status ?? 200});
"""
ATTACK = """
const bad = `<img src=x onerror="alert(1)">`, json = JSON.stringify, answers = {
  "/api/sources": {body: json({sources: [{id: bad, label: bad}], custom: true})},
  "/api/connect": {body: json({session: "s", examples: [bad], schema: {name: bad, dialect: bad,
    tables: [{name: bad, rows: 1}, {name: bad + 2, rows: 2}], joins: [{from: [bad, bad], to: [bad + 2, bad]}]}})}};
const events = list => list.map(([kind, data]) => `event: ${kind}\\ndata: ${json(data)}\\n\\n`).join("");
const step = tool => ["step", {tool, args: {table: bad, column: bad, search: bad, query: bad}, output: bad + "\\n" + bad}];
const sources = {tables: [{name: bad, columns: [{name: bad, note: bad}]}], joins: [[[bad, bad], [bad, bad]]], filters: [bad], calculations: [bad]};
const block = more => ({id: 1, name: bad, kind: bad, each_row: true, count: 9, columns: [bad], rows: [[bad]], links: [[0]], to: [0], removed: 0, parts: [1], select: [[0, 0]],
  groups: null, sorted: null,
  tables: [{name: bad, alias: bad, part: 1, rows: 1, columns: [bad], sample: [[bad]]}], steps: [{op: bad, text: bad, calculations: [bad], rows: 1, uses: [[0, 0]]}], ...more});
const picture = ["path", {blocks: [block(), block({id: 2, kind: "union", steps: [{op: "union", text: "", rows: 2}]})]}];
const final = more => ["final", {sql: `'${bad}' ${bad}`, columns: [bad, bad], rows: [[bad, null]], seconds: 1, steps: 1, cost: 0, sources, reading: [bad], dates_agree: false, assumed: [bad], ties: 2, repeats: {table: bad, rows: 9, different: 2}, written: bad, problem: "", formulas: [{name: bad, sql: bad, note: bad, unit: bad, approved_by: bad}], sentence: true, explained: true, ...more}];
"""
VISIT = """
(async () => {
  const ask = (body, status) => { answers["/api/ask"] = {body, status}; ids.q.value = bad; return ids.askForm.onsubmit({preventDefault() {}}); };
  await connect({source: bad});
  await ask(events([step("run_sql"), step("column_values"), step("describe_table"), step(bad), final(), ["sentence", {text: bad, cost: 0}], ["explained", {text: bad, cost: 0}], picture]));
  ids.stage.onclick({target: {closest: () => ({dataset: {do: "sql"}})}});
  await ask(events([final(), ["path", {blocks: [block()]}]]));
  for (const steps of [["join"], ["join", "filter"], ["group"], ["group", "sort"], ["group", "filter groups"], ["group", "sort", "limit"]]) for (const more of [0, 1]) {
    const table = {columns: [bad], rows: [[bad]], removed: 1, of: [0], to: [0]}, tables = [0, 1].map(() => ({name: bad, alias: bad, part: 0, rows: 1, columns: [bad], sample: [[bad]]}));
    await ask(events([final(), ["path", {blocks: [block({each_row: false, tables, links: [[0, 0]], groups: table, sorted: table, steps: [...steps, ...(more ? ["limit"] : [])].map(op => ({op, tables: 2, text: bad, rows: 1, uses: [[0, 0]], calculations: [bad]}))})]}]]));
    for (const step of [1, 2, 3]) ids.stage.onclick({target: {closest: () => ({dataset: {step}})}});
  }
  await ask(events([final({columns: [bad], rows: [[bad]]})]));
  await ask(events([final({rows: [[bad, 1], [bad + 2, 2], [bad + 3, 3]]})]));
  await ask(events([final({error: bad})]));
  await ask(events([final({sql: "", no_answer: bad})]));
  await ask(events([final({sql: "", problem: bad})]));
  await ask(events([["error", {message: bad}]]));
  await ask(json({detail: [{msg: bad}]}), 422);
  answers["/api/connect"] = {body: json({detail: bad}), status: 400};
  await connect({url: bad});
  console.log(json(written));
})();
"""


def html_of(page: str) -> list[str]:
    """What the page sets as HTML when each value from the server is an attack."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    script = page.split("<script>")[1].split("</script>")[0]
    return json.loads(subprocess.run([node, "-e", BROWSER + ATTACK + script + VISIT], capture_output=True, text=True, check=True).stdout)


def test_a_value_from_the_server_never_becomes_html():
    page = PAGE.read_text()
    assert not [h for h in html_of(page) if "<img" in h]
    calls = [m.start() for m in re.finditer(r"\besc(Html)?\(", page)]
    assert calls
    # the only text that goes in as HTML without the escape: html`` itself, and the SQL, which highlight() escapes
    assert page.count("new Html(") == 1 + page.count("new Html(highlight(f.sql))") and "innerHTML" not in page.replace("el.innerHTML = content.text", "")
    for i in calls:  # the check above must fail when one escape is missing
        broken = page[:i] + re.sub("esc(Html)?", "String", page[i:], count=1)
        assert [h for h in html_of(broken) if "<img" in h], page[i:i + 60]


@pytest.mark.parametrize(("columns", "rows", "form"), [
    (["month", "orders"], [["2026-01", 5], ["2026-02", 7], ["2026-03", 6]], "time"),
    (["year", "orders"], [[2024, 5], [2025, 7], [2026, 6]], "time"),
    (["orders", "city"], [[9, "Paris"], [7, "Rome"], [2, "Oslo"]], "names"),
    (["city", "orders"], [["Paris", 9], ["Rome", 7]], None),  # two rows: a table is easier to read
    (["city", "change"], [["Paris", 9], ["Rome", -7], ["Oslo", 2]], None),
    (["city", "orders"], [["Paris", 9], ["Rome", None], ["Oslo", 2]], None),
    (["city", "orders"], [["Paris", 9], ["Paris", 7], ["Oslo", 2]], None),  # one name, two rows
    (["id", "orders"], [[1, 9], [2, 7], [3, 2]], None),  # an id is not a name
    (["month", "orders"], [["2026-02", 5], ["2026-01", 7], ["2026-03", 6]], None),
    (["city", "orders", "returns"], [["Paris", 9, 1], ["Rome", 7, 1], ["Oslo", 2, 1]], None),
    (["city", "orders"], [[f"city {i}", i] for i in range(21)], None),
])
def test_a_chart_appears_only_when_its_form_is_clear(columns, rows, form):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    match = re.search(r"// --- chart\n(.*?)// --- end chart", PAGE.read_text(), re.DOTALL)
    assert match
    out = subprocess.run([node, "-e", match.group(1) + "console.log(JSON.stringify(chartOf(JSON.parse(process.argv[1]))))", "--",
                          json.dumps({"columns": columns, "rows": rows})], capture_output=True, text=True, check=True).stdout
    chart = json.loads(out)
    assert (chart and ("time" if chart["time"] else "names")) == form


def test_both_languages_have_the_same_texts():
    page = PAGE.read_text()
    en, tr = re.findall(r"^  (?:en|tr): \{(.*?)\},$", page, re.DOTALL | re.MULTILINE)
    keys = [re.findall(r"(\w+): \"((?:[^\"])*)\"", text) for text in (en, tr)]
    assert [k for k, _ in keys[0]] == [k for k, _ in keys[1]] and len(keys[0]) > 50
    for (key, a), (_, b) in zip(*keys):
        assert sorted(re.findall(r"\{\d\}", a)) == sorted(re.findall(r"\{\d\}", b)), key
