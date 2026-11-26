from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import permutations
from pathlib import Path

from recommender import DEMO_DATE, DEMO_FILE, MODES, Dataset, Recommender, load_dataset


SOFTLINE_CUTOFF = date(2026, 9, 7)


class ReferenceBaselines:
    def __init__(self, engine: Recommender):
        self.basket_counts = defaultdict(Counter)
        popularity = Counter()
        for orders in engine.orders.values():
            for order in orders:
                popularity.update(order.items)
                for source, target in permutations(order.items, 2):
                    self.basket_counts[source][target] += 1
        self.popular = sorted(popularity, key=lambda item: (-popularity[item], item))

    def recommend(self, seen: set[str]) -> dict[str, list[str]]:
        scores = Counter()
        for item in seen:
            scores.update(self.basket_counts.get(item, {}))
        ranked = sorted(scores, key=lambda item: (-scores[item], item))
        return {
            "reference_popular": [item for item in self.popular if item not in seen][:3],
            "reference_copurchase": [item for item in ranked if item not in seen][:3],
        }


def evaluate(dataset: Dataset, cutoff: date, horizon: int, *, softline_protocol: bool = False) -> dict:
    if horizon <= 0:
        raise ValueError("Horizon must be a positive number of days.")
    end = cutoff + timedelta(days=horizon)
    if end - timedelta(days=1) > dataset.observed_through:
        raise ValueError("The dataset does not cover the full evaluation window.")

    engine = Recommender(dataset, cutoff)
    reference = ReferenceBaselines(engine) if softline_protocol else None
    modes = ("history", "hybrid") if engine.catalog_edges else ("history",)
    future = defaultdict(set)
    for order in dataset.orders:
        if cutoff <= order.date < end and order.customer in engine.orders:
            future[order.customer].update(order.items)

    counts = defaultdict(dict)
    for customer, orders in engine.orders.items():
        context = engine.context(customer)
        segment = context["segment"]
        targets = future.get(customer, set())
        if reference is not None:
            seen = {item for order in orders for item in order.items}
            targets = targets - seen
            if not targets:
                continue
            groups = ["A", f"A/{segment}"]
            if len(seen) == 1:
                groups += ["B", f"B/{segment}"]
            outputs = reference.recommend(seen)
            for mode in modes:
                outputs[mode] = [item["id"] for item in engine.recommend(customer, mode)["recommendations"]]
        else:
            groups = ["all", segment]
            if context["orders"] == 1:
                groups += ["one_order", f"{segment}/one_order"]
            if context["rare_anchor"]:
                groups += ["rare_anchor", f"{segment}/rare_anchor"]
            outputs = {
                mode: [item["id"] for item in engine.recommend(customer, mode)["recommendations"]]
                for mode in MODES
            }
            if outputs["history"]:
                groups.append("covered_by_history")

        for mode, items in outputs.items():
            hits = sum(item in targets for item in items)
            for group in groups:
                stats = counts[group].setdefault(mode, Counter())
                stats.update(
                    customers=1, hits=hits, filled=bool(items), full=len(items) == 3,
                    with_future_purchase=customer in future,
                )

    if not counts:
        raise ValueError("No customers qualify for the evaluation cohort.")
    cohorts = {}
    for group, models in sorted(counts.items()):
        cohorts[group] = {}
        for mode, stats in models.items():
            size = stats["customers"]
            cohorts[group][mode] = {
                "customers": size, "with_future_purchase": stats["with_future_purchase"],
                "hits": stats["hits"], "covered_customers": stats["filled"],
                "precision_at_3": round(stats["hits"] / (3 * size), 6),
                "fill_rate_at_least_one": round(stats["filled"] / size, 6),
                "fill_rate_all_three": round(stats["full"] / size, 6),
            }
    return {
        "demo": dataset.demo, "protocol": "softline-v3" if softline_protocol else "general",
        "cutoff": cutoff.isoformat(), "check_through": (end - timedelta(days=1)).isoformat(),
        "horizon_days": horizon, "cohorts": cohorts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare three recommenders on a future purchase window.")
    parser.add_argument("--data", type=Path, default=DEMO_FILE)
    parser.add_argument("--cutoff", type=date.fromisoformat)
    parser.add_argument("--horizon", type=int)
    parser.add_argument("--softline-protocol", action="store_true", help="Use the workbook v3 comparison protocol.")
    args = parser.parse_args()
    dataset = load_dataset(args.data)
    if args.softline_protocol:
        if dataset.demo or args.cutoff is not None or args.horizon is not None:
            parser.error("--softline-protocol requires a real dataset and sets its own cutoff and horizon.")
        cutoff = SOFTLINE_CUTOFF
        horizon = (dataset.observed_through - cutoff).days + 1
    elif not dataset.demo and not args.cutoff:
        parser.error("--cutoff is required for a real dataset.")
    else:
        cutoff = args.cutoff or DEMO_DATE
        horizon = args.horizon if args.horizon is not None else 30
    try:
        result = evaluate(dataset, cutoff, horizon, softline_protocol=args.softline_protocol)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, ensure_ascii=False))
