from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from recommender import DEMO_DATE, DEMO_FILE, MODES, Dataset, Recommender, load_dataset


def evaluate(dataset: Dataset, cutoff: date, horizon: int) -> dict:
    if horizon <= 0:
        raise ValueError("Horizon must be a positive number of days.")
    end = cutoff + timedelta(days=horizon)
    if end - timedelta(days=1) > dataset.observed_through:
        raise ValueError("The dataset does not cover the full evaluation window.")

    engine = Recommender(dataset, cutoff)
    future = defaultdict(set)
    for order in dataset.orders:
        if cutoff <= order.date < end and order.customer in engine.orders:
            future[order.customer].update(order.items)

    counts = defaultdict(dict)
    for customer in engine.orders:
        context = engine.context(customer)
        segment = context["segment"]
        groups = ["all", segment]
        if context["orders"] == 1:
            groups += ["one_order", f"{segment}/one_order"]
        if context["rare_anchor"]:
            groups += ["rare_anchor", f"{segment}/rare_anchor"]
        outputs = {mode: engine.recommend(customer, mode)["recommendations"] for mode in MODES}
        if outputs["history"]:
            groups.append("covered_by_history")

        for mode, items in outputs.items():
            hits = sum(item["id"] in future.get(customer, ()) for item in items)
            for group in groups:
                stats = counts[group].setdefault(mode, Counter())
                stats.update(
                    customers=1, hits=hits, filled=bool(items), full=len(items) == 3,
                    with_future_purchase=customer in future,
                )

    if not counts:
        raise ValueError("No customers with orders before the cutoff.")
    cohorts = {}
    for group, models in sorted(counts.items()):
        cohorts[group] = {}
        for mode, stats in models.items():
            size = stats["customers"]
            cohorts[group][mode] = {
                "customers": size, "with_future_purchase": stats["with_future_purchase"],
                "precision_at_3": round(stats["hits"] / (3 * size), 6),
                "fill_rate_at_least_one": round(stats["filled"] / size, 6),
                "fill_rate_all_three": round(stats["full"] / size, 6),
            }
    return {"demo": dataset.demo, "cutoff": cutoff.isoformat(), "horizon_days": horizon, "cohorts": cohorts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare three recommenders on a future purchase window.")
    parser.add_argument("--data", type=Path, default=DEMO_FILE)
    parser.add_argument("--cutoff", type=date.fromisoformat)
    parser.add_argument("--horizon", type=int, default=30)
    args = parser.parse_args()
    dataset = load_dataset(args.data)
    if not dataset.demo and not args.cutoff:
        parser.error("--cutoff is required for a real dataset.")
    try:
        result = evaluate(dataset, args.cutoff or DEMO_DATE, args.horizon)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, ensure_ascii=False))
