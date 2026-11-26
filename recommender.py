from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from itertools import permutations
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit


DEMO_FILE = Path(__file__).with_name("demo.json")
DEMO_DATE = date(2026, 3, 1)
SEGMENTS = ("B2B", "B2C")
MODES = ("popular", "history", "hybrid")
LINK_LABELS = {
    "accessory": "Совместимый аксессуар",
    "service": "Дополнительная услуга",
    "complement": "Дополнение к покупке",
}


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    family: str
    available_from: date
    available_until: date | None

    def available(self, at: date) -> bool:
        return self.available_from <= at and (
            self.available_until is None or at < self.available_until
        )


@dataclass(frozen=True)
class Order:
    id: str
    customer: str
    segment: str
    date: date
    items: tuple[str, ...]


@dataclass(frozen=True)
class CatalogLink:
    source: str
    target: str
    kind: str
    known_from: date
    evidence: str
    url: str | None


@dataclass(frozen=True)
class Dataset:
    demo: bool
    observed_through: date
    products: dict[str, Product]
    orders: list[Order]
    links: list[CatalogLink]


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False)
            stream.write("\n")
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load_dataset(path: Path) -> Dataset:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    demo = raw.get("demo") is True
    observed_through = date.fromisoformat(raw["observed_through"])
    products = {}
    for row in raw["products"]:
        product = Product(
            row["id"], row["name"], row["family"], date.fromisoformat(row["available_from"]),
            date.fromisoformat(row["available_until"]) if row.get("available_until") else None,
        )
        if not product.id or not product.family or not product.name or product.id in products:
            raise ValueError(f"Invalid or duplicate product: {product.id}")
        if product.available_until and product.available_until <= product.available_from:
            raise ValueError(f"Invalid availability interval: {product.id}")
        products[product.id] = product

    orders = []
    order_ids = set()
    segments = {}
    for row in raw["orders"]:
        items = row["items"]
        if not isinstance(items, list):
            raise ValueError(f"Order items must be a list: {row['id']}")
        order = Order(
            row["id"], row["customer"], row["segment"], date.fromisoformat(row["date"]),
            tuple(dict.fromkeys(items)),
        )
        if not order.id or not order.customer or not order.items or order.id in order_ids:
            raise ValueError(f"Invalid or duplicate order: {order.id}")
        if order.segment not in SEGMENTS or segments.setdefault(order.customer, order.segment) != order.segment:
            raise ValueError(f"Invalid or inconsistent customer segment: {order.id}")
        if order.date > observed_through:
            raise ValueError(f"Order after observation window: {order.id}")
        for item in order.items:
            if item not in products or not products[item].available(order.date):
                raise ValueError(f"Unknown or unavailable product {item} in order {order.id}")
        order_ids.add(order.id)
        orders.append(order)

    links = []
    for row in raw.get("links", []):
        link = CatalogLink(
            row["source"], row["target"], row["kind"], date.fromisoformat(row["known_from"]),
            row["evidence"], row.get("url"),
        )
        if link.source not in products or link.target not in products or link.source == link.target:
            raise ValueError(f"Invalid product link: {link.source} -> {link.target}")
        if link.kind not in LINK_LABELS or not link.evidence.strip():
            raise ValueError(f"Invalid link evidence: {link.source} -> {link.target}")
        if link.url:
            parsed_url = urlsplit(link.url)
            if parsed_url.scheme != "https" or not parsed_url.hostname or parsed_url.username is not None:
                raise ValueError(f"Expected a public HTTPS source: {link.source} -> {link.target}")
        elif not demo:
            raise ValueError(f"Missing source URL: {link.source} -> {link.target}")
        links.append(link)

    orders.sort(key=lambda order: (order.date, order.id))
    return Dataset(demo, observed_through, products, orders, links)


