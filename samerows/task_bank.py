"""Rotating task bank: three schemas, seeded identifier/constant rotation.

Why rotation: a single static demo task (customers/orders) lets a miner
memorize one rewrite. ``rotate_task(seed)`` deterministically picks one
of three schemas and, per seed, renames every table/column/output-alias
identifier (synonym + random suffix, renamed consistently in DDL and
SQL) and randomizes the predicate constants (status literal, numeric
threshold). Same seed, same task, on every validator; a memorized
rewrite for one seed does not parse against another seed's identifiers.

Pattern choice, measured not assumed: each original uses correlated
scalar aggregate subqueries, whose rule rewrite is pre-aggregation
(``correlated_scalar_decorrelation`` in samerows.transforms). A
join+GROUP BY original that ``preaggregation_before_join`` improves on
large databases was rejected for the bank: on the Blue miner's edge-case
micro-databases that rewrite ties the original's logical work (10 vs
10 measured 2026-12-20), so the shipped self-verifying miner would echo
and earn zero on every such round. The correlated originals here are
strictly improved by the decorrelation rewrite both on the miner's
edge databases and on the larger generated databases below, which the
tests assert per schema.

Schemas are distinct from the static demo (customers/orders) and from
scripts/benchmark.py's billing/catalogue schemas.
"""
from __future__ import annotations

import hashlib
import random
import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

