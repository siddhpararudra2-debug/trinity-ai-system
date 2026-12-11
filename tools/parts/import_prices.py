#!/usr/bin/env python
"""Import real INR prices into ``src/engines/parts/parts.json``.

Preferred source is a maintainable CSV, e.g.::

    id,price_inr,source,last_updated_on,price_note,bom_value,bom_package
    p-r-001,120.50,Distributor listing URL,2026-12-11,Retrieved 2026-12-11,10k,R_0805

Rows with blank ``price_inr`` mark a part unpriced. JSON input remains
supported with ``prices`` / ``part_updates`` arrays. Never invent prices:
rows that are absent stay unpriced; malformed prices are refused.

Only ``price_inr`` is required in addition to ``id``. ``source``,
``last_updated_on`` (or ``date``), ``price_note``, ``bom_value`` and
``bom_package`` are optional per-row corrections.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

PARTS_PATH = REPO_ROOT / "src" / "engines" / "parts" / "parts.json"


def _truthy_null(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip().lower() in {"", "null", "none", "no price"})


def _price(value: Any, *, context: str) -> float | None:
    if _truthy_null(value):
        return None
    try:
        number = float(str(value).strip().replace(",", ""))
    except ValueError as exc:
        raise ValueError(f"invalid price_inr for {context}: {value!r}") from exc
    if number < 0:
        raise ValueError(f"negative price_inr for {context}: {value!r}")
    return number


def read_updates(path: Path) -> list[dict[str, Any]]:
    """Read CSV or JSON price-source updates without touching the catalog."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or "id" not in reader.fieldnames:
                raise ValueError("CSV price source must contain an `id` column")
            if "price_inr" not in reader.fieldnames:
                raise ValueError("CSV price source must contain a `price_inr` column")
            return [dict(row) for row in reader if (row.get("id") or "").strip()]

    with path.open(encoding="utf-8") as handle:
        file_data = json.load(handle)
    if isinstance(file_data, list):
        updates = file_data
    elif isinstance(file_data, dict) and isinstance(file_data.get("prices"), list):
        updates = file_data["prices"]
    elif isinstance(file_data, dict) and isinstance(file_data.get("part_updates"), list):
        updates = file_data["part_updates"]
    else:
        raise ValueError("JSON file must contain `prices`, `part_updates`, or a list")
    if any(not isinstance(update, dict) for update in updates):
        raise ValueError("every price update must be an object")
    return list(updates)


def _inline_updates(raw: str, source: str | None) -> list[dict[str, Any]]:
    updates: list[dict[str, Any]] = []
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if ":" not in pair:
            raise ValueError(f"invalid `part_id:price_inr` pair: {pair!r}")
        pid, price_raw = pair.split(":", 1)
        pid = pid.strip()
        if not pid:
            raise ValueError("part id must not be empty")
        updates.append(
            {
                "id": pid,
                "price_inr": _price(price_raw.strip(), context=pid),
                "source": source or "imported",
            }
        )
    return updates


def apply_updates(data: dict[str, Any], updates: list[dict[str, Any]]) -> tuple[int, int, int]:
    """Apply validated updates in place; return updated, unpriced, skipped."""
    by_id = {part.get("id"): part for part in data.get("parts", []) if isinstance(part, dict)}
    updated = 0
    unpriced = 0
    skipped = 0
    today = datetime.date.today().isoformat()

    for update in updates:
        pid = str(update.get("id") or update.get("part_id") or "").strip()
        if not pid:
            skipped += 1
            continue
        part = by_id.get(pid)
        if part is None:
            print(f"  SKIP: Part '{pid}' not found in catalog")
            skipped += 1
            continue

        raw_price = update.get("price_inr")
        price = _price(raw_price, context=pid)
        source = str(update.get("source") or update.get("price_source") or "").strip()
        if source:
            part["source"] = source
        if update.get("price_note"):
            part["price_note"] = str(update["price_note"])
        if update.get("bom_value"):
            part["bom_value"] = update["bom_value"]
        if update.get("bom_package"):
            part["bom_package"] = update["bom_package"]

        if price is None:
            part["price_inr"] = None
            part["price_note"] = update.get("price_note") or "Unpriced - no distributor price supplied"
            unpriced += 1
            print(f"  UNPRICED: {pid}")
        else:
            part["price_inr"] = price
            part["price_note"] = update.get("price_note") or f"Price imported on {update.get('date') or update.get('last_updated_on') or today}"
            part["last_updated_on"] = str(update.get("last_updated_on") or update.get("date") or today)
            part["last_updated_on"] = part["last_updated_on"][:10]
            updated += 1
            print(f"  UPDATED: {pid} - INR {price:g} (source: {part.get('source', '')})")

    return updated, unpriced, skipped


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Import real INR prices into parts catalog")
    parser.add_argument("--file", help="CSV or JSON price source", required=False)
    parser.add_argument("--source", help="Source name for price updates", required=False)
    parser.add_argument("--prices", help="Comma-separated part_id:price_inr pairs", required=False)
    parser.add_argument("--parts-path", help=argparse.SUPPRESS, default=None)
    args = parser.parse_args(argv)

    if not args.file and not args.prices:
        parser.print_help()
        raise SystemExit(1)

    updates: list[dict[str, Any]] = []
    if args.file:
        updates.extend(read_updates(Path(args.file)))
    if args.prices:
        updates.extend(_inline_updates(args.prices, args.source))
    if args.source:
        for update in updates:
            update.setdefault("source", args.source)

    parts_path = Path(args.parts_path) if args.parts_path else PARTS_PATH
    with parts_path.open(encoding="utf-8") as handle:
        data = json.load(handle)

    print(f"Loading catalog with {len(data.get('parts', []))} parts")
    print(f"Processing {len(updates)} price updates")
    try:
        updated, unpriced, skipped = apply_updates(data, updates)
    except ValueError as exc:
        print(f"Error: {exc}")
        raise SystemExit(1) from exc

    with parts_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")

    print(f"\nDone. Updated: {updated}, Unpriced: {unpriced}, Skipped: {skipped}")
    print(f"Catalog saved to: {parts_path}")


if __name__ == "__main__":
    main()
