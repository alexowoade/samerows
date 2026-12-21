"""Deterministic hidden-database generator for the demo schema.

Same seed, same databases, on every validator. That property is what lets
honest validators derive identical weights. The demo schema has no
nullable columns, so NULL behaviour is exercised through empty-side joins
and SUM over no rows, which produce NULL. Duplicates appear in every
column the constraints allow (region, status, amount, customer_id).
"""
from __future__ import annotations

import random

from .tasks import DDL


def _insert_customers(rows: list[tuple[int, str]]) -> list[str]:
    return [
        f"INSERT INTO customers VALUES ({cid}, '{region}')"
        for cid, region in rows
    ]


def _insert_orders(rows: list[tuple[int, int, float, str]]) -> list[str]:
    return [
        f"INSERT INTO orders VALUES ({oid}, {cid}, {amount!r}, '{status}')"
        for oid, cid, amount, status in rows
    ]


def generate_databases(seed: int, count: int = 3) -> list[list[str]]:
    """Return `count` database setups (DDL + inserts) derived from seed.

    Database 0 is always empty tables. Database 1 always carries edge
    cases: a customer with no orders, boundary amounts, duplicate regions.
    Remaining databases are seeded random with skew: a few customers hold
    most orders.
    """
    rng = random.Random(seed)
    databases: list[list[str]] = [list(DDL)]
    if count == 1:
        return databases
    edge_customers = [(1, "region_x"), (2, "region_x"), (3, "region_y")]
    edge_orders = [
        (1, 2, 0.0, "paid"),          # boundary amount
        (2, 2, 0.0, "paid"),          # duplicate amount and status
        (3, 3, 999999.99, "open"),    # large boundary amount
        (4, 3, -50.0, "paid"),        # negative amount (refund-shaped)
    ]
    databases.append(list(DDL) + _insert_customers(edge_customers)
                     + _insert_orders(edge_orders))
    while len(databases) < count:
        n_customers = rng.randint(20, 60)
        customers = [
            (cid, f"region_{rng.randint(0, 4)}")
            for cid in range(1, n_customers + 1)
        ]
        n_orders = rng.randint(200, 800)
        orders = []
        for oid in range(1, n_orders + 1):
            # Skew: 80% of orders land on the first 5 customers.
            if rng.random() < 0.8:
                cid = rng.randint(1, min(5, n_customers))
            else:
                cid = rng.randint(1, n_customers)
            amount = round(rng.choice([0.0, 0.5, 9.99, rng.uniform(0, 500)]), 2)
            status = rng.choice(["paid", "paid", "open", "void"])
            orders.append((oid, cid, amount, status))
        databases.append(list(DDL) + _insert_customers(customers)
                         + _insert_orders(orders))
    return databases[:count]
