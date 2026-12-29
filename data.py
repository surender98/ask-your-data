"""Builds the sample database: two years of orders for a fictional retailer.

The data is generated from a fixed seed, so every run produces the same
database and the evaluation questions always have the same answers.
"""

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

SEED = 42
START = date(2024, 1, 1)
END = date(2025, 12, 31)
N_CUSTOMERS = 1200
N_ORDERS = 9000

REGIONS = ["North", "South", "East", "West"]

STORES = [
    ("Chennai", "South"), ("Bengaluru", "South"), ("Hyderabad", "South"), ("Kochi", "South"),
    ("Delhi", "North"), ("Jaipur", "North"), ("Lucknow", "North"),
    ("Kolkata", "East"), ("Bhubaneswar", "East"),
    ("Mumbai", "West"), ("Pune", "West"), ("Ahmedabad", "West"),
]

# name, category, unit price (INR), unit cost (INR)
PRODUCTS = [
    ("Steel Pressure Cooker 5L", "Kitchen", 2499, 1550),
    ("Non-stick Tawa", "Kitchen", 899, 520),
    ("Mixer Grinder 750W", "Appliances", 3999, 2900),
    ("Induction Cooktop", "Appliances", 2799, 2050),
    ("Air Fryer 4L", "Appliances", 6499, 4800),
    ("Electric Kettle", "Appliances", 1299, 830),
    ("Cotton Bedsheet Set", "Home Textiles", 1499, 700),
    ("Bath Towel Pack", "Home Textiles", 799, 390),
    ("Blackout Curtains", "Home Textiles", 1899, 1050),
    ("LED Desk Lamp", "Lighting", 1199, 640),
    ("Decorative Diya Set", "Lighting", 499, 210),
    ("String Lights 10m", "Lighting", 699, 330),
    ("Storage Box Set", "Storage", 1099, 560),
    ("Spice Rack", "Storage", 749, 360),
    ("Shoe Rack 4-tier", "Storage", 2199, 1380),
    ("Ceramic Dinner Set", "Dining", 3499, 2100),
    ("Glass Tumbler Set", "Dining", 599, 290),
    ("Stainless Steel Thali Set", "Dining", 1799, 1080),
]

SEGMENTS = [("Consumer", 0.70), ("Small Business", 0.20), ("Corporate", 0.10)]

# Relative order volume by month: a festive peak in October and November.
MONTH_WEIGHT = {1: 0.85, 2: 0.8, 3: 0.9, 4: 0.9, 5: 0.95, 6: 0.9,
                7: 0.95, 8: 1.05, 9: 1.1, 10: 1.6, 11: 1.5, 12: 1.15}

SCHEMA = """
CREATE TABLE regions (
    region_id   INTEGER PRIMARY KEY,
    region_name TEXT NOT NULL
);
CREATE TABLE stores (
    store_id  INTEGER PRIMARY KEY,
    city      TEXT NOT NULL,
    region_id INTEGER NOT NULL REFERENCES regions(region_id)
);
CREATE TABLE products (
    product_id   INTEGER PRIMARY KEY,
    product_name TEXT NOT NULL,
    category     TEXT NOT NULL,
    unit_price   REAL NOT NULL,
    unit_cost    REAL NOT NULL
);
CREATE TABLE customers (
    customer_id   INTEGER PRIMARY KEY,
    segment       TEXT NOT NULL,
    home_store_id INTEGER NOT NULL REFERENCES stores(store_id),
    signup_date   TEXT NOT NULL
);
CREATE TABLE orders (
    order_id    INTEGER PRIMARY KEY,
    order_date  TEXT NOT NULL,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    store_id    INTEGER NOT NULL REFERENCES stores(store_id),
    channel     TEXT NOT NULL,
    status      TEXT NOT NULL
);
CREATE TABLE order_items (
    order_id   INTEGER NOT NULL REFERENCES orders(order_id),
    product_id INTEGER NOT NULL REFERENCES products(product_id),
    quantity   INTEGER NOT NULL,
    discount   REAL NOT NULL
);
"""


