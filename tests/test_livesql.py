import json
import time
from datetime import date, datetime
from decimal import Decimal

import pytest
from test_agent import FakeClient, reply

from demo.make_demo import make
from eval.livesql import DEV, HELD_OUT, catalog, covers, drafts, prepare, questions, same
from sqlagent.catalog import rules
from sqlagent.db import MAX_LINE, Database, QueryError

MEANINGS = {"shop|Returns|Fee": "REAL. Cost of one return.",
            "shop|Returns|profile": {"column_meaning": "JSONB column. History of the customer.",
                                     "fields_meaning": {"total": "BIGINT. Number of returns.", "money": {"paid": "REAL. Paid back."}}}}
KNOWLEDGE = [{"knowledge": "Net Loss", "description": "Lost money.", "definition": "Fee minus paid."},
             {"knowledge": "Long", "description": "d", "definition": "word " * 200}]


def test_a_json_column_keeps_the_meaning_of_each_field():
    entry = catalog(MEANINGS, KNOWLEDGE)["tables"]["Returns"]
    assert entry["columns"] == {"Fee": "REAL. Cost of one return.", "profile": "JSONB column. History of the customer."}
    assert "profile -> total: BIGINT. Number of returns." in entry["description"]
    assert "profile -> money -> paid: REAL. Paid back." in entry["description"]


def test_no_definition_is_cut():
    found = rules(catalog(MEANINGS, KNOWLEDGE))
    assert found[0] == "Net Loss: Lost money. Fee minus paid."
    assert all(len(r) <= MAX_LINE for r in found)
    assert sum(r.count("word") for r in found) == 200
    assert all(r.startswith("Long") for r in found[1:])


def test_a_catalog_without_definitions_or_with_hidden_rows():
    assert not rules(catalog(MEANINGS, []))
    assert catalog(MEANINGS, [], hidden=True)["rows"] == "hidden"


def test_a_long_note_of_a_column_is_in_the_text_that_the_agent_does_not_cut():
    entry = catalog({"shop|t|c": "x" * 299 + "END"}, [])["tables"]["t"]
    assert entry["description"].endswith("END")


GOOD = {"rows_of": "order_items", "note": "One value for each item.", "names": ["Item Total"], "sql": "order_items.quantity * order_items.unit_price"}


def test_a_draft_that_the_program_cannot_use_is_left_out(tmp_path):
    make(tmp_path / "shop.sqlite")
    db = Database.sqlite(tmp_path / "shop.sqlite", {"open": "all"})
    made = {"metrics": {"item_total": GOOD, "lost": GOOD | {"sql": "SUM(order_items.nothing)"}, "bad name": GOOD, "odd": "x", "two": GOOD | {"filter": "y"}}}
    client = FakeClient([reply(json.dumps(made))])
    found, refused, cost = drafts(client, db, [{"knowledge": "Item Total", "description": "What one item costs.", "definition": "price times quantity"}])
    assert found == {"item_total": GOOD} and set(refused) == {"lost", "bad name", "odd", "two"} and cost > 0
    [sent] = client.calls
    text = sent["messages"][1]["content"]
    assert "Item Total: What one item costs. price times quantity" in text and "unit_price" in text and "table order_items" in text
    assert db.catalog == {"open": "all"}


@pytest.mark.parametrize("text", ["", "{}", '{"metrics": {}}', '{"metrics": {"item_to'])
def test_a_reply_without_formulas_does_not_replace_the_earlier_file(tmp_path, text):
    make(tmp_path / "shop.sqlite")
    with pytest.raises(QueryError, match=r"cost \$"):
        drafts(FakeClient([reply(text)]), Database.sqlite(tmp_path / "shop.sqlite", {"open": "all"}), [])


def test_the_two_parts_share_no_database():
    assert not set(DEV) & set(HELD_OUT)


PUBLIC = [{"instance_id": f"{db}_{n}", "selected_database": db, "query": f"Q{n}", "category": kind, "high_level": n == 1,
           "conditions": {"decimal": 2, "distinct": False, "order": n == 1}}
          for db in ("a", "b") for n, kind in ((1, "Query"), (2, "Query"), (3, "Management"))]


