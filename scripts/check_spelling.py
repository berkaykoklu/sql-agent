"""Ask the real model questions with values that a person wrote differently, and compare each result with a reference query.

    PYTHONPATH=. uv run --env-file .env python scripts/check_spelling.py --repeat 3 --out spelling.jsonl

Cost: about $0.02.
"""
import argparse
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from demo.check import right
from demo.make_demo import make
from sqlagent.agent import agent
from sqlagent.catalog import load
from sqlagent.db import Database, QueryError
from sqlagent.model import LUNA

IN_CITY = "SELECT count(*) FROM customers WHERE city = '{}'"
PRODUCT = "SELECT price FROM products WHERE name = '{}'"
SOLD = "SELECT sum(quantity) FROM order_items JOIN products USING (product_id) WHERE name = '{}'"
QUESTIONS = [
    ("How many customers live in Istambul?", IN_CITY.format("Istanbul")),
    ("How many customers live in Berln?", IN_CITY.format("Berlin")),
    ("How many customers live in Amsterdm?", IN_CITY.format("Amsterdam")),
    ("How many customers live in Viena?", IN_CITY.format("Vienna")),
    ("İzmir'de kaç müşterimiz var?", IN_CITY.format("Izmir")),
    ("ıstanbulda kaç müşterimiz var?", IN_CITY.format("Istanbul")),
    ("Ankarada kaç müşteri yaşıyor?", IN_CITY.format("Ankara")),
    ("What is the price of the Trial Runner?", PRODUCT.format("Trail Runner")),
    ("What is the price of the Wirless Headphones?", PRODUCT.format("Wireless Headphones")),
    ("What is the price of the cofee grinder?", PRODUCT.format("Coffee Grinder")),
    ("What is the price of the T shirt made of cotton?", PRODUCT.format("Cotton T-shirt")),
    ("What is the price of the two person tent?", PRODUCT.format("Two-person Tent")),
    ("How many pieces of the Blutooth Speaker did we sell in all orders?", SOLD.format("Bluetooth Speaker")),
    ("How many pieces of the Canvas Slip on did we sell in all orders?", SOLD.format("Canvas Slip-on")),
    ("How many pieces of the Smartwatch did we sell in all orders?", SOLD.format("Smart Watch")),
    ("How many pieces of the Hiking Bagpack did we sell in all orders?", SOLD.format("Hiking Backpack")),
]

# the text of the tool was selected with the questions above; these came later
NEW = [
    ("How many customers live in Lodnon?", IN_CITY.format("London")),
    ("How many customers live in Ankkara?", IN_CITY.format("Ankara")),
    ("Viyenna'da kaç müşterimiz var?", IN_CITY.format("Vienna")),
    ("How many products are in the category Electroncis?", "SELECT count(*) FROM products WHERE category = 'Electronics'"),
    ("How many products are in the category Cloting?", "SELECT count(*) FROM products WHERE category = 'Clothing'"),
    ("How many customers are in the busness segment?", "SELECT count(*) FROM customers WHERE segment = 'business'"),
    ("How many returns have the reason 'wrong sise'?", "SELECT count(*) FROM returns WHERE reason = 'wrong size'"),
    ("What is the price of the Rain Jaket?", PRODUCT.format("Rain Jacket")),
    ("What is the price of the Powerbank?", PRODUCT.format("Power Bank")),
    ("What is the price of the Camping Stowe?", PRODUCT.format("Camping Stove")),
    ("Leather Bot kaç para?", PRODUCT.format("Leather Boot")),
    ("How many pieces of the Ceramik Mug did we sell in all orders?", SOLD.format("Ceramic Mug")),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    client = LUNA.client()
    with tempfile.TemporaryDirectory() as folder:
        make(Path(folder) / "shop.sqlite")
        shop = Database.sqlite(Path(folder) / "shop.sqlite", load(Path(__file__).parent.parent / "demo" / "shop.json"))
        full = Database.sqlite(Path(folder) / "shop.sqlite")  # for the reference queries: no private columns, so USING is allowed
        assert all(full.execute(sql)[0][0] for _, sql in QUESTIONS + NEW)

        def one(item):
            question, sql = item
            r = agent(client, question, "", shop, today=date(2026, 6, 15))
            try:
                ok = bool(r.sql) and right(shop.execute(r.sql), full.execute(sql))
            except QueryError:
                ok = False
            return {"question": question, "right": ok, "sql": r.sql, "no_answer": r.no_answer, "steps": r.steps, "cost": r.cost}

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(one, (QUESTIONS + NEW) * args.repeat))
    args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results))
    for question, _ in QUESTIONS + NEW:
        rows = [r for r in results if r["question"] == question]
        print(f"{sum(r['right'] for r in rows)} of {len(rows)}", question)
    late = [r["right"] for r in results if r["question"] in dict(NEW)]
    print(f"{sum(late)} of {len(late)} right in the new questions")
    print(f"{sum(r['right'] for r in results)} of {len(results)} right; {sum(len(r['steps']) for r in results) / len(results):.1f} steps; "
          f"{sum(bool(r['no_answer']) for r in results)} without an answer; cost ${sum(r['cost'] for r in results):.4f}")


if __name__ == "__main__":
    main()
