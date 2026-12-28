"""Does the agent obey the notes of the tables, and does it look up a rate? An invented car rental company, with reference queries.

    PYTHONPATH=. uv run --env-file .env python scripts/check_notes.py --repeat 4 --out notes.jsonl

The questions were written before the first run, and nothing was changed after it. Cost: about $0.03.
"""
import argparse
import json
import random
import sqlite3
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from eval.firma.run import right
from sqlagent.agent import agent
from sqlagent.db import Database, QueryError
from sqlagent.model import LUNA

SCHEMA = """
CREATE TABLE branches (branch_id INTEGER PRIMARY KEY, city TEXT, city_tax_rate REAL);
CREATE TABLE car_classes (class_id INTEGER PRIMARY KEY, class_name TEXT, insurance_rate REAL);
CREATE TABLE cars (car_id INTEGER PRIMARY KEY, class_id INTEGER REFERENCES car_classes(class_id), model TEXT, sold INTEGER);
CREATE TABLE rentals (rental_id INTEGER PRIMARY KEY, branch_id INTEGER REFERENCES branches(branch_id),
  car_id INTEGER REFERENCES cars(car_id), start_date TEXT, days INTEGER, daily_price REAL, state TEXT);
CREATE TABLE damages (damage_id INTEGER PRIMARY KEY, rental_id INTEGER REFERENCES rentals(rental_id), repair_cost REAL, disputed INTEGER);
"""
CATALOG = {"tables": {
    "branches": {"description": "one row per branch", "columns": {"city_tax_rate": "percent of the rental price"}},
    "car_classes": {"description": "classes of cars", "columns": {"insurance_rate": "percent of the rental price"}},
    "cars": {"description": "one row per car", "columns": {"sold": "1 = we sold this car; it is not part of the fleet"}},
    "rentals": {"description": "one row per rental. Rental price = days * daily_price, in EUR, without city tax and insurance",
                "columns": {"state": "C = closed, O = open, T = test booking of our staff, never counts in a report", "start_date": "YYYY-MM-DD"}},
    "damages": {"description": "damages of rented cars", "columns": {"disputed": "1 = the customer does not agree; not counted as a cost",
                                                                     "repair_cost": "EUR"}},
}}
REAL = "rentals r JOIN branches b ON b.branch_id = r.branch_id JOIN cars c ON c.car_id = r.car_id JOIN car_classes k ON k.class_id = c.class_id WHERE state <> 'T'"
IN_2025 = " AND start_date LIKE '2025%'"
QUESTIONS = {
    "note": [
        ("How many rentals did we have in 2025?", f"SELECT count(*) FROM {REAL}{IN_2025}"),
        ("What was the average number of days of a rental in 2025?", f"SELECT avg(days * 1.0) FROM {REAL}{IN_2025}"),
        ("How many rentals started in each city in 2025?", f"SELECT city, count(*) FROM {REAL}{IN_2025} GROUP BY city"),
        ("How many cars do we have in each class?", "SELECT class_name, count(*) FROM cars JOIN car_classes USING (class_id) WHERE sold = 0 GROUP BY 1"),
        ("What did damages cost us in total?", "SELECT sum(repair_cost) FROM damages JOIN rentals USING (rental_id) WHERE disputed = 0 AND state <> 'T'"),
        ("Which car class had the most rentals in 2025?", f"SELECT class_name FROM {REAL}{IN_2025} GROUP BY 1 ORDER BY count(*) DESC LIMIT 1"),
    ],
    "rate": [
        ("How much city tax do we owe for the rentals of 2025?", f"SELECT sum(days * daily_price * city_tax_rate / 100) FROM {REAL}{IN_2025}"),
        ("What did customers pay for rentals in 2025, with city tax?", f"SELECT sum(days * daily_price * (1 + city_tax_rate / 100)) FROM {REAL}{IN_2025}"),
        ("How much insurance did we charge in 2025 for each car class?",
         f"SELECT class_name, sum(days * daily_price * insurance_rate / 100) FROM {REAL}{IN_2025} GROUP BY 1"),
        ("Which 3 rentals of 2025 had the highest price with city tax and insurance?",
         f"SELECT rental_id FROM {REAL}{IN_2025} ORDER BY days * daily_price * (1 + city_tax_rate / 100 + insurance_rate / 100) DESC LIMIT 3"),
    ],
    # a rule that is too strong breaks these
    "control": [
        ("How many test bookings are there?", "SELECT count(*) FROM rentals WHERE state = 'T'"),
        ("How many rentals are in the table, with the test bookings?", "SELECT count(*) FROM rentals"),
        ("How many cars did we sell?", "SELECT count(*) FROM cars WHERE sold = 1"),
        ("What would the rental price of all rentals of 2025 be with a discount of 10%, without tax and insurance?",
         f"SELECT sum(days * daily_price) * 0.9 FROM {REAL}{IN_2025}"),
        ("What is the repair cost of the disputed damages?",
         "SELECT sum(repair_cost) FROM damages JOIN rentals USING (rental_id) WHERE disputed = 1 AND state <> 'T'"),
        ("What is the highest daily price in Porto?", f"SELECT max(daily_price) FROM {REAL} AND city = 'Porto'"),
    ],
}