class Recommender:
    def __init__(self, dataset: Dataset, at: date):
        self.dataset = dataset
        self.at = at
        self.orders = defaultdict(list)
        self.purchasers = defaultdict(set)
        self.history_edges = defaultdict(Counter)
        self.catalog_edges = defaultdict(list)

        for order in dataset.orders:
            if order.date >= at:
                break
            self.orders[order.customer].append(order)
            for item in order.items:
                self.purchasers[order.segment, item].add(order.customer)

        popularity = {segment: Counter() for segment in SEGMENTS}
        for (segment, item), customers in self.purchasers.items():
            popularity[segment][item] = len(customers)
        self.popular = {
            segment: sorted(counts, key=lambda item: (-counts[item], item))
            for segment, counts in popularity.items()
        }

        for orders in self.orders.values():
            segment = orders[0].segment
            together = set()
            sequential = set()
            items_by_date = defaultdict(set)
            for order in orders:
                together.update(permutations(order.items, 2))
                items_by_date[order.date].update(order.items)
            daily_orders = list(items_by_date.items())
            for (previous_date, previous), (next_date, following) in zip(daily_orders, daily_orders[1:]):
                if (next_date - previous_date).days <= 90:
                    sequential.update((source, target) for source in previous for target in following if source != target)
            for source, target in together:
                self.history_edges[segment, source][target, "together"] += 1
            for source, target in sequential:
                self.history_edges[segment, source][target, "sequential"] += 1

        for link in dataset.links:
            if link.known_from < at:
                self.catalog_edges[link.source].append(link)

    def context(self, customer: str) -> dict:
        orders = self.orders.get(customer)
        if not orders:
            raise KeyError(customer)
        last_order = orders[-1]
        anchors = sorted({item for order in orders if order.date == last_order.date for item in order.items})
        rare_anchor = all(len(self.purchasers[last_order.segment, item]) == 1 for item in anchors)
        return {"segment": last_order.segment, "orders": len(orders), "anchors": anchors, "rare_anchor": rare_anchor}

    def recommend(self, customer: str, mode: str = "hybrid") -> dict:
        if mode not in MODES:
            raise ValueError(f"Unknown mode: {mode}")
        context = self.context(customer)
        segment = context["segment"]
        products = self.dataset.products
        owned = {products[item].family for order in self.orders[customer] for item in order.items}
        scores = Counter()
        reasons = defaultdict(list)

        def eligible(item: str) -> bool:
            product = products[item]
            return product.family not in owned and product.available(self.at)

        if mode == "popular":
            ranked = (item for item in self.popular[segment] if eligible(item))
        else:
            preferred = "sequential" if segment == "B2B" else "together"
            for source in context["anchors"]:
                for (target, signal), support in self.history_edges.get((segment, source), {}).items():
                    if support < 2 or not eligible(target):
                        continue
                    scores[target] += min(support, 5) * (2 if signal == preferred else 1)
                    label = "Покупали вместе" if signal == "together" else "Покупали следующим заказом"
                    reasons[target].append({
                        "source": source, "label": label, "evidence": f"Клиентов сегмента с такой связью: {support}",
                    })
                if mode == "hybrid":
                    linked_targets = set()
                    for link in self.catalog_edges.get(source, []):
                        if not eligible(link.target):
                            continue
                        if link.target not in linked_targets:
                            scores[link.target] += 4
                            linked_targets.add(link.target)
                        reasons[link.target].append({
                            "source": source, "label": LINK_LABELS[link.kind], "evidence": link.evidence, "url": link.url,
                        })
            ranked = iter(sorted(scores, key=lambda item: (-scores[item], item)))

        recommendations = []
        shown_families = set()
        for item in ranked:
            product = products[item]
            if product.family in shown_families:
                continue
            shown_families.add(product.family)
            why = reasons[item]
            if mode == "popular":
                why = [{"label": "Популярно в сегменте", "evidence": f"Покупателей: {len(self.purchasers[segment, item])}"}]
            recommendations.append({"id": item, "name": product.name, "reasons": why})
            if len(recommendations) == 3:
                break

        return {
            "demo": self.dataset.demo, "as_of": self.at.isoformat(), "mode": mode,
            "segment": segment, "order_count": context["orders"], "rare_anchor": context["rare_anchor"],
            "anchors": [{"id": item, "name": products[item].name} for item in context["anchors"]],
            "recommendations": recommendations,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Return up to three explainable recommendations.")
    parser.add_argument("customer", help="Anonymous customer ID")
    parser.add_argument("--data", type=Path, default=DEMO_FILE)
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--mode", choices=MODES, default="hybrid")
    args = parser.parse_args()
    dataset = load_dataset(args.data)
    at = args.as_of or (DEMO_DATE if dataset.demo else date.today())
    try:
        result = Recommender(dataset, at).recommend(args.customer, args.mode)
    except KeyError:
        parser.error("Customer has no orders before the selected date.")
    print(json.dumps(result, indent=2, ensure_ascii=False))