def test_only_questions_of_the_named_databases_that_read_data():
    found = questions(PUBLIC, {"a_1": {"sol_sql": ["SELECT 1;"]}, "a_2": {"sol_sql": ["SELECT 2"]}}, ["a"])
    assert found == [
        {"question_id": "a_1", "db_id": "a", "difficulty": "high_level", "question": "Q1", "evidence": "", "SQL": "SELECT 1", "ordered": True},
        {"question_id": "a_2", "db_id": "a", "difficulty": "direct", "question": "Q2", "evidence": "", "SQL": "SELECT 2", "ordered": False}]


def test_a_question_without_one_reference_query_stops():
    with pytest.raises(SystemExit, match="a_2"):
        questions(PUBLIC, {"a_1": {"sol_sql": ["SELECT 1"]}, "a_2": {"sol_sql": ["SELECT 2", "SELECT 3"]}}, ["a"])


@pytest.mark.parametrize(("got", "gold", "ordered", "correct"), [
    ([(Decimal("1.005"),)], [(1.01,)], False, True),  # two decimals, half up
    ([(1.2,)], [(1.21,)], False, False),
    ([(datetime(2026, 1, 2, 3, 4),)], [(date(2026, 1, 2),)], False, True),
    ([({"b": 1.001, "a": [1]},)], [({"a": [1], "b": 1.0},)], False, True),
    ([(1,), (2,)], [(2,), (1,)], False, True),
    ([(1,), (2,)], [(2,), (1,)], True, False),  # the question asks for an order
    ([(1, "extra")], [(1,)], False, False),
    ([([date(2026, 1, 2)],)], [([date(2026, 1, 2)],)], False, True),
    ([(1e30,)], [(1e30,)], False, True),
    ([(float("nan"),)], [(1.0,)], False, False),
    ([], [], False, False),  # the official score never accepts an empty result
])
def test_the_score_follows_the_official_rules(got, gold, ordered, correct):
    assert same(got, gold, ordered) is correct


def test_prepare_writes_files_that_the_runner_reads(tmp_path):
    source, out = tmp_path / "hf", tmp_path / "ours"
    for db in (*DEV, *HELD_OUT):
        (source / db).mkdir(parents=True)
        (source / db / f"{db}_column_meaning_base.json").write_text(json.dumps(MEANINGS))
        (source / db / f"{db}_kb.jsonl").write_text("\n".join(map(json.dumps, KNOWLEDGE)))
    rows = [PUBLIC[0] | {"instance_id": f"{db}_1", "selected_database": db} for db in (*DEV, *HELD_OUT)]
    (source / "livesqlbench_data.jsonl").write_text("\n".join(map(json.dumps, rows)))
    gold = tmp_path / "gold.jsonl"
    gold.write_text("\n".join(json.dumps({"instance_id": r["instance_id"], "sol_sql": ["SELECT 1"]}) for r in rows))
    prepare(source, gold, out)
    assert {q["db_id"] for q in json.loads((out / "dev.json").read_text())} == set(DEV)
    assert {q["db_id"] for q in json.loads((out / "held_out.json").read_text())} == set(HELD_OUT)
    one = f"{DEV[0]}.json"
    assert json.loads((out / "hidden" / one).read_text())["rows"] == "hidden"
    assert "rules" not in json.loads((out / "no_definitions" / one).read_text())
    assert json.loads((out / "definitions" / one).read_text())["rules"]


@pytest.mark.parametrize(("got", "gold", "found"), [
    ([(7, "b", 2), (8, "a", 1)], [("a", 1), ("b", 2)], True),  # one more column, another order
    ([("b", 1), ("a", 2)], [("a", 1), ("b", 2)], False),  # the values are there, but in the wrong rows
    ([(0.95,)], [(0.90,)], False),
    ([("a",), ("a",)], [("a",)], False),
    ([("a",)], [("a", 1)], False),
    ([(1, 1)], [(1, 1)], True),
    ([], [], False),
])
def test_the_content_may_have_more_columns_but_no_other_value(got, gold, found):
    assert covers(got, gold) is found


def test_the_content_of_a_long_result_is_compared_fast():
    rows = [(n, str(n), n % 7) for n in range(50_000)]
    start = time.monotonic()
    assert covers(rows[::-1], [(b, a) for a, b, _ in rows])
    assert time.monotonic() - start < 5