# Canonical template. Identifiers in ddl/original_sql are canonical
# names; rotate_task renames them through `synonyms` pools. Predicate
# constants are placeholders: __STATE__ (string literal, quotes included
# in the template) and __THRESHOLD__ (numeric literal).
# parent/child describe the two-table shape used to generate databases:
# (table, pk, label) and (table, pk, fk, amount, state), canonical names.
_TEMPLATES = [
    {
        "name": "ecommerce_storefront",
        "pattern": "correlated_scalar_decorrelation",
        "ddl": [
            "CREATE TABLE shoppers (shopper_id INTEGER PRIMARY KEY, "
            "home_region VARCHAR NOT NULL)",
            "CREATE TABLE purchases (purchase_id INTEGER PRIMARY KEY, "
            "shopper_id INTEGER NOT NULL, gross_amount DECIMAL(18,2) NOT NULL, "
            "fulfilment_state VARCHAR NOT NULL)",
        ],
        "original_sql": """
SELECT s.home_region,
       (SELECT SUM(p.gross_amount) FROM purchases p
        WHERE p.shopper_id = s.shopper_id
          AND p.fulfilment_state = '__STATE__') AS settled_total,
       (SELECT COUNT(*) FROM purchases p
        WHERE p.shopper_id = s.shopper_id) AS purchase_count
FROM shoppers s
""",
        "parent": ("shoppers", "shopper_id", "home_region"),
        "child": ("purchases", "purchase_id", "shopper_id",
                  "gross_amount", "fulfilment_state"),
        "state_pool": ["settled", "captured", "completed", "paid_out",
                       "fulfilled"],
        "other_states": ["pending", "refunded", "cancelled", "on_hold"],
        "threshold_pool": [],
        "synonyms": {
            "shoppers": ["shoppers", "buyers", "storefront_clients",
                         "purchasers", "retail_customers"],
            "purchases": ["purchases", "checkouts", "basket_orders",
                          "storefront_sales", "transactions"],
            "shopper_id": ["shopper_id", "buyer_ref", "client_key",
                           "purchaser_id", "customer_ref"],
            "home_region": ["home_region", "region_name", "market_area",
                            "sales_region", "territory"],
            "purchase_id": ["purchase_id", "checkout_ref", "sale_id",
                            "transaction_ref", "basket_id"],
            "gross_amount": ["gross_amount", "total_value", "sale_amount",
                             "basket_total", "charged_amount"],
            "fulfilment_state": ["fulfilment_state", "order_state",
                                 "checkout_status", "sale_state",
                                 "fulfilment_status"],
            "settled_total": ["settled_total", "captured_sum",
                              "completed_value", "paid_total"],
            "purchase_count": ["purchase_count", "checkout_count",
                               "sale_count", "order_total_count"],
        },
    },
    {
        "name": "saas_billing",
        "pattern": "correlated_scalar_decorrelation",
        "ddl": [
            "CREATE TABLE tenants (tenant_id INTEGER PRIMARY KEY, "
            "plan_tier VARCHAR NOT NULL)",
            "CREATE TABLE tenant_invoices (invoice_id INTEGER PRIMARY KEY, "
            "tenant_id INTEGER NOT NULL, billed_amount DECIMAL(18,2) NOT NULL, "
            "invoice_state VARCHAR NOT NULL)",
        ],
        "original_sql": """
SELECT t.plan_tier,
       (SELECT SUM(i.billed_amount) FROM tenant_invoices i
        WHERE i.tenant_id = t.tenant_id
          AND i.invoice_state = '__STATE__') AS collected_total,
       (SELECT AVG(i.billed_amount) FROM tenant_invoices i
        WHERE i.tenant_id = t.tenant_id
          AND i.invoice_state = '__STATE__') AS collected_average,
       (SELECT COUNT(*) FROM tenant_invoices i
        WHERE i.tenant_id = t.tenant_id) AS invoice_count
FROM tenants t
""",
        "parent": ("tenants", "tenant_id", "plan_tier"),
        "child": ("tenant_invoices", "invoice_id", "tenant_id",
                  "billed_amount", "invoice_state"),
        "state_pool": ["collected", "paid", "settled", "received",
                       "cleared"],
        "other_states": ["issued", "overdue", "voided", "draft"],
        "threshold_pool": [],
        "synonyms": {
            "tenants": ["tenants", "workspaces", "saas_accounts",
                        "subscriber_orgs", "billing_accounts"],
            "tenant_invoices": ["tenant_invoices", "billing_invoices",
                                "subscription_charges", "invoice_lines",
                                "charge_records"],
            "tenant_id": ["tenant_id", "workspace_ref", "account_key",
                          "org_id", "subscriber_ref"],
            "plan_tier": ["plan_tier", "tier_name", "subscription_plan",
                          "plan_name", "service_tier"],
            "invoice_id": ["invoice_id", "charge_ref", "billing_id",
                           "invoice_ref", "charge_id"],
            "billed_amount": ["billed_amount", "charge_value",
                              "invoice_total", "amount_due",
                              "billed_value"],
            "invoice_state": ["invoice_state", "billing_status",
                              "charge_state", "payment_state",
                              "invoice_status"],
            "collected_total": ["collected_total", "received_sum",
                                "paid_value", "cleared_total"],
            "collected_average": ["collected_average", "received_mean",
                                  "paid_average", "cleared_average"],
            "invoice_count": ["invoice_count", "charge_count",
                              "billing_count", "invoice_total_count"],
        },
    },
    {
        "name": "inventory_depot",
        "pattern": "correlated_scalar_decorrelation",
        "ddl": [
            "CREATE TABLE depots (depot_id INTEGER PRIMARY KEY, "
            "country_code VARCHAR NOT NULL)",
            "CREATE TABLE stock_movements (movement_id INTEGER PRIMARY KEY, "
            "depot_id INTEGER NOT NULL, units DECIMAL(18,2) NOT NULL, "
            "movement_state VARCHAR NOT NULL)",
        ],
        "original_sql": """
SELECT d.country_code,
       (SELECT SUM(m.units) FROM stock_movements m
        WHERE m.depot_id = d.depot_id
          AND m.movement_state = '__STATE__'
          AND m.units > __THRESHOLD__) AS shipped_units,
       (SELECT MAX(m.units) FROM stock_movements m
        WHERE m.depot_id = d.depot_id) AS largest_movement,
       (SELECT COUNT(*) FROM stock_movements m
        WHERE m.depot_id = d.depot_id) AS movement_count
FROM depots d
""",
        "parent": ("depots", "depot_id", "country_code"),
        "child": ("stock_movements", "movement_id", "depot_id",
                  "units", "movement_state"),
        "state_pool": ["shipped", "dispatched", "delivered", "exported",
                       "transferred"],
        "other_states": ["queued", "received", "damaged", "returned"],
        "threshold_pool": [2.5, 5.0, 7.5, 10.0, 12.5],
        "synonyms": {
            "depots": ["depots", "warehouses", "stock_sites",
                       "distribution_centres", "inventory_hubs"],
            "stock_movements": ["stock_movements", "inventory_moves",
                                "shipment_lines", "stock_transfers",
                                "goods_movements"],
            "depot_id": ["depot_id", "warehouse_ref", "site_key",
                         "hub_id", "centre_ref"],
            "country_code": ["country_code", "nation_code",
                             "country_name", "market_code",
                             "region_code"],
            "movement_id": ["movement_id", "transfer_ref", "shipment_id",
                            "move_ref", "line_id"],
            "units": ["units", "quantity", "unit_count", "item_quantity",
                      "stock_units"],
            "movement_state": ["movement_state", "transfer_status",
                               "shipment_state", "move_state",
                               "movement_status"],
            "shipped_units": ["shipped_units", "dispatched_quantity",
                              "moved_units", "exported_units"],
            "largest_movement": ["largest_movement", "max_transfer",
                                 "biggest_shipment", "peak_movement"],
            "movement_count": ["movement_count", "transfer_count",
                               "shipment_count", "move_count"],
        },
    },
]

