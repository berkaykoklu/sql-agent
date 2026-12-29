import copy
import json
import sqlite3
import time

import pytest
from test_agent import NS, FakeClient

from sqlagent import scan
from sqlagent.catalog import open_columns
from sqlagent.db import Database, QueryError
from sqlagent.scan import look

SCHEMA = """
CREATE TABLE clients (client_id INTEGER PRIMARY KEY, title TEXT, x1 TEXT, x2 REAL, salary REAL, agent TEXT, region TEXT, active INTEGER,
  joined TEXT, tckn INTEGER, zz INTEGER, note TEXT);
CREATE TABLE orders (order_id INTEGER PRIMARY KEY, client_id INTEGER REFERENCES clients(client_id), kind TEXT, state TEXT, amount REAL,
  message_id INTEGER REFERENCES messages(message_id), who TEXT);
CREATE TABLE messages (message_id INTEGER PRIMARY KEY, lang TEXT, detail TEXT);
CREATE TABLE people (full_name TEXT PRIMARY KEY, phone TEXT);
CREATE TABLE cities (city TEXT PRIMARY KEY, size INTEGER);
"""
# each text here is a secret of the invented company
SECRETS = ["Ada Lovelace", "ada0@mail.example", "Grace Hopper", "Secret Buyer", "10000000", "+90 532", "Springfield", "7777", "bad payer", "Projekt X",
           "ultra-rare", "people", "full_name", "salary", "tckn"]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "unknown.sqlite"
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
        for i in range(200):
            conn.execute("INSERT INTO clients VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
                i, f"Secret Buyer {i}", f"ada{i}@mail.example", 7777.5 + i, 7777.5 + i, ["Ada Lovelace", "Grace Hopper"][i % 2], ["north", "south"][i % 2],
                i % 2, f"2025-01-{i % 28 + 1:02}", 10000000000 + i, 10000000000 + i, "bad payer" if i % 9 else None))
            conn.execute("INSERT INTO messages VALUES (?,?,?)", (i, "en", f"text {i}"))
            conn.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?)", (
                i, i, ["S", "R"][i % 2], "ultra-rare" if i == 7 else "paid", i * 1.5, i, ["Ada Lovelace", "Projekt X"][i % 2]))
        conn.executemany("INSERT INTO people VALUES (?,?)", [(f"Ada Lovelace {i}", f"+90 532 000 {i:04}") for i in range(20)])
        conn.executemany("INSERT INTO cities VALUES (?,?)", [("Springfield", 5), ("Shelbyville", 6)])
    conn.close()
    return Database.sqlite(path)


def reply(content):
    usage = NS(prompt_tokens=1000, completion_tokens=100, prompt_tokens_details=None)
    return NS(choices=[NS(message=NS(content=content))], usage=usage)


def test_no_secret_is_in_the_text_for_the_model(db):
    text = scan.message(db, scan.facts(db))
    assert [s for s in SECRETS if s.lower() in text.lower()] == []
    assert "table orders" in text and "'R', 'S'" in text and "format YYYY-MM-DD" in text and "'north', 'south'" in text


def test_the_model_gets_only_the_text_that_the_person_saw(db):
    client = FakeClient([reply("{}")])
    text = scan.message(db, scan.facts(db))
    scan.ask_model(client, text, "Turkish")
    system, user = client.calls[0]["messages"]
    assert user["content"] == text and "in Turkish" in system["content"]


def test_columns_are_open_closed_or_a_question(db):
    found = scan.facts(db)
    state = {f"{t}.{c}": "ask" if f.ask else "closed" if f.closed else "open" for t, cs in found.items() for c, f in cs.items()}
    assert {k for k, v in state.items() if v == "closed"} == {
        "clients.x1", "clients.x2", "clients.salary", "clients.agent", "clients.tckn", "clients.zz", "clients.note", "messages.detail", "people.full_name", "people.phone"}
    assert {k for k, v in state.items() if v == "ask"} == {"clients.title", "orders.who", "cities.city"}
    assert state["orders.message_id"] == state["messages.message_id"] == "open"  # a key with "message" in its name is not a message


@pytest.mark.parametrize("name, closed", [
    ("customerEmail", True), ("DOĞUM_TARİHİ", True), ("AdSoyad", True), ("ad_soyad", True), ("TCKimlikNo", True), ("apiKey", True), ("maaş", True),
    ("order_date", False), ("adet", False), ("tutar", False), ("status", False), ("kdv_orani", False), ("quantity", False)])
