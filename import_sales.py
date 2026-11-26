from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

from recommender import SEGMENTS, write_json


def rows_with_columns(sheet, columns: tuple[str, ...]):
    rows = sheet.values
    header = next(rows, ())
    missing = set(columns) - set(header)
    if missing:
        raise ValueError(f"Missing columns in {sheet.title}: {', '.join(sorted(missing))}")
    positions = [header.index(column) for column in columns]
    for row_number, row in enumerate(rows, start=2):
        if any(value is not None for value in row):
            yield row_number, tuple(row[position] for position in positions)


def import_workbook(path: Path) -> tuple[dict, dict]:
    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        clients = {}
        for line, (client, segment) in rows_with_columns(workbook["Клиенты"], ("client_id", "client_group")):
            if not isinstance(client, str) or not client or segment not in SEGMENTS or client in clients:
                raise ValueError(f"Invalid or duplicate client at row {line}")
            clients[client] = segment

        products = {}
        baskets = defaultdict(set)
        order_weeks = defaultdict(set)
        order_clients = {}
        sales_count = 0
        columns = ("order_id", "client_id", "order_week", "item_id", "sku", "item_name")
        for line, (order, client, week, item, sku, name) in rows_with_columns(workbook["Продажи"], columns):
            if not all(isinstance(value, str) and value.strip() for value in (order, client, item, name)):
                raise ValueError(f"Missing sales identity or product name at row {line}")
            if client not in clients or order_clients.setdefault(order, client) != client:
                raise ValueError(f"Unmatched or inconsistent order customer at row {line}")
            try:
                day = week.date() if isinstance(week, datetime) else date.fromisoformat(str(week))
            except ValueError as error:
                raise ValueError(f"Invalid order week at row {line}") from error
            if day.weekday() != 0:
                raise ValueError(f"Order week must start on Monday at row {line}")
            week_key = day.isoformat()
            sku = str(sku).strip() if sku is not None else ""
            previous = products.get(item)
            if previous and sku != previous["sku"]:
                raise ValueError(f"Conflicting SKU for a product at row {line}")
            if not previous or (week_key, name) < (previous["available_from"], previous["name"]):
                products[item] = {"id": item, "name": name, "family": item, "available_from": week_key, "sku": sku}
            baskets[order, client, week_key].add(item)
            order_weeks[order].add(week_key)
            sales_count += 1
    finally:
        workbook.close()

    if not baskets:
        raise ValueError("The workbook has no order lines.")
    orders = [
        {"id": f"{order}/{week}", "customer": client, "segment": clients[client], "date": week, "items": sorted(items)}
        for (order, client, week), items in sorted(baskets.items(), key=lambda entry: (entry[0][2], entry[0][0]))
    ]
    data = {
        "demo": False, "observed_through": orders[-1]["date"],
        "products": [products[item] for item in sorted(products)], "orders": orders, "links": [],
    }
    report = {
        "sales_rows": sales_count, "order_ids": len(order_clients), "order_week_baskets": len(orders),
        "orders_spanning_multiple_weeks": sum(len(weeks) > 1 for weeks in order_weeks.values()),
        "duplicate_basket_lines": sales_count - sum(len(order["items"]) for order in orders),
        "clients": dict(Counter(clients[client] for client in set(order_clients.values()))),
        "products": len(products), "first_week": orders[0]["date"], "last_week": orders[-1]["date"],
    }
    return data, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Normalize the Softline orders and customers workbook.")
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/dataset.json"))
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json":
        parser.error("The output must be a .json file.")
    try:
        data, report = import_workbook(args.workbook)
        write_json(args.output, data)
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, ensure_ascii=False))