def _weighted(rng, pairs):
    r = rng.random() * sum(w for _, w in pairs)
    for value, weight in pairs:
        r -= weight
        if r <= 0:
            return value
    return pairs[-1][0]


def _order_dates(rng):
    days = [START + timedelta(d) for d in range((END - START).days + 1)]
    # Volume grows about 15% from 2024 to 2025 and peaks at festival time.
    weights = [MONTH_WEIGHT[d.month] * (1.15 if d.year == 2025 else 1.0) for d in days]
    return sorted(rng.choices(days, weights=weights, k=N_ORDERS))


def build_database(path):
    """Create the sample database at `path` and return the path."""
    path = Path(path)
    if path.exists():
        path.unlink()
    rng = random.Random(SEED)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)

    conn.executemany("INSERT INTO regions VALUES (?, ?)",
                     [(i + 1, name) for i, name in enumerate(REGIONS)])
    region_id = {name: i + 1 for i, name in enumerate(REGIONS)}
    conn.executemany("INSERT INTO stores VALUES (?, ?, ?)",
                     [(i + 1, city, region_id[region]) for i, (city, region) in enumerate(STORES)])
    conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?)",
                     [(i + 1, *p) for i, p in enumerate(PRODUCTS)])

    store_weights = [1.6, 1.5, 1.2, 0.6, 1.7, 0.7, 0.6, 1.0, 0.5, 1.8, 1.0, 0.9]
    store_ids = list(range(1, len(STORES) + 1))
    customers = []
    for cid in range(1, N_CUSTOMERS + 1):
        signup = START - timedelta(days=rng.randint(0, 900)) + timedelta(days=rng.randint(0, 600))
        customers.append((cid, _weighted(rng, SEGMENTS),
                          rng.choices(store_ids, weights=store_weights)[0], signup.isoformat()))
    conn.executemany("INSERT INTO customers VALUES (?, ?, ?, ?)", customers)

    # Some products sell more in some months (lights at Diwali, kettles in winter).
    def product_weights(day):
        month = day.month
        w = [1.0] * len(PRODUCTS)
        for i, (name, category, _, _) in enumerate(PRODUCTS):
            if category == "Lighting" and month in (10, 11):
                w[i] = 3.5
            if name == "Decorative Diya Set" and month in (10, 11):
                w[i] = 6.0
            if name in ("Electric Kettle", "Induction Cooktop") and month in (11, 12, 1):
                w[i] = 1.8
            if name == "Air Fryer 4L" and day.year == 2024:
                w[i] = 0.8
        return w

    orders, items = [], []
    for oid, day in enumerate(_order_dates(rng), start=1):
        customer = customers[rng.randrange(N_CUSTOMERS)]
        online_share = 0.30 if day.year == 2024 else 0.38
        channel = "Online" if rng.random() < online_share else "Store"
        store = customer[2] if rng.random() < 0.85 else rng.choice(store_ids)
        return_rate = 0.09 if channel == "Online" else 0.04
        if STORES[store - 1][0] == "Kolkata":
            return_rate += 0.05  # one store with a quality problem worth finding
        r = rng.random()
        status = "Returned" if r < return_rate else ("Cancelled" if r < return_rate + 0.03 else "Delivered")
        orders.append((oid, day.isoformat(), customer[0], store, channel, status))

        pw = product_weights(day)
        for pid in set(rng.choices(range(1, len(PRODUCTS) + 1), weights=pw, k=rng.choice([1, 1, 1, 2, 2, 3]))):
            discount = rng.choice([0, 0, 0, 0.05, 0.1, 0.15])
            if day.month in (10, 11):
                discount = rng.choice([0.05, 0.1, 0.15, 0.2])
            items.append((oid, pid, rng.choice([1, 1, 1, 2, 2, 3, 4]), discount))

    conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)", orders)
    conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?)", items)
    conn.commit()
    conn.close()
    return path


if __name__ == "__main__":
    out = build_database("sample.db")
    conn = sqlite3.connect(out)
    for table in ("regions", "stores", "products", "customers", "orders", "order_items"):
        print(table, conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
