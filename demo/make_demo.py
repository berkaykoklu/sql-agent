"""Make demo/shop.sqlite: an invented online shop. All rows come from a random generator, so it has no personal data.

    python3 demo/make_demo.py
"""
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, full_name TEXT, email TEXT, city TEXT, segment TEXT, signup_date TEXT);
CREATE TABLE products (product_id INTEGER PRIMARY KEY, name TEXT, category TEXT, price REAL);
CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(customer_id),
  order_date TEXT, status TEXT, channel TEXT);
CREATE TABLE order_items (order_id INTEGER REFERENCES orders(order_id), product_id INTEGER REFERENCES products(product_id),
  quantity INTEGER, unit_price REAL, PRIMARY KEY (order_id, product_id));
CREATE TABLE returns (return_id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(order_id),
  product_id INTEGER REFERENCES products(product_id), return_date TEXT, quantity INTEGER, reason TEXT);
"""
PRODUCTS = {
    "Shoes": ["Trail Runner", "City Sneaker", "Leather Boot", "Canvas Slip-on", "Winter Boot"],
    "Clothing": ["Rain Jacket", "Wool Sweater", "Linen Shirt", "Denim Jeans", "Cotton T-shirt"],
    "Electronics": ["Wireless Headphones", "Desk Lamp", "Power Bank", "Bluetooth Speaker", "Smart Watch"],
    "Home": ["Coffee Grinder", "Ceramic Mug", "Wool Blanket", "Kitchen Scale", "Plant Pot"],
    "Outdoor": ["Two-person Tent", "Camping Stove", "Water Bottle", "Hiking Backpack", "Headlamp"],
}
PRICES = {"Shoes": (60, 160), "Clothing": (20, 120), "Electronics": (25, 220), "Home": (10, 80), "Outdoor": (15, 240)}
CITIES = {"Istanbul": 30, "Ankara": 16, "Izmir": 12, "Berlin": 14, "Vienna": 9, "London": 11, "Amsterdam": 8}
RETURN_RATE = {"Shoes": 0.17, "Clothing": 0.10, "Electronics": 0.05, "Home": 0.03, "Outdoor": 0.04}
START, END = date(2025, 1, 1), date(2026, 11, 30)


def pick(rng: random.Random, weights: dict):
    return rng.choices(list(weights), list(weights.values()))[0]


def make(path: Path) -> None:
    rng = random.Random(7)
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    signup = {}
    for c in range(1, 1201):
        signup[c] = START - timedelta(days=200) + timedelta(days=int(rng.random() * 850))
        conn.execute("INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?)",
                     (c, f"Customer {c}", f"customer{c}@example.com", pick(rng, CITIES),
                      pick(rng, {"consumer": 80, "business": 20}), signup[c].isoformat()))
    products: list[tuple[int, str, str, float]] = []
    for category, names in PRODUCTS.items():
        for name in names:
            low, high = PRICES[category]
            products.append((len(products) + 1, name, category, round(low + rng.random() * (high - low)) - 0.05))
    conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?)", products)
    returns = 0
    for order in range(1, 6001):
        customer = 1 + int(rng.random() ** 1.6 * 1200)  # a few customers order often
        first = max(START, signup[customer])
        day = first + timedelta(days=int(rng.random() * ((END - first).days + 1)))
        if day.month not in (11, 12) and rng.random() < 0.15:  # more orders before the holidays
            day = max(first, date(2025, 11, 1) + timedelta(days=int(rng.random() * 61)))
        recent = (END - day).days < 10
        status = pick(rng, {"D": 0, "S": 80, "P": 14, "X": 6} if recent else {"D": 93, "S": 0, "P": 0, "X": 7})
        conn.execute("INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
                     (order, customer, day.isoformat(), status, pick(rng, {"web": 50, "app": 38, "store": 12})))
        for product, _, category, price in rng.sample(products, pick(rng, {1: 45, 2: 32, 3: 16, 4: 7})):
            quantity = pick(rng, {1: 78, 2: 17, 3: 5})
            paid = round(price * (0.8 if day.month == 11 and day.day > 20 else 1), 2)  # a sale at the end of November
            conn.execute("INSERT INTO order_items VALUES (?, ?, ?, ?)", (order, product, quantity, paid))
            back = day + timedelta(days=3 + int(rng.random() * 25))
            if status == "D" and back <= END and rng.random() < RETURN_RATE[category]:
                returns += 1
                sized = category in ("Shoes", "Clothing")
                reason = pick(rng, {"wrong size": 60 if sized else 0, "damaged": 15, "changed mind": 20, "late delivery": 5})
                conn.execute("INSERT INTO returns VALUES (?, ?, ?, ?, ?, ?)",
                             (returns, order, product, back.isoformat(), 1 + int(rng.random() * quantity), reason))
    conn.commit()
    conn.close()


if __name__ == "__main__":
    make(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "shop.sqlite")