def test_names_in_two_languages(name, closed):
    assert bool(scan.sensitive_name(name)) is closed


def test_the_model_cannot_open_a_column(db):
    found = scan.facts(db)
    answer = {"tables": {"clients": {"description": "one row\nper client; total = price * (1 + tax)", "open": ["salary"], "columns": {
        "salary": {"note": "x", "basis": "fact"}, "active": {"note": "1 = active", "basis": "guess"}, "region": {"note": "sales region", "basis": "fact"}}},
        "invented": {"description": "x"}, "orders": "wrong shape"}, "questions": ["?"]}
    result, guesses = scan.catalog(found, answer)
    opened = open_columns(result)
    assert opened is not None and {c for t, c in opened if t == "clients"} == {"client_id", "region", "active", "joined"}
    assert result["rows"] == "hidden" and result["tables"]["clients"]["values"] == {"region": ["north", "south"], "active": [0, 1]}
    assert "people" not in result["tables"] and "invented" not in result["tables"]
    clients = result["tables"]["clients"]
    assert clients["description"] == "one row per client" and clients["columns"] == {"region": "sales region"}
    assert guesses == ["clients: total = price * (1 + tax)", "clients.active: 1 = active"]


@pytest.mark.parametrize("answer", [{}, {"tables": None}, {"tables": []}, {"tables": {"orders": {"columns": [1]}}}])
def test_a_strange_reply_still_gives_a_safe_catalog(db, answer):
    assert scan.catalog(scan.facts(db), answer)[0]["tables"]["orders"]["open"]


def test_an_incomplete_reply_is_an_error():
    with pytest.raises(QueryError, match="no complete JSON"):
        scan.ask_model(FakeClient([reply('{"tables": {')]), "text")


def test_a_table_that_cannot_be_read_stays_closed(db, monkeypatch):
    execute = db.execute
    monkeypatch.setattr(db, "execute", lambda sql: (_ for _ in ()).throw(QueryError("too big")) if "FROM orders" in str(sql) else execute(sql))
    assert all(c.closed for c in scan.facts(db)["orders"].values())


def run(db, tmp_path, monkeypatch, answer):
    client = FakeClient([reply(json.dumps({"tables": {}, "questions": ["With tax?"]}))])
    monkeypatch.setattr(scan.ModelConfig, "client", lambda self: client)
    monkeypatch.setattr("builtins.input", lambda _: answer)
    monkeypatch.setattr("sys.argv", ["sqlagent-scan", "--url", f"sqlite:///{tmp_path}/unknown.sqlite", "--out", str(tmp_path / "new.json")])
    return client


def test_nothing_is_sent_without_a_yes(db, tmp_path, monkeypatch):
    client = run(db, tmp_path, monkeypatch, "")
    (tmp_path / "new.open.md").write_text("")
    with pytest.raises(SystemExit, match="nothing was sent"):
        scan.main()
    assert client.calls == [] and not (tmp_path / "new.json").exists()


def test_the_command_writes_a_catalog_and_a_page_to_check(db, tmp_path, monkeypatch):
    run(db, tmp_path, monkeypatch, "y")
    with pytest.raises(SystemExit, match="Nothing was sent"):
        scan.main()
    scan.main()
    catalog = json.loads((tmp_path / "new.json").read_text())
    agent_db = Database.sqlite(tmp_path / "unknown.sqlite", catalog)
    assert "salary" not in agent_db.describe_table("clients")
    page = (tmp_path / "new.review.md").read_text()
    for text in ("clients.title", "clients.salary", "With tax?", "`orders`: order_id, client_id, kind", 'GRANT SELECT ("order_id", "client_id"'):
        assert text in page
    with pytest.raises(SystemExit, match="exists"):
        scan.main()


def test_the_agent_reads_the_answers_of_the_company_first(db, tmp_path):
    rules = ["Sales are without tax.", "  A test order\nnever counts. "]
    text = Database.sqlite(tmp_path / "unknown.sqlite", {"open": "all", "rules": rules}).overview()
    assert "<rules_of_the_company>\n- Sales are without tax.\n- A test order never counts.\n</rules_of_the_company>" in text
    assert "rules_of" not in db.overview()
    with pytest.raises(ValueError, match="list of sentences"):
        Database.sqlite(tmp_path / "unknown.sqlite", {"open": "all", "rules": "x"}).overview()


