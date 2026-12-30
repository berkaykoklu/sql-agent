"""Write a sentence for the correct result of mini-dev questions and of the demo questions, and show all of them.

    PYTHONPATH=. uv run --env-file .env python scripts/check_sentence.py --sample 100 --out sentences.jsonl

The SQL is the reference SQL, so each fault is a fault of the sentence. Cost: about $0.0001 for each question.
"""
import argparse
import json
import random
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sqlagent.db as dbmod
from demo.check import CONVERSATION
from demo.make_demo import make
from sqlagent.db import Database, QueryError, bird
from sqlagent.model import LUNA
from sqlagent.sentence import sentence

TURKISH = [  # questions of a visitor for the demo database
    ("2026'da her ay kaç sipariş aldık?", "SELECT strftime('%Y-%m', order_date), count(*) FROM orders WHERE order_date >= '2026-01-01' GROUP BY 1"),
    ("En çok sipariş hangi şehirden geliyor, kaç tane?", "SELECT city, count(*) FROM orders JOIN customers USING (customer_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ("Ürünlerin ortalama fiyatı ne kadar?", "SELECT avg(unit_price) FROM order_items"),
    ("Siparişlerin yüzde kaçı iptal edildi?", "SELECT 100.0 * sum(status = 'X') / count(*) FROM orders"),
    ("En çok iade edilen 3 ürün hangisi?", "SELECT name FROM returns JOIN products USING (product_id) GROUP BY 1 ORDER BY sum(quantity) DESC LIMIT 3"),
    ("Şehirlere göre müşteri sayısı nedir?", "SELECT city, count(*) FROM customers GROUP BY 1"),
    ("Kanallara göre sipariş sayısı?", "SELECT channel, count(*) FROM orders GROUP BY 1"),
    ("İlk siparişimiz ne zaman geldi?", "SELECT min(order_date) FROM orders"),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=100)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    client = LUNA.client()

    def one(item):
        question, sql, db = item
        try:
            columns, rows = db.fetch(sql)
        except QueryError as e:
            return {"question": question, "state": f"no result: {e}"}
        if not rows:
            return {"question": question, "state": "no rows"}
        shown, cost, raw = sentence(client, question, [], columns, rows, sql=sql)
        return {"question": question, "columns": columns, "rows": rows[:20], "of": len(rows), "text": raw,
                "state": "shown" if shown else "wrong number or too long" if raw else "needs a table", "cost": cost}

    with tempfile.TemporaryDirectory() as folder:
        make(Path(folder) / "shop.sqlite")
        shop = Database.sqlite(Path(folder) / "shop.sqlite")
        examples = json.loads((Path(__file__).parent.parent / "demo" / "questions.json").read_text())
        items = [(q, sql, shop) for q, sql in examples.items() if sql] + [(q, sql, shop) for q, sql, _ in CONVERSATION] + [(*item, shop) for item in TURKISH]
        for q in random.Random(args.seed).sample(json.loads((dbmod.DB_DIR.parent / "mini_dev_sqlite.json").read_text()), args.sample):
            items.append((q["question"], q["SQL"], bird(q["db_id"])))
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(one, items))
    args.out.write_text("".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in results))
    print(Counter(r["state"].split(":")[0] for r in results), f"cost ${sum(r.get('cost', 0) for r in results):.4f}")


if __name__ == "__main__":
    main()