TASK_NAMES = tuple(t["name"] for t in _TEMPLATES)
_BY_NAME = {t["name"]: t for t in _TEMPLATES}
_SUFFIX_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"


def _rng(*parts) -> random.Random:
    digest = hashlib.sha256(
        ":".join(str(p) for p in parts).encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _rename_sql(sql: str, mapping: dict[str, str]) -> str:
    """Rename table/column/output-alias identifiers via the AST.

    Table aliases (s, p, ...) are left alone: they are local to the
    query text, not schema identifiers a memorized rewrite could key
    on. Column references rename by column name; the FK column shares
    the parent PK's canonical name, so one mapping entry keeps both
    sides consistent.
    """
    tree = sqlglot.parse_one(sql, read="duckdb")
    for node in tree.walk():
        if isinstance(node, exp.Table):
            new = mapping.get(node.name.lower())
            if new:
                node.set("this", exp.to_identifier(new))
        elif isinstance(node, exp.ColumnDef):
            new = mapping.get(node.name.lower())
            if new:
                node.set("this", exp.to_identifier(new))
        elif isinstance(node, exp.Column):
            new = mapping.get(node.name.lower())
            if new:
                node.set("this", exp.to_identifier(new))
        elif isinstance(node, exp.Alias) \
                and not isinstance(node.parent, exp.Table):
            new = mapping.get(node.alias_or_name.lower())
            if new:
                node.set("alias", exp.TableAlias(
                    this=exp.to_identifier(new)))
    return tree.sql(dialect="duckdb")


@dataclass(frozen=True)
class Task:
    """One rotated task instance: schema + query + generation recipe."""
    name: str
    seed: int
    ddl: tuple[str, ...]
    allowed_tables: frozenset[str]
    original_sql: str
    pattern: str
    identifier_map: dict = field(default_factory=dict)
    constants: dict = field(default_factory=dict)
    _template: dict = field(default_factory=dict, repr=False,
                            compare=False)

    def hidden_databases(self, data_seed: int | None = None,
                         count: int = 3) -> list[list[str]]:
        """Deterministic databases for this task's (renamed) schema.

        Database 0 is empty tables, database 1 carries edge cases (a
        parent with no children, duplicate labels, boundary amounts,
        matching and non-matching states), the rest are seeded skewed
        data. ``data_seed`` defaults to the task seed; a validator that
        derives its hidden seed from a post-commit block hash should
        pass that derived seed so miners cannot pre-fit the data.
        """
        return generate_task_databases(self, self.seed
                                       if data_seed is None else data_seed,
                                       count=count)


def _build(template: dict, seed: int) -> Task:
    rng = _rng("samerows-task-bank", seed, template["name"])
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for canonical in sorted(template["synonyms"]):
        synonym = rng.choice(template["synonyms"][canonical])
        while True:
            suffix = "".join(rng.choice(_SUFFIX_ALPHABET)
                             for _ in range(4))
            renamed = f"{synonym}_{suffix}"
            if renamed not in used:
                break
        used.add(renamed)
        mapping[canonical] = renamed
    state = rng.choice(template["state_pool"])
    others = [s for s in template["other_states"] if s != state]
    rng.shuffle(others)
    constants = {"state": state, "other_states": others[:2]}
    sql = template["original_sql"].replace("__STATE__", state)
    if template["threshold_pool"]:
        threshold = rng.choice(template["threshold_pool"])
        constants["threshold"] = threshold
        sql = sql.replace("__THRESHOLD__", repr(threshold))
    ddl = tuple(_rename_sql(stmt, mapping) for stmt in template["ddl"])
    original_sql = _rename_sql(sql, mapping)
    parent_table, child_table = template["parent"][0], template["child"][0]
    return Task(
        name=template["name"], seed=int(seed), ddl=ddl,
        allowed_tables=frozenset({mapping[parent_table],
                                  mapping[child_table]}),
        original_sql=original_sql, pattern=template["pattern"],
        identifier_map=mapping, constants=constants,
        _template=template)


def task_for_schema(name: str, seed: int) -> Task:
    """The named schema at ``seed`` (identifier/constant rotation)."""
    if name not in _BY_NAME:
        raise ValueError(
            f"unknown task schema {name!r}; known: {', '.join(TASK_NAMES)}")
    return _build(_BY_NAME[name], seed)


def rotate_task(seed: int) -> Task:
    """Deterministically pick a schema by seed, then rotate it."""
    idx = _rng("samerows-task-bank-rotate", seed).randrange(
        len(_TEMPLATES))
    return _build(_TEMPLATES[idx], seed)


def _literal(value) -> str:
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return repr(value)


def _inserts(table: str, rows: list[tuple]) -> list[str]:
    out = []
    for start in range(0, len(rows), 500):
        chunk = rows[start:start + 500]
        values = ", ".join(
            "(" + ", ".join(_literal(v) for v in row) + ")"
            for row in chunk)
        out.append(f"INSERT INTO {table} VALUES {values}")
    return out


def generate_task_databases(task: Task, data_seed: int,
                            count: int = 3) -> list[list[str]]:
    """Seeded databases matching ``task``'s renamed schema.

    Values are generated here from the template recipe (never miner or
    Red input), so literal interpolation after escaping is safe; Red
    rows still travel structurally through the worker.
    """
    template = task._template or _BY_NAME[task.name]
    m = task.identifier_map
    parent_table = m[template["parent"][0]]
    child_table = m[template["child"][0]]
    state = task.constants["state"]
    others = task.constants["other_states"]
    rng = _rng("samerows-task-bank-data", data_seed, task.name,
               task.seed)
    label_cardinality = rng.randint(4, 7)

    databases: list[list[str]] = [list(task.ddl)]
    if count == 1:
        return databases
    # Edge database: parent 1 has no children (the inner-join trap),
    # duplicate labels, boundary amounts, both state classes.
    edge_parents = [(1, "label_x"), (2, "label_x"), (3, "label_y")]
    edge_children = [
        (1, 2, 0.0, state),
        (2, 2, 0.0, others[0]),
        (3, 3, 999999.99, others[-1]),
        (4, 3, -50.0, state),
    ]
    databases.append(list(task.ddl)
                     + _inserts(parent_table, edge_parents)
                     + _inserts(child_table, edge_children))
    while len(databases) < count:
        n_parents = rng.randint(40, 80)
        parents = [(pid, f"label_{rng.randint(0, label_cardinality - 1)}")
                   for pid in range(1, n_parents + 1)]
        n_children = rng.randint(2000, 5000)
        children = []
        for cid in range(1, n_children + 1):
            # Skew: 80% of children land on the first 5 parents.
            pid = (rng.randint(1, min(5, n_parents))
                   if rng.random() < 0.8
                   else rng.randint(1, n_parents))
            amount = round(rng.choice(
                [0.0, 0.5, 9.99, rng.uniform(0, 500)]), 2)
            child_state = rng.choice([state, state, others[0],
                                      others[-1]])
            children.append((cid, pid, amount, child_state))
        databases.append(list(task.ddl)
                         + _inserts(parent_table, parents)
                         + _inserts(child_table, children))
    return databases[:count]


# Guard against a template edit accidentally reintroducing the static
# demo identifiers (rotation must stay distinct from customers/orders).
assert not re.search(r"\b(customers|orders)\b",
                     " ".join(t["original_sql"] for t in _TEMPLATES))