@pytest.mark.parametrize("name, values, scale", [
    ("vat_rate", [1, 10, 20], "divided by 100.0"), ("kdv_orani", [1.0, 20.0], "divided by 100.0"), ("discount", [0, 0.1, 0.25], "a part of 1"),
    ("exchange_rate", [30.5, 140.2], ""), ("amount", [1, 20], ""), ("rate", ["A"], ""), ("rate", [0, 0], ""), ("rate", [], "")])
def test_our_code_says_if_a_rate_is_a_percent_or_a_part(name, values, scale):
    found = scan.look(name, "REAL", False, values)
    assert scale in found.scale and bool(found.scale) == bool(scale)
    result, _ = scan.catalog({"t": {name: found}}, {})
    assert result["tables"].get("t", {"columns": {}})["columns"] == ({name: found.scale} if scale else {})


@pytest.mark.parametrize("name", ["MAASI", "NETMAAS", "maaslar", "salaries", "KIMLIGI", "telefonu", "SOYADI", "VERGI_NUMARASI", "vergi_no", "mezhep", "sendika_uyesi",
                                  "marital_status", "plaka", "cep"])
def test_names_with_an_ending_or_a_special_category(name):
    assert scan.sensitive_name(name)


@pytest.mark.parametrize("name", ["primary_type", "kargo", "kanal", "para_birimi", "stok_adi", "Enrollment (Ages 5-17)", "miktar", "vade_tarihi", "tanim"])
def test_normal_names_stay_open(name):
    assert not scan.sensitive_name(name)


@pytest.mark.parametrize(("name", "values", "sent"), [
    ("satici", ["AHMET ÖRNEK", "AYŞE DENEME"], False), ("created_by", ["ayse.deneme", "ali.ornek"], False), ("sofor", ["Hasan", "Osman"], False),
    ("firma", ["ACME", "GLOBEX"], False), ("brut", [45000, 52000], False), ("cep2", ["5321234567", "5339876543"], False), ("host", ["10.20.30.40", "10.20.30.41"], False),
    ("yontem", ["Nakit", "Havale"], True), ("order_status", ["shipped", "open"], True), ("x", ["S", "I"], True), ("para", ["TRY", "USD"], True), ("pasif", [0, 1], True),
    ("kdv_orani", [1, 10, 20], True), ("ok", ["true", "false"], True)])
def test_only_harmless_values_leave_this_computer(name, values, sent):
    found = scan.look(name, "", False, values * 20)
    assert bool(found.codes) is sent


def test_a_copy_is_closed_also_with_few_values_but_not_by_chance():
    def column(why="", codes=()):
        return scan.Column("", closed=why, codes=list(codes))
    pay, cost = [41000, 45500, 52300, 61000, 78900, 99100] * 9, [i * 7 % 499 + 2 for i in range(498)]
    rows = {("t", "maas"): pay, ("t", "seviye"): pay, ("u", "maliyet"): cost, ("u", "kopya"): cost, ("s", "miktar"): [i % 100 + 2 for i in range(498)]}
    found = {"t": {"maas": column("pay"), "seviye": column(codes=pay[:6])}, "u": {"maliyet": column("cost"), "kopya": column()}, "s": {"miktar": column()}}
    scan._copies(rows, found)
    assert found["t"]["seviye"].closed and found["u"]["kopya"].closed and not found["s"]["miktar"].closed


@pytest.mark.parametrize("value", [{"a": 1}, ["a", "b"]])
def test_json_and_lists_are_a_question_for_a_person(value):
    assert scan.look("data", "JSONB", False, [value, None]).ask


def test_the_catalog_holds_the_agreed_values_and_no_later_one(db, tmp_path):
    result, _ = scan.catalog(scan.facts(db), {})
    assert result["tables"]["orders"]["values"] == {"kind": ["R", "S"], "state": ["paid"]}


def test_a_key_that_looks_like_a_phone_number_is_a_question_for_the_person():
    """A school code such as 01100170109835 is not a phone number, but an identity number can be a key too. So it stays closed."""
    codes = [f"0110017{n:07}" for n in range(200)]
    key = look("CDSCode", "TEXT", True, codes)
    assert key.closed and key.ask and "join" in key.closed
    plain = look("x7", "TEXT", False, codes)
    assert plain.closed and not plain.ask
    named = look("phone", "TEXT", True, codes)
    assert named.closed and not named.ask


