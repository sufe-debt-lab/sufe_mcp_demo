"""Offline synthetic fixture store for local protocol tests (not for production)."""

import json
from pathlib import Path

from catalog import build_result_envelope


HERE = Path(__file__).resolve().parent


def load_fixtures():
    snapshot = json.loads(
        (HERE.parent / "docs/evidence/sufe-tools-list-input-schema.json").read_text()
    )
    data = json.loads((HERE / "fixtures.json").read_text())
    by_id = {source["sourceId"]: source for source in data["sources"]}
    records = sorted(
        (
            (
                by_id[item["sourceId"]]["kind"],
                {
                    **item,
                    "source": by_id[item["sourceId"]]["name"],
                    "url": item.get("url"),
                },
            )
            for item in data["items"]
        ),
        key=lambda pair: (pair[1]["publishTime"], pair[1]["id"]),
        reverse=True,
    )
    return snapshot, records


def search(cap, arguments, records):
    """Apply date, country, sourceId, keyword and pagination filters on offline fixtures."""
    start, end = arguments.get("publishStart"), arguments.get("publishEnd")
    keyword = arguments.get("keyword", "").casefold()
    matches = [
        item
        for kind, item in records
        if kind == cap.kind
        and ("country" not in arguments or item["country"] == arguments["country"])
        and ("sourceId" not in arguments or item["sourceId"] == arguments["sourceId"])
        and (start is None or item["publishTime"] >= start)
        and (end is None or item["publishTime"] <= end)
        and keyword
        in f"{item['title']}\n{item.get('abstract') or item.get('summary') or ''}".casefold()
    ]
    page, size = int(arguments.get("page", 1)), int(arguments.get("size", 10))
    offset = (page - 1) * size
    page_data = {
        "items": matches[offset : offset + size],
        "total": len(matches),
        "page": page,
        "size": size,
    }
    return build_result_envelope(cap, arguments, page_data)
