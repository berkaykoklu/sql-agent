"""The agent and the approved formulas (sqlagent/formulas.py)."""
import pytest
from test_agent import FakeClient, call, reply
from test_formulas import METRICS, NET, RETURNED, SALES, opened, path, shop  # noqa: F401 - fixtures

from demo.make_demo import make
from sqlagent.agent import agent
from sqlagent.catalog import load
from sqlagent.db import Database
from sqlagent.sources import assumed_rates

GOOD, WRONG = f"SELECT METRIC(net_revenue) {SALES}", f"SELECT METRIC(net_revenue) {RETURNED}"


def test_the_map_names_the_formulas_but_does_not_show_them(shop):  # noqa: F811
    text = shop.overview()
    block = text[text.index("<formulas>"):text.index("</formulas>")]
    assert "- METRIC(net_revenue): net ciro, net satış; EUR. Without cancelled orders. Needs in the same FROM: order_items, orders\n" in block
    assert "- METRIC(buyers): n Needs in the same FROM: orders\n" in block
    assert "Never write such a formula yourself" in block and "SUM(" not in text


def test_a_table_list_shows_only_its_own_formulas(path):  # noqa: F811
    text = Database.sqlite(path, load("demo/shop.json") | {"metrics": METRICS}, tables=["orders"]).overview()
    assert "METRIC(buyers)" in text and "net_revenue" not in text


def test_the_map_without_formulas_does_not_change(path):  # noqa: F811
    catalog: dict = load("demo/shop.json") | {"metrics": {}}
    without = {key: value for key, value in catalog.items() if key != "metrics"}
    text = Database.sqlite(path, catalog).overview()
    assert text == Database.sqlite(path, without).overview() and "formulas" not in text


def test_a_try_of_the_agent_runs_the_formula(shop):  # noqa: F811
    client = FakeClient([reply(tool_calls=[call("run_sql", {"query": GOOD}, "a"), call("run_sql", {"query": WRONG}, "b")]), reply(f"<sql>{GOOD}</sql>")])
    r = agent(client, "net ciro?", "", shop)
    [[total]] = shop.execute(f"SELECT SUM(i.quantity * i.unit_price) {SALES} WHERE o.status <> 'X'")
    assert r.steps[0]["output"] == f"({total},)"
    assert r.steps[1]["output"].startswith("ERROR: METRIC(net_revenue) counts a row of order_items more than one time")
    assert shop.execute(r.sql) == [(total,)] and "METRIC" not in r.sql
    assert r.written == GOOD and r.formulas == ["net_revenue"] and not r.problem


def test_a_wrong_last_query_gets_one_more_turn(shop):  # noqa: F811
    client = FakeClient([reply(f"<sql>{WRONG}</sql>"), reply(f"<sql>{GOOD}</sql>")])
    r = agent(client, "net ciro?", "", shop)
    assert r.written == GOOD and r.sql and not r.problem
    *_, said, turn = client.calls[1]["messages"]
    assert said == {"role": "assistant", "content": f"<sql>{WRONG}</sql>"} and "more than one time" in turn["content"]


def test_a_query_that_stays_wrong_does_not_run(shop):  # noqa: F811
    client = FakeClient([reply(f"<sql>{WRONG}</sql>"), reply(f"<sql>{WRONG}</sql>")])
    r = agent(client, "net ciro?", "", shop)
    assert r.sql == "" and not r.no_answer and "more than one time" in r.problem and r.formulas == [] and len(client.calls) == 2


def test_a_query_at_the_step_limit_gets_the_formula_too(shop):  # noqa: F811
    client = FakeClient([reply(tool_calls=[call("run_sql", {"query": GOOD})]), reply(tool_calls=[call("run_sql", {"query": GOOD})]), reply("")])
    r = agent(client, "net ciro?", "", shop, max_steps=1)
    assert r.exhausted and r.written == GOOD and "SUM(" in r.sql


@pytest.mark.parametrize(("second", "sql"), [(GOOD, True), (WRONG, False)])
def test_a_second_look_can_use_a_formula(shop, second, sql):  # noqa: F811
    client = FakeClient([reply("<no_answer>no revenue</no_answer>"), reply(f"<sql>{second}</sql>"), reply(f"<sql>{second}</sql>")])
    r = agent(client, "net ciro?", "", shop)
    assert bool(r.sql) == sql and r.no_answer == ("" if sql else "no revenue") and not r.problem


def test_a_revision_that_is_not_kept_brings_the_old_formula_back(shop):  # noqa: F811
    client = FakeClient([reply(f"<sql>{GOOD}</sql>"), reply("<verdict>REVISE</verdict><requirement>net ciro</requirement><problem>p</problem><fix>f</fix>"), reply("<sql>SELECT name FROM products WHERE 1 = 0</sql>")])
    r = agent(client, "net ciro?", "", shop, critic_rounds=1)
    assert r.reverted and r.written == GOOD and r.formulas == ["net_revenue"] and "SUM(" in r.sql


def test_a_number_of_a_formula_is_not_an_assumption(tmp_path):
    make(tmp_path / "shop.sqlite")
    db = opened(tmp_path / "shop.sqlite", {"with_tax": NET | {"sql": "SUM(order_items.unit_price * 1.19)"}})
    assert assumed_rates("SELECT SUM(unit_price * 1.19), SUM(unit_price * 1.07) FROM order_items", db, []) == ["1.07"]