def test_a_time_of_the_day_is_open():
    assert look("Time", "TEXT", False, ["09:41:00", "10:03:00", "23:59:59"] * 5).format == "HH:MM:SS"
    assert look("starts", "TEXT", False, ["09:41", "10:03"] * 5).format == "HH:MM"


def test_the_format_says_if_a_t_stands_between_the_date_and_the_time():
    assert look("event_date", "TEXT", False, ["2020-03-10T12:00:00", "2019-10-08T12:00:00"] * 5).format == "YYYY-MM-DDTHH:MM:SS"
    assert look("event_date", "TEXT", False, ["2020-03-10 12:00:00"] * 5).format == "YYYY-MM-DD HH:MM:SS"


CLUB = {"member": {
    "member_id": look("member_id", "TEXT", True, ["recABxYz", *(f"rec{i:02}xYz" for i in range(40))]),
    "size": look("size", "TEXT", False, ["Large", "Medium", "Small", "Tiny"] * 10),
    "position": look("position", "TEXT", False, ["Vice President", "Member"] * 20),
    "number": look("number", "TEXT", False, [f"{i:04}" for i in range(40)]),
    "town": look("town", "TEXT", False, [f"Town {i}" for i in range(40)]),
    "salary": look("salary", "REAL", False, [5000.5 + i for i in range(40)])},
    "event": {"event_id": look("event_id", "TEXT", True, ["recABaBc", *(f"rec{i:02}aBc" for i in range(40))])}}


def club():
    return copy.deepcopy(CLUB)


def tick(page, *starts):
    lines = page.splitlines()
    for start in starts:
        [i] = [i for i, line in enumerate(lines) if line.startswith(f"- [ ] {start}")]
        lines[i] = lines[i].replace("[ ]", "[x]", 1)
    return "\n".join(lines)


def opened(found):
    return {f"{t}.{c}" for t, columns in found.items() for c, f in columns.items() if not f.closed}


def test_nothing_opens_without_a_tick():
    found = club()
    assert opened(found) == set() and scan.open_ticked(found, scan.decisions(found)) == [] and opened(found) == set()


def test_one_box_opens_a_group_and_no_sensitive_column():
    found = club()
    page = scan.decisions(found)
    assert scan.open_ticked(found, tick(page, "**all 2 columns")) == []
    assert opened(found) == {"member.member_id", "event.event_id"}
    assert "**all" not in page.split("## One by one")[1]  # names and sensitive columns have no box for all


def test_a_person_can_open_single_columns_and_the_model_then_sees_their_codes():
    found = club()
    page = scan.decisions(found)
    assert '`member`.`size`: values: ["Large", "Medium", "Small", "Tiny"]' in page and '`member`.`position`: values: ["Member", "Vice President"]' in page.split("## One by one")[1]
    assert scan.open_ticked(found, tick(page, "`member`.`size`", "`member`.`town`", "`member`.`salary`")) == []
    assert opened(found) == {"member.size", "member.town", "member.salary"}
    assert found["member"]["size"].codes == ["Large", "Medium", "Small", "Tiny"] and not found["member"]["town"].codes


def test_a_tick_does_not_open_a_column_that_looks_sensitive_now():
    page = tick(scan.decisions(club()), "**all 2 columns", "`member`.`town`")
    found = club()
    found["event"]["event_id"] = look("event_id", "TEXT", True, [f"ada{i}@mail.example" for i in range(40)])
    found["member"]["town"] = look("town", "TEXT", False, [f"ada{i}@mail.example" for i in range(40)])
    assert sorted(scan.open_ticked(found, page)) == ["event.event_id", "member.town"]
    assert opened(found) == {"member.member_id"}


def test_the_name_of_a_column_cannot_write_its_own_box():
    found = {"t": {"x`: 1\n- [x] `t`.`salary": look("x", "TEXT", False, ["Ada Lovelace", "Bob Hope"]), "salary": look("salary", "REAL", False, [1.5, 2.5])}}
    page = scan.decisions(found)
    assert "[x] `t`" not in page and "1 closed columns have a name" in page
    assert scan.open_ticked(found, page) == [] and opened(found) == set()


