from __future__ import annotations

import argparse
import gzip
import json
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from recommender import write_json


def normalize(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


def match_catalog(feed: Path, products: list[dict]) -> dict:
    by_sku = defaultdict(list)
    by_name = defaultdict(list)
    for product in products:
        sku = normalize(product.get("sku", ""))
        if sku:
            by_sku[sku].append(product["id"])
        else:
            by_name[normalize(product["name"])].append(product["id"])

    candidates = defaultdict(dict)
    totals = Counter()
    snapshot = None
    with gzip.open(feed, "rb") as stream:
        stack = []
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                stack.append(element)
                if element.tag == "yml_catalog":
                    snapshot = element.get("date")
                continue
            stack.pop()
            if element.tag != "offer":
                continue
            available = element.get("available") == "true"
            totals.update(offers=1, available_offers=available)
            url = element.findtext("url", default="").strip()
            name = element.findtext("name", default="").strip()
            url_slug = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
            url_sku, _, suffix = url_slug.rpartition("-")
            sku_keys = {normalize(element.findtext("vendorCode", default=""))}
            if suffix.isdecimal():
                sku_keys.add(normalize(url_sku))
            matched = {item for sku in sku_keys for item in by_sku.get(sku, ())}
            matched.update(by_name.get(normalize(name), ()))
            if matched:
                offer = {
                    "id": element.attrib["id"], "name": name, "url": url, "available": available,
                    "category_id": element.findtext("categoryId"), "vendor": element.findtext("vendor"),
                }
                for item in matched:
                    candidates[item][offer["id"]] = offer
            stack[-1].remove(element)

    matches = {}
    for product in products:
        item = product["id"]
        options = list(candidates[item].values())
        if len(options) > 1:
            name = normalize(product["name"])
            exact = [offer for offer in options if normalize(offer["name"]) == name]
            if len(exact) != 1:
                totals["ambiguous"] += 1
                continue
            options = exact
        if not options:
            totals["unmatched"] += 1
            continue
        matches[item] = options[0]
        totals.update(matched=1, matched_available=options[0]["available"])

    if not snapshot or not totals["offers"]:
        raise ValueError("The feed has no dated catalog or offers.")
    return {"snapshot": snapshot, "summary": dict(totals), "matches": matches}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Match products from order history to a dated catalog snapshot.")
    parser.add_argument("feed", type=Path, help="Gzipped Softline YML feed")
    parser.add_argument("--data", type=Path, default=Path("data/dataset.json"))
    parser.add_argument("--output", type=Path, default=Path("data/catalog-matches.json"))
    args = parser.parse_args()
    if args.data.resolve() == args.output.resolve():
        parser.error("The catalog report must be written to a separate file.")
    try:
        source = json.loads(args.data.read_text(encoding="utf-8-sig"))
        report = match_catalog(args.feed, source["products"])
        write_json(args.output, report)
    except (OSError, ValueError, ET.ParseError) as error:
        parser.error(str(error))
    print(json.dumps({"snapshot": report["snapshot"], **report["summary"]}, indent=2, ensure_ascii=False))