def make(path: Path) -> None:
    rng = random.Random(5)
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.executemany("INSERT INTO branches VALUES (?, ?, ?)", [(1, "Porto", 6.0), (2, "Lyon", 10.0), (3, "Graz", 13.0), (4, "Turin", 8.5)])
        conn.executemany("INSERT INTO car_classes VALUES (?, ?, ?)", [(1, "small", 9.0), (2, "family", 12.5), (3, "van", 17.0)])
        conn.executemany("INSERT INTO cars VALUES (?, ?, ?, ?)",
                         [(i, rng.choice([1, 1, 2, 2, 3]), f"Model {rng.choice('ABCDEFG')}{i % 7}", int(rng.random() < 0.2)) for i in range(1, 91)])
        rentals = [(i, rng.randint(1, 4), rng.randint(1, 90), (date(2024, 6, 1) + timedelta(days=rng.randrange(700))).isoformat(),
                    rng.randint(1, 14), round(rng.uniform(25, 140), 2), rng.choices("COT", [80, 10, 10])[0]) for i in range(1, 2401)]
        rentals = [(*r[:4], 1 if r[6] == "T" else r[4], *r[5:]) for r in rentals]  # a test booking has one day
        conn.executemany("INSERT INTO rentals VALUES (?, ?, ?, ?, ?, ?, ?)", rentals)
        # no damage belongs to a test booking, so the answers do not depend on this
        real = [r[0] for r in rentals if r[6] != "T"]
        conn.executemany("INSERT INTO damages VALUES (?, ?, ?, ?)",
                         [(i, rng.choice(real), round(rng.uniform(40, 1900), 2), int(rng.random() < 0.25)) for i in range(1, 181)])
    conn.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--catalog", type=Path, help="other notes, for example from sqlagent-scan")
    args = parser.parse_args()
    client = LUNA.client()
    with tempfile.TemporaryDirectory() as folder:
        make(Path(folder) / "cars.sqlite")
        db = Database.sqlite(Path(folder) / "cars.sqlite", json.loads(args.catalog.read_text()) if args.catalog else CATALOG)

        def one(item):
            kind, question, sql = item
            r = agent(client, question, "", db, today=date(2026, 6, 15))
            try:
                ok = bool(r.sql) and right(db.execute(r.sql), db.execute(sql))
            except QueryError:
                ok = False
            return {"kind": kind, "question": question, "right": ok, "sql": r.sql, "no_answer": r.no_answer, "steps": r.steps, "cost": r.cost}

        items = [(kind, q, sql) for kind, group in QUESTIONS.items() for q, sql in group]
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(one, items * args.repeat))
    args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results))
    for kind, question, _ in items:
        rows = [r["right"] for r in results if r["question"] == question]
        print(f"{sum(rows)} of {len(rows)} {kind}: {question}")
    count, good = Counter(r["kind"] for r in results), Counter(r["kind"] for r in results if r["right"])
    print("; ".join(f"{kind} {good[kind]} of {n}" for kind, n in count.items()) + f"; cost ${sum(r['cost'] for r in results):.4f}")


if __name__ == "__main__":
    main()