def test_the_first_run_sends_nothing_and_the_second_run_uses_the_ticks(db, tmp_path, monkeypatch):
    client = run(db, tmp_path, monkeypatch, "y")
    page = tmp_path / "new.open.md"
    with pytest.raises(SystemExit, match="Nothing was sent"):
        scan.main()
    assert client.calls == [] and page.stat().st_mode & 0o777 == 0o600
    page.write_text(tick(page.read_text(), "`clients`.`title`"))
    scan.main()
    sent = client.calls[0]["messages"][1]["content"]
    assert "- title: TEXT" in sent and "Secret Buyer" not in sent and "salary" not in sent
    assert "title" in json.loads((tmp_path / "new.json").read_text())["tables"]["clients"]["open"]


@pytest.mark.parametrize(("name", "key", "values", "kind"), [
    ("id", True, ["Ada Lovelace", "Grace Hopper"], "one"), ("id", True, ["lovelace", "einstein"], "one"), ("id", True, ["reck1zXtA", "recQWErty"] * 9, "one"),
    ("id", True, ["reck1zXtA", "rec2WErty", "recABCDEf"], "key"), ("driver_team", False, ["Hasan Usta", "Ali Usta"] * 9, ""), ("lap", False, ["1:38.109", "+5.4"], "digits"),
    ("x", False, ["12a", "13b", "someone"], "one"), ("place", False, ["Unified School", "High School"] * 9, "one"), ("place", False, ["PO box", "unique"] * 9, "few")])
def test_the_group_of_a_question(name, key, values, kind):
    found = look(name, "TEXT", key, values)
    assert found.closed and found.kind == kind and found.ask is bool(kind)


def test_the_same_number_in_several_tables_is_one_question():
    def key():
        return look("CDSCode", "TEXT", True, [f"0110017{n:07}" for n in range(50)])
    found = {"schools": {"CDSCode": key()}, "scores": {"CDSCode": key(), "cds": key()}}
    page = scan.decisions(found)
    assert "- [ ] `schools`.`CDSCode`, `scores`.`CDSCode`: " in page and "**all" not in page
    scan.open_ticked(found, tick(page, "`schools`.`CDSCode`"))
    assert opened(found) == {"schools.CDSCode", "scores.CDSCode"}


def test_a_long_text_does_not_stop_the_scan():
    start = time.monotonic()
    assert look("x", "TEXT", False, ["a" * 200_000]).closed and time.monotonic() - start < 2
    assert scan.sensitive_values(["write to ada@mail.example now"]) == "email addresses"


def test_the_page_says_when_it_does_not_show_each_value():
    found = {"t": {"source": look("source", "TEXT", False, ["dues"] * 30 + ["gift from ada"])}}
    page = scan.decisions(found)
    assert '`t`.`source`: 2 different values, the frequent ones: ["dues"]' in page and "ada" not in page


def number(**more):
    return scan.Column("REAL", **more)


def test_finds_columns_that_people_can_mix_up():
    day = scan.Column("TEXT", format="YYYY-MM-DD")
    found = {
        "orders": {"id": number(key=True), "order_date": day, "delivery_date": scan.Column("DATE"), "list_price": number(), "sale_price": number(),
                   "status": scan.Column("TEXT"), "name": scan.Column("TEXT")},
        "invoices": {"id": number(key=True), "Status": scan.Column("TEXT"), "name": scan.Column("TEXT"), "invoice_date": day},
        "scores": {"Count (K-12)": number(), "Count (Ages 5-17)": number(), "weight": number(), "A2": number(), "A3": number()},
    }
    assert scan.alike(found) == [
        ["orders.order_date", "orders.delivery_date"],
        ["orders.list_price", "orders.sale_price"],
        ["scores.Count (K-12)", "scores.Count (Ages 5-17)"],
        ["orders.status", "invoices.Status"],
    ]


def test_a_closed_column_is_never_in_a_group():
    found = {"orders": {"list_price": number(), "cost_price": number(closed="a business secret"), "sale_price": number(closed="?", ask=True)}}
    assert scan.alike(found) == []


def test_a_long_row_of_columns_is_a_pattern_and_not_a_mix_up():
    assert scan.alike({"games": {f"player_{c}": number() for c in "abcdefg"}}) == []


def test_the_page_asks_which_column_a_word_means(db):
    found = {"orders": {"list_price": number(), "sale_price": number()}}
    page = scan.review(found, [], [])
    assert "- [ ] `orders.list_price` or `orders.sale_price`" in page
