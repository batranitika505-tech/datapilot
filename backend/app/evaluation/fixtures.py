"""
Deterministic ground-truth fixture data and independent Python calculations
for Phase 17 evaluation.

Expected benchmark outputs are computed directly from these Python tuples
rather than by calling the NL-to-SQL generator under evaluation.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

# (id, name, region, segment)
CUSTOMERS: list[tuple[int, str, str, str]] = [
    (1, "Acme Labs", "North", "Enterprise"),
    (2, "Beacon Bio", "South", "MidMarket"),
    (3, "Crest Clinical", "North", "Enterprise"),
    (4, "Delta Diagnostics", "West", "SMB"),
]

# (id, sku, category, unit_price)
PRODUCTS: list[tuple[int, str, str, float]] = [
    (1, "RG-100", "Reagents", 120.0),
    (2, "RG-200", "Reagents", 250.0),
    (3, "INST-1", "Instruments", 1500.0),
    (4, "CONS-1", "Consumables", 45.0),
]

# (id, customer_id, order_date, status, notes)
ORDERS: list[tuple[int, int, date, str, str | None]] = [
    (101, 1, date(2025, 8, 15), "completed", "Q3 baseline order"),
    (102, 2, date(2025, 8, 28), "completed", None),
    (103, 1, date(2025, 9, 5), "completed", "Priority batch"),
    (104, 3, date(2025, 9, 14), "completed", "Expansion"),
    (105, 4, date(2025, 9, 22), "cancelled", "Customer cancelled"),
    (106, 2, date(2025, 10, 3), "completed", None),
    (107, 3, date(2026, 1, 10), "completed", "New year renewal"),
]

# (id, order_id, product_id, quantity, line_total)
ORDER_ITEMS: list[tuple[int, int, int, int, float]] = [
    (1, 101, 1, 5, 600.0),
    (2, 101, 4, 10, 450.0),
    (3, 102, 2, 2, 500.0),
    (4, 103, 3, 1, 1500.0),
    (5, 103, 1, 4, 480.0),
    (6, 104, 2, 4, 1000.0),
    (7, 105, 4, 8, 360.0),
    (8, 106, 1, 3, 360.0),
    (9, 107, 3, 2, 3000.0),
]

# (id, customer_id, run_date, group_name, yield_pct)
EXPERIMENTS: list[tuple[int, int, date, str, float]] = [
    (1, 1, date(2025, 8, 16), "Alpha", 94.5),
    (2, 2, date(2025, 8, 29), "Beta", 88.0),
    (3, 1, date(2025, 9, 6), "Alpha", 79.0),
    (4, 3, date(2025, 9, 15), "Beta", 82.0),
    (5, 2, date(2025, 10, 4), "Alpha", 95.0),
]

EVAL_DOCUMENTS: list[dict[str, str]] = [
    {
        "filename": "eval_reagent_protocol.txt",
        "title": "Reagent Batch Protocol Notes",
        "content": (
            "In September 2025, Alpha experienced a reagent batch supplier transition that "
            "coincided with lower observed assay yield_pct (79.0%). Standard calibration "
            "procedures were restored in October 2025."
        ),
    },
    {
        "filename": "eval_instrument_manual.txt",
        "title": "INST-1 Calibration Manual",
        "content": (
            "The INST-1 analyzer requires monthly optical alignment checks. Target ambient "
            "temperature is 21 degrees Celsius with humidity below 50 percent."
        ),
    },
    {
        "filename": "eval_shipping_faq.txt",
        "title": "Consumables Shipping Schedule",
        "content": (
            "Consumables SKU CONS-1 ships every Tuesday from the South warehouse. "
            "Orders above 500 units qualify for palletized freight."
        ),
    },
]


def _order_map() -> dict[int, tuple[int, int, date, str, str | None]]:
    return {o[0]: o for o in ORDERS}


def _product_map() -> dict[int, tuple[int, str, str, float]]:
    return {p[0]: p for p in PRODUCTS}


def _customer_map() -> dict[int, tuple[int, str, str, str]]:
    return {c[0]: c for c in CUSTOMERS}


def gt_orders_count_by_status() -> list[list]:
    counts: dict[str, int] = defaultdict(int)
    for o in ORDERS:
        counts[o[3]] += 1
    return [[k, counts[k]] for k in sorted(counts)]


def gt_completed_revenue_by_category() -> list[list]:
    omap = _order_map()
    pmap = _product_map()
    totals: dict[str, float] = defaultdict(float)
    for item in ORDER_ITEMS:
        o = omap[item[1]]
        if o[3] != "completed":
            continue
        cat = pmap[item[2]][2]
        totals[cat] += item[4]
    return sorted([[cat, round(val, 2)] for cat, val in totals.items()], key=lambda r: -r[1])


def gt_category_revenue_above_1500() -> list[list]:
    return [row for row in gt_completed_revenue_by_category() if row[1] > 1500.0]


def gt_customer_completed_order_stats() -> list[list]:
    cmap = _customer_map()
    omap = _order_map()
    order_totals: dict[int, float] = defaultdict(float)
    for item in ORDER_ITEMS:
        order_totals[item[1]] += item[4]
    cust_orders: dict[str, list[float]] = defaultdict(list)
    for o in ORDERS:
        if o[3] == "completed":
            cust_orders[cmap[o[1]][1]].append(order_totals[o[0]])
    rows = []
    for name in sorted(cust_orders):
        vals = cust_orders[name]
        rows.append([name, len(vals), round(sum(vals), 2), round(sum(vals) / len(vals), 2)])
    return sorted(rows, key=lambda r: -r[2])


def gt_orders_with_null_notes() -> list[list]:
    return [[o[0], o[4]] for o in ORDERS if o[4] is None]


def gt_completed_orders_2025_q3() -> list[list]:
    return [
        [o[0], o[2].isoformat()]
        for o in ORDERS
        if o[3] == "completed" and date(2025, 7, 1) <= o[2] <= date(2025, 9, 30)
    ]


def gt_monthly_completed_revenue_2025() -> list[list]:
    omap = _order_map()
    by_month: dict[str, float] = defaultdict(float)
    for item in ORDER_ITEMS:
        o = omap[item[1]]
        if o[3] == "completed" and o[2].year == 2025:
            ym = f"{o[2].year:04d}-{o[2].month:02d}-01"
            by_month[ym] += item[4]
    return [[m, round(by_month[m], 2)] for m in sorted(by_month)]


def gt_completed_orders_2026() -> list[list]:
    return [[o[0], o[2].isoformat()] for o in ORDERS if o[3] == "completed" and o[2].year == 2026]


def gt_enterprise_reagents_revenue_by_region() -> list[list]:
    cmap = _customer_map()
    omap = _order_map()
    pmap = _product_map()
    by_region: dict[str, float] = defaultdict(float)
    for item in ORDER_ITEMS:
        o = omap[item[1]]
        if o[3] != "completed":
            continue
        cust = cmap[o[1]]
        prod = pmap[item[2]]
        if cust[3] == "Enterprise" and prod[2] == "Reagents":
            by_region[cust[2]] += item[4]
    return [[reg, round(val, 2)] for reg, val in sorted(by_region.items())]


def gt_avg_yield_by_group() -> list[list]:
    groups: dict[str, list[float]] = defaultdict(list)
    for exp in EXPERIMENTS:
        groups[exp[3]].append(exp[4])
    return [[g, round(sum(vals) / len(vals), 2)] for g, vals in sorted(groups.items())]


def gt_reagent_products_filtered() -> list[list]:
    return [[p[1], p[3]] for p in PRODUCTS if p[2] == "Reagents" and 100.0 <= p[3] <= 300.0]


def gt_completed_orders_in_north_south() -> list[list]:
    cmap = _customer_map()
    return [
        [o[0], cmap[o[1]][2]]
        for o in ORDERS
        if o[3] == "completed" and cmap[o[1]][2] in ("North", "South")
    ]
